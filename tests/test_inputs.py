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
        ("reschedule_session", {"session_id": "S001", "new_datetime": "2026-12-23"}),  # date only
        ("escalate_to_coach", {"student_id": "ST001", "reason": "refund_now", "summary": "Please call me back today."}),
        ("escalate_to_coach", {"student_id": "ST001", "reason": "other", "summary": "hi"}),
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


def test_escalation_reason_is_validated_but_every_listed_reason_works(call):
    for reason in (
        "mentor_change",
        "schedule_issue",
        "wellbeing_concern",
        "progress_concern",
        "complaint",
        "billing",
        "other",
    ):
        assert call("escalate_to_coach", "P001", "parent", reason=reason, summary="A real request for the coach.")["ok"]
