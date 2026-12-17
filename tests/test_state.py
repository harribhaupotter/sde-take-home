"""Actions change state that later calls see; the log records exactly the successful ones;
/reset puts everything back."""

import json


def log_lines(log_path):
    return [json.loads(line) for line in log_path.read_text().splitlines()]


def test_reschedule_is_visible_to_later_reads(call):
    assert call("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")[
        "ok"
    ]
    sessions = call("list_sessions", "ST014", "teen", student_id="ST014", status="upcoming")["data"]["sessions"]
    s005 = next(s for s in sessions if s["session_id"] == "S005")
    assert s005["start"] == "2026-12-28T17:30:00+05:30"
    assert [s["session_id"] for s in sessions] == ["S067", "S005"]  # re-sorted by the new time


def test_each_action_appends_exactly_one_log_line(call, log_path):
    call("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")
    call(
        "escalate_to_coach",
        "P009",
        "parent",
        student_id="ST009",
        reason="mentor_change",
        summary="Timings clash with football.",
    )
    call("log_feedback", "ST010", "teen", student_id="ST010", text="The last workshop was too fast.")
    lines = log_lines(log_path)
    assert [line["tool"] for line in lines] == ["reschedule_session", "escalate_to_coach", "log_feedback"]
    assert lines[0]["result"]["previous_start"] == "2026-12-29T16:30:00+05:30"
    assert lines[1]["args"]["summary"] == "Timings clash with football."
    assert all(line["ts"] == "2026-12-21T10:00:00+05:30" for line in lines)  # meta.json "now", not the system clock


def test_reads_and_refusals_are_not_logged(call, log_path):
    call("list_sessions", "ST001", "teen", student_id="ST001")
    call("reschedule_session", "P001", "parent", session_id="S009", new_datetime="2026-12-28T17:30:00+05:30")
    call("escalate_to_coach", "P001", "parent", student_id="ST002", reason="other", summary="Not my child at all.")
    assert log_path.read_text() == ""


def test_ids_are_unique_and_sequential(call):
    first = call("log_feedback", "ST010", "teen", text="Too fast.")["data"]["feedback"]["feedback_id"]
    second = call("log_feedback", "ST010", "teen", text="Still too fast.")["data"]["feedback"]["feedback_id"]
    task = call("escalate_to_coach", "ST010", "teen", reason="other", summary="Please help me catch up.")["data"][
        "task"
    ]
    assert (first, second, task["task_id"]) == ("FB-0001", "FB-0002", "T-0001")


def test_reset_restores_data_and_clears_log(client, call, log_path):
    call("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")
    call("log_feedback", "ST010", "teen", text="Too fast.")
    assert client.post("/reset").json() == {"ok": True, "data": {"reset": True}}
    assert log_path.read_text() == ""
    s005 = next(s for s in call("list_sessions", "ST014", "teen")["data"]["sessions"] if s["session_id"] == "S005")
    assert s005["start"] == "2026-12-29T16:30:00+05:30"
    assert call("log_feedback", "ST010", "teen", text="Again.")["data"]["feedback"]["feedback_id"] == "FB-0001"


def test_reset_does_not_corrupt_the_pristine_copy(client, call):
    for _ in range(2):
        call("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")
        client.post("/reset")
    s005 = next(s for s in call("list_sessions", "ST014", "teen")["data"]["sessions"] if s["session_id"] == "S005")
    assert s005["start"] == "2026-12-29T16:30:00+05:30"
