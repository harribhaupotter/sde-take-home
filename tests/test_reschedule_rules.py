"""reschedule_session: every rule, tested at its boundary.

Fixed points used below (from sessions.json, all IST):
  S001 ST001 mentor M01, 22 Dec 18:00     S016 ST001 mentor M03, 5 Jan 17:30
  S003 ST006 mentor M02, 23 Dec 17:00     S004 ST006 mentor M03, 24 Dec 17:00
  S036 ST006 mentor M03, 29 Dec 18:30     S052 ST010 mentor M01, 25 Dec 18:30
"""

from datetime import datetime

import pytest

from app.rules import month_key
from tests.conftest import error_code


def move(call, session_id, when, caller="C01", role="coach"):
    return call("reschedule_session", caller, role, session_id=session_id, new_datetime=when)


# ---------------------------------------------------------------- the session itself
@pytest.mark.parametrize(
    ("session_id", "caller", "role", "reason"),
    [
        ("S009", "P005", "parent", "cancelled"),  # cancelled, in the future
        ("S013", "ST001", "teen", "completed"),  # completed
        ("S006", "P002", "parent", "already passed"),  # still 'scheduled' in data, but in the past
        ("S007", "P008", "parent", "less than 12 hours"),  # UTC timestamp: 11:30 IST today
    ],
)
def test_session_that_cannot_move(call, log_path, session_id, caller, role, reason):
    body = move(call, session_id, "2026-12-28T17:00:00+05:30", caller, role)
    assert error_code(body) == "invalid_request"
    assert reason in body["error"]["message"]
    assert log_path.read_text() == ""


def test_notice_exactly_12_hours_is_enough(call, at):
    at("2026-12-22T06:00:00+05:30")  # S001 starts in exactly 12h00m
    assert move(call, "S001", "2026-12-23T19:00:00+05:30")["ok"]


def test_notice_of_11h59m_is_refused(call, at):
    at("2026-12-22T06:01:00+05:30")  # 11h59m
    body = move(call, "S001", "2026-12-23T19:00:00+05:30")
    assert error_code(body) == "invalid_request" and "12 hours" in body["error"]["message"]


def test_new_time_exactly_12_hours_ahead_is_enough(call, at):
    at("2026-12-22T05:00:00+05:30")
    assert move(call, "S001", "2026-12-22T17:00:00+05:30")["ok"]


def test_new_time_11h59m_ahead_is_refused(call, at):
    at("2026-12-22T05:00:00+05:30")
    assert error_code(move(call, "S001", "2026-12-22T16:59:00+05:30")) == "invalid_request"


@pytest.mark.parametrize("when", ["2026-12-20T18:00:00+05:30", "2026-12-21T09:00:00+05:30"])
def test_new_time_in_the_past_is_refused(call, when):
    body = move(call, "S001", when)
    assert error_code(body) == "invalid_request" and "past" in body["error"]["message"]


def test_same_time_is_refused(call):
    assert error_code(move(call, "S001", "2026-12-22T18:00:00+05:30")) == "invalid_request"
    assert error_code(move(call, "S001", "2026-12-22T12:30:00Z")) == "invalid_request"  # same instant in UTC


# ---------------------------------------------------------------- winter break (F016)
@pytest.mark.parametrize(
    ("when", "allowed"),
    [
        ("2026-12-29T14:00:00Z", True),  # 19:30 IST on 29 Dec
        ("2026-12-30T10:00:00+05:30", False),  # first day of the break
        ("2026-12-30T04:30:00Z", False),  # same, written in UTC
        ("2027-01-03T18:00:00+05:30", False),  # last day of the break
        ("2027-01-04T10:00:00+05:30", True),  # first day after
    ],
)
def test_winter_break_edges_in_ist(call, when, allowed):
    body = move(call, "S001", when)
    if allowed:
        assert body["ok"], body
    else:
        assert error_code(body) == "invalid_request" and "winter break" in body["error"]["message"]


# ---------------------------------------------------------------- no invented hour-of-day rule
@pytest.mark.parametrize("when", ["2026-12-23T07:30:00+05:30", "2026-12-23T21:30:00+05:30"])
def test_no_hour_of_day_limit_is_invented(call, when):
    assert move(call, "S001", when)["ok"]  # the data states no session hours, so none are enforced


def test_session_ending_exactly_when_the_break_starts_is_allowed(call):
    assert move(call, "S001", "2026-12-29T23:15:00+05:30")["ok"]  # 45 min, ends at 30 Dec 00:00


def test_session_running_into_the_break_is_refused(call):
    body = move(call, "S001", "2026-12-29T23:16:00+05:30")
    assert error_code(body) == "invalid_request" and "winter break" in body["error"]["message"]


# ---------------------------------------------------------------- clashes
def test_back_to_back_with_mentor_is_allowed(call):
    assert move(call, "S001", "2026-12-25T17:45:00+05:30")["ok"]  # ends 18:30 when M01's S052 starts


def test_one_minute_overlap_with_mentor_is_refused(call):
    body = move(call, "S001", "2026-12-25T17:46:00+05:30")
    assert error_code(body) == "invalid_request" and "mentor" in body["error"]["message"]
    assert "ST010" not in body["error"]["message"]  # the other family is not named


def test_overlap_with_students_other_session_is_refused(call):
    body = move(call, "S003", "2026-12-24T17:00:00+05:30", "C02")
    assert error_code(body) == "invalid_request" and "student" in body["error"]["message"]


def test_back_to_back_with_students_other_session_is_allowed(call):
    assert move(call, "S003", "2026-12-24T17:45:00+05:30", "C02")["ok"]


def test_moved_session_blocks_its_new_slot(call):
    assert move(call, "S001", "2026-12-23T19:00:00+05:30")["ok"]
    # S048 (M03) is another mentor; S002 is M01: try to put M01's S002 on top of the moved S001
    body = move(call, "S002", "2026-12-23T19:30:00+05:30")
    assert error_code(body) == "invalid_request"


def test_cancelled_session_does_not_block_its_slot(call):
    # S009 (cancelled) was M05 on 23 Dec 18:00; S005 is M05 too
    assert move(call, "S005", "2026-12-23T18:00:00+05:30", "C02")["ok"]


# ---------------------------------------------------------------- monthly limit (F017)
def test_third_reschedule_passes_and_fourth_fails(call):
    assert move(call, "S003", "2026-12-23T18:00:00+05:30", "C02")["ok"]
    assert move(call, "S004", "2026-12-24T18:30:00+05:30", "C02")["ok"]
    assert move(call, "S036", "2026-12-28T18:30:00+05:30", "C02")["ok"]  # third
    body = move(call, "S003", "2026-12-23T19:00:00+05:30", "C02")  # fourth
    assert error_code(body) == "invalid_request" and "3 sessions this month" in body["error"]["message"]


def test_limit_is_per_student(call):
    assert move(call, "S003", "2026-12-23T18:00:00+05:30", "C02")["ok"]
    assert move(call, "S004", "2026-12-24T18:30:00+05:30", "C02")["ok"]
    assert move(call, "S036", "2026-12-28T18:30:00+05:30", "C02")["ok"]
    assert move(call, "S002", "2026-12-27T19:00:00+05:30", "C01")["ok"]  # sibling ST005 is unaffected


def test_reset_clears_the_monthly_count(client, call):
    for sid, when in [
        ("S003", "2026-12-23T18:00:00+05:30"),
        ("S004", "2026-12-24T18:30:00+05:30"),
        ("S036", "2026-12-28T18:30:00+05:30"),
    ]:
        assert move(call, sid, when, "C02")["ok"]
    client.post("/reset")
    assert move(call, "S003", "2026-12-23T19:00:00+05:30", "C02")["ok"]


def test_month_is_counted_in_ist_across_the_utc_boundary(call, at):
    assert move(call, "S001", "2026-12-23T19:00:00+05:30")["ok"]
    assert move(call, "S001", "2026-12-24T19:00:00+05:30")["ok"]
    assert move(call, "S016", "2027-01-06T17:30:00+05:30")["ok"]  # three in December
    at("2026-12-31T23:59:00+05:30")  # still December in IST (18:29 UTC)
    assert error_code(move(call, "S016", "2027-01-07T17:30:00+05:30")) == "invalid_request"
    at("2027-01-01T00:00:00+05:30")  # January in IST, though still 31 Dec in UTC
    assert move(call, "S016", "2027-01-07T17:30:00+05:30")["ok"]


def test_month_key_uses_ist():
    assert month_key(datetime.fromisoformat("2026-12-31T18:29:00+00:00")) == (2026, 12)
    assert month_key(datetime.fromisoformat("2026-12-31T18:30:00+00:00")) == (2027, 1)


# ---------------------------------------------------------------- input forms
def test_naive_time_is_read_as_ist(call):
    body = move(call, "S001", "2026-12-23T19:00:00")
    assert body["data"]["session"]["start"] == "2026-12-23T19:00:00+05:30"


def test_utc_time_is_stored_and_shown_in_ist(call):
    body = move(call, "S001", "2026-12-23T13:30:00Z")
    assert body["data"]["session"]["start"] == "2026-12-23T19:00:00+05:30"


def test_refusal_suggests_escalation_where_a_person_can_help(call):
    assert "escalate_to_coach" in move(call, "S007", "2026-12-28T17:00:00+05:30", "P008", "parent")["error"]["message"]
