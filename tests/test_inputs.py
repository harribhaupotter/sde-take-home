"""Strict argument checking: bad input is refused with a message that names the field and
never echoes the value back."""

import pytest

from tests.conftest import error_code

SECRET = "P007-SECRET-VALUE"


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("get_roadmap", {"student_id": 1}),  # number instead of id string
        ("get_roadmap", {"student_id": "   "}),  # blank after trimming
        ("get_roadmap", {"student_id": "ST001", "include_notes": True}),  # unknown argument
        ("list_sessions", {"student_id": "ST001", "status": "all"}),  # not an allowed value
        ("list_sessions", {"student_id": "ST001", "status": "UPCOMING"}),
        ("get_progress", {"student_id": "ST001", "from": "01/12/2026"}),  # not ISO
        ("get_progress", {"student_id": "ST001", "from": "2026-02-30"}),  # not a real date
        ("get_progress", {"student_id": "ST001", "from": "2026-12-10", "to": "2026-12-01"}),  # reversed
        ("search_faqs", {}),  # missing query
        ("search_faqs", {"query": " "}),
        ("search_faqs", {"query": "x" * 301}),
        ("list_students", {"name": ["Aarav"]}),
        ("reschedule_session", {"session_id": "S001"}),  # missing new time
        ("reschedule_session", {"session_id": "S001", "new_datetime": "next tuesday 5pm"}),
        ("reschedule_session", {"session_id": "S001", "new_datetime": "9999-12-31T23:59:59-23:59"}),  # overflows
        ("reschedule_session", {"session_id": "S001", "new_datetime": "0001-01-01T00:00:00+23:59"}),
        ("escalate_to_coach", {"student_id": "ST001", "reason": "x" * 61, "summary": "Please call me back today."}),
        ("escalate_to_coach", {"student_id": "ST001", "reason": " ", "summary": "Please call me back."}),
        ("escalate_to_coach", {"student_id": "ST001", "reason": "other", "summary": "  "}),
        ("escalate_to_coach", {"student_id": "ST001", "reason": "other", "summary": "x" * 2001}),
        ("log_feedback", {"student_id": "ST001", "text": "   "}),
        ("log_feedback", {"student_id": "ST001", "text": "x" * 2001}),
    ],
)
def test_bad_arguments_are_invalid_request(call, log_path, tool, args):
    body = call(tool, "ST001", "teen", **args)
    assert error_code(body) == "invalid_request", body
    assert log_path.read_text() == ""


def test_message_names_the_field_and_allowed_values(call):
    message = call("list_sessions", "ST001", "teen", status="all")["error"]["message"]
    assert "status" in message and "'upcoming'" in message and "'past'" in message


def test_message_does_not_echo_the_value(call):
    body = call("get_roadmap", "ST001", "teen", student_id="ST001", notes=SECRET)
    assert SECRET not in body["error"]["message"]
    body = call("reschedule_session", "ST001", "teen", session_id="S001", new_datetime=SECRET)
    assert SECRET not in body["error"]["message"]


def test_ids_are_case_insensitive(call):
    assert call("get_roadmap", "st001", "teen", student_id="st001")["ok"]


def test_unknown_student_is_not_found(call):
    assert error_code(call("get_roadmap", "C01", "coach", student_id="ST999")) == "not_found"


def test_unknown_session_is_not_found(call):
    body = call("reschedule_session", "ST001", "teen", session_id="S999", new_datetime="2026-12-23T19:00:00+05:30")
    assert error_code(body) == "not_found"


def test_student_id_can_be_omitted_when_unambiguous(call):
    assert call("get_roadmap", "ST001", "teen")["data"]["student_id"] == "ST001"
    assert call("get_roadmap", "P001", "parent")["data"]["student_id"] == "ST001"
    assert call("list_sessions", "P006", "parent")["data"]["sessions"][0]["student_id"] == "ST008"


def test_escalation_reason_is_a_free_short_label(call):
    # The brief gives no list of reasons, so any short label is accepted; the schema suggests a few.
    for reason in ("mentor_change", "schedule_issue", "billing", "other", "help", "scheduling"):
        assert call("escalate_to_coach", "P001", "parent", reason=reason, summary="A real request for the coach.")["ok"]


@pytest.mark.parametrize(
    ("new_datetime", "missing"),
    [("2026-12-23", "no time"), ("17:30", "no date"), ("17:30:00+05:30", "no date")],
)
def test_half_a_datetime_asks_for_the_other_half(call, log_path, new_datetime, missing):
    body = call("reschedule_session", "ST001", "teen", session_id="S001", new_datetime=new_datetime)
    assert error_code(body) == "needs_clarification" and missing in body["error"]["message"]
    assert log_path.read_text() == ""


def test_access_is_checked_before_the_datetime(call):
    # An outsider learns nothing from how their datetime is judged: they are refused first.
    for new_datetime in ("2026-12-23", "next tuesday"):
        body = call("reschedule_session", "P001", "parent", session_id="S012", new_datetime=new_datetime)
        assert error_code(body) == "forbidden"
