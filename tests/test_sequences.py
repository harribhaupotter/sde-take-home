"""Short sequences of calls, where the second answer depends on what the first one changed,
and the durability of the action log: replay on restart, log-before-change, concurrency."""

import dataclasses
import json
import threading
from datetime import datetime

from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import DATA, RAW_FAQS, RAW_PARENTS, RAW_STUDENTS, error_code


def move(call, session_id, when, caller="C02", role="coach"):
    return call("reschedule_session", caller, role, session_id=session_id, new_datetime=when)


# ---------------------------------------------------------------- sequences
def test_s068_can_leave_the_winter_break_but_not_return(call):
    assert move(call, "S068", "2027-01-04T18:30:00+05:30", "P015", "parent")["ok"]
    body = move(call, "S068", "2027-01-02T18:30:00+05:30", "P015", "parent")
    assert error_code(body) == "invalid_request" and "winter break" in body["error"]["message"]


def test_a_freed_slot_can_be_taken_by_the_students_other_session(call):
    assert error_code(move(call, "S067", "2026-12-29T16:30:00+05:30", "P014", "parent")) == "invalid_request"
    assert move(call, "S005", "2026-12-28T17:30:00+05:30", "P014", "parent")["ok"]  # frees 29 Dec 16:30
    assert move(call, "S067", "2026-12-29T16:30:00+05:30", "P014", "parent")["ok"]


def test_two_parents_share_one_students_monthly_limit(call):
    times = ["2026-12-27T18:00:00+05:30", "2026-12-27T19:00:00+05:30", "2026-12-28T19:00:00+05:30"]
    for i, when in enumerate(times):
        assert move(call, "S044", when, ("P006", "P007")[i % 2], "parent")["ok"]
    body = move(call, "S044", "2026-12-28T20:00:00+05:30", "P007", "parent")
    assert error_code(body) == "invalid_request" and "3 sessions this month" in body["error"]["message"]


def test_siblings_have_separate_monthly_limits(call):
    for when in ("2026-12-23T18:00:00+05:30", "2026-12-23T19:00:00+05:30", "2026-12-23T20:00:00+05:30"):
        assert move(call, "S003", when, "P004", "parent")["ok"]  # ST006 uses up its three
    assert error_code(move(call, "S004", "2026-12-24T19:00:00+05:30", "P004", "parent")) == "invalid_request"
    assert move(call, "S002", "2026-12-26T19:00:00+05:30", "P004", "parent")["ok"]  # ST005 is unaffected


def test_coach_can_escalate_for_own_student(call):
    task = call("escalate_to_coach", "C02", "coach", student_id="ST006", reason="mentor_change", summary="Follow up.")
    assert task["data"]["task"]["coach_id"] == "C02"


def test_escalation_without_a_real_coach_creates_no_task(app, call, log_path):
    # Synthetic: every student in the data has a coach. Fail closed if one ever does not.
    students = app.state.store.data.students
    for broken in ("C99", "", "C02"):  # unknown, missing, a coach whose own list does not include ST001
        students["ST001"] = dataclasses.replace(students["ST001"], coach_id=broken)
        body = call("escalate_to_coach", "ST001", "teen", reason="other", summary="Please help me.")
        assert error_code(body) == "not_found" and "no assigned coach" in body["error"]["message"]
    assert log_path.read_text() == ""


def test_paused_student_cannot_reschedule(app, call, log_path):
    # Synthetic: ST013 (paused) has no upcoming session in the data, so give it one.
    session = next(s for s in app.state.store.data.sessions.values() if s.student_id == "ST013")
    session.status, session.start = "scheduled", datetime.fromisoformat("2026-12-24T17:00:00+05:30")
    body = move(call, session.session_id, "2026-12-26T17:00:00+05:30", "P013", "parent")
    assert error_code(body) == "invalid_request" and "paused" in body["error"]["message"]
    assert log_path.read_text() == ""


def test_one_sided_links_grant_nothing(app, call):
    # Synthetic: the data's links always agree in both files. If one file alone claims a link, refuse.
    ds = app.state.store.data
    ds.parents["P002"] = dataclasses.replace(ds.parents["P002"], student_ids=ds.parents["P002"].student_ids | {"ST001"})
    ds.coaches["C02"] = dataclasses.replace(ds.coaches["C02"], student_ids=ds.coaches["C02"].student_ids | {"ST001"})
    ds.students["ST003"] = dataclasses.replace(
        ds.students["ST003"], parent_ids=ds.students["ST003"].parent_ids | {"P001"}
    )
    assert error_code(call("get_roadmap", "P002", "parent", student_id="ST001")) == "forbidden"
    assert error_code(call("get_roadmap", "C02", "coach", student_id="ST001")) == "forbidden"
    assert error_code(call("get_roadmap", "P001", "parent", student_id="ST003")) == "forbidden"
    assert [s["student_id"] for s in call("list_students", "P002", "parent")["data"]["students"]] == ["ST002"]


# ---------------------------------------------------------------- every FAQ, asked in its own words
def test_every_faq_question_finds_its_current_answer(call):
    live = {}
    for f in RAW_FAQS:  # the newest entry for each question is the live one
        if f["question"] not in live or f["updated_at"] > live[f["question"]]["updated_at"]:
            live[f["question"]] = f
    for f in RAW_FAQS:
        current = live[f["question"]]["faq_id"]
        teen = call("search_faqs", "ST001", "teen", query=f["question"])
        coach = call("search_faqs", "C01", "coach", query=f["question"])
        assert coach["data"]["results"][0]["faq_id"] == current, f["faq_id"]
        if f["audience"] == "internal":
            assert error_code(teen) == "not_found"
        else:
            assert teen["data"]["results"][0]["faq_id"] == current, f["faq_id"]


# ---------------------------------------------------------------- the action log
def test_restart_replays_the_action_log(tmp_path):
    log = tmp_path / "actions_log.jsonl"
    first = TestClient(create_app(DATA, log))

    def post(c, tool, caller, role, **args):
        return c.post(f"/tools/{tool}", json={"caller_id": caller, "role": role, "args": args}).json()

    assert post(
        first, "reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30"
    )["ok"]
    assert post(first, "escalate_to_coach", "P009", "parent", student_id="ST009", reason="other", summary="Hi.")["ok"]
    assert post(first, "log_feedback", "ST010", "teen", text="Too fast.")["ok"]
    with log.open("a") as fh:
        fh.write("{not json\n")  # a torn last line, as a crash might leave

    second = TestClient(create_app(DATA, log))  # a restart, without /reset
    sessions = post(second, "list_sessions", "P014", "parent", student_id="ST014")["data"]["sessions"]
    assert next(s for s in sessions if s["session_id"] == "S005")["start"] == "2026-12-28T17:30:00+05:30"
    assert (
        post(second, "escalate_to_coach", "P009", "parent", reason="other", summary="Again.")["data"]["task"]["task_id"]
        == "T-0002"
    )
    assert post(second, "log_feedback", "ST010", "teen", text="Better.")["data"]["feedback"]["feedback_id"] == "FB-0002"
    assert len(second.app.state.store.actions) == 5

    second.post("/reset")
    assert log.read_text() == ""
    assert len(second.app.state.store.actions) == 0


def test_a_failed_log_write_changes_nothing(app, call, log_path, tmp_path):
    store = app.state.store
    store.log_path = tmp_path  # a directory: appending to it fails
    try:
        body = move(call, "S005", "2026-12-28T17:30:00+05:30", "P014", "parent")
        assert error_code(body) == "invalid_request" and "could not be processed" in body["error"]["message"]
        assert call("escalate_to_coach", "P009", "parent", reason="other", summary="Hi.")["ok"] is False
    finally:
        store.log_path = log_path
    sessions = call("list_sessions", "P014", "parent", student_id="ST014")["data"]["sessions"]
    assert next(s for s in sessions if s["session_id"] == "S005")["start"] == "2026-12-29T16:30:00+05:30"
    assert store.actions == []
    assert (
        call("escalate_to_coach", "P009", "parent", reason="other", summary="Hi.")["data"]["task"]["task_id"]
        == "T-0001"
    )


def test_concurrent_reschedules_respect_the_monthly_limit(client, log_path):
    moves = [
        ("S003", "2026-12-23T18:00:00+05:30"),
        ("S004", "2026-12-24T18:30:00+05:30"),
        ("S036", "2026-12-28T18:30:00+05:30"),
        ("S003", "2026-12-23T19:00:00+05:30"),
        ("S004", "2026-12-24T19:15:00+05:30"),
        ("S036", "2026-12-28T19:30:00+05:30"),
    ]
    results = []

    def go(session_id, when):
        body = {"caller_id": "C02", "role": "coach", "args": {"session_id": session_id, "new_datetime": when}}
        results.append(client.post("/tools/reschedule_session", json=body).json()["ok"])

    threads = [threading.Thread(target=go, args=m) for m in moves]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(results) == 3
    assert len(log_path.read_text().splitlines()) == 3


def test_newlines_and_unicode_keep_one_json_object_per_line(call, log_path):
    text = 'Line one\nline two\r\n"quoted" — नमस्ते 🙂 \u2028 end'
    assert call("log_feedback", "ST010", "teen", text=text)["ok"]
    assert call("escalate_to_coach", "ST010", "teen", reason="other", summary=text)["ok"]
    lines = log_path.read_text(encoding="utf-8").split("\n")
    assert lines[-1] == "" and len(lines) == 3
    assert json.loads(lines[0])["args"]["text"] == text


# ---------------------------------------------------------------- the HTTP surface
def test_tool_list_contains_no_personal_data(client):
    text = client.get("/tools").text
    for person in RAW_STUDENTS + RAW_PARENTS:
        assert person["name"].strip() not in text
        assert person.get("phone", "@@") not in text and person.get("email", "@@") not in text


def test_unknown_routes_and_methods_use_the_envelope(client):
    for response, code in (
        (client.get("/nope"), "not_found"),
        (client.post("/tools/..%2Freset", json={}), "not_found"),
        (client.post("/tools/a/b", json={}), "not_found"),
        (client.get("/tools/list_students"), "invalid_request"),
        (client.delete("/reset"), "invalid_request"),
    ):
        body = response.json()
        assert body["ok"] is False and body["error"]["code"] == code, body
        assert set(body["error"]) == {"code", "message"}
