"""Each known flaw in data/ and how the tools must answer because of it."""

from datetime import date

import pytest

from app.data import clean_name, parse_log_date
from tests.conftest import error_code


def _sessions(call, caller, role, student, **kw):
    return call("list_sessions", caller, role, student_id=student, **kw)["data"]["sessions"]


def test_duplicate_session_s057_appears_once(call):
    ids = [s["session_id"] for s in _sessions(call, "P012", "parent", "ST012")]
    assert ids.count("S057") == 1


def test_utc_session_s007_is_upcoming_and_shown_in_ist(call):
    upcoming = _sessions(call, "ST007", "teen", "ST007", status="upcoming")
    assert upcoming[0]["session_id"] == "S007"  # 11:30 IST today, before S040 on 29 Dec
    assert upcoming[0]["start"] == "2026-12-21T11:30:00+05:30"


def test_utc_session_s008_is_past_and_shown_in_ist(call):
    past = _sessions(call, "ST010", "teen", "ST010", status="past")
    s008 = next(s for s in past if s["session_id"] == "S008")
    assert s008["start"] == "2026-12-20T18:00:00+05:30"


def test_stale_scheduled_s006_is_past_not_upcoming(call):
    upcoming = {s["session_id"] for s in _sessions(call, "ST002", "teen", "ST002", status="upcoming")}
    past = {s["session_id"] for s in _sessions(call, "ST002", "teen", "ST002", status="past")}
    assert "S006" not in upcoming and "S006" in past


def test_cancelled_future_s009_is_not_upcoming(call):
    upcoming = {s["session_id"] for s in _sessions(call, "ST004", "teen", "ST004", status="upcoming")}
    everything = {s["session_id"] for s in _sessions(call, "ST004", "teen", "ST004")}
    assert "S009" not in upcoming and "S009" in everything


def test_sessions_are_sorted_by_real_time_not_text(call):
    starts = [s["start"] for s in _sessions(call, "C03", "coach", "ST007")]
    assert starts == sorted(starts)  # all normalised to +05:30, so text order == time order


def test_null_notes_become_null_summary(call):
    s011 = next(s for s in _sessions(call, "P009", "parent", "ST009") if s["session_id"] == "S011")
    assert s011["summary"] is None


def test_lowercase_student_id_in_log_l010_counts_for_st003(call):
    entries = call("get_progress", "ST003", "teen", student_id="ST003")["data"]["entries"]
    assert "L010" in {e["log_id"] for e in entries}


@pytest.mark.parametrize(
    ("student", "log_id", "iso"),
    [("ST002", "L006", "2026-12-17"), ("ST006", "L023", "2026-12-07"), ("ST011", "L042", "2026-11-09")],
)
def test_day_month_dates_are_read_day_first_and_filtered(call, student, log_id, iso):
    entries = call("get_progress", student, "teen", student_id=student, from_=iso, to=iso)["data"]["entries"]
    assert [e["log_id"] for e in entries] == [log_id]
    assert entries[0]["date"] == iso


def test_progress_sorted_by_date(call):
    dates = [e["date"] for e in call("get_progress", "ST001", "teen", student_id="ST001")["data"]["entries"]]
    assert dates == ["2026-10-30", "2026-11-17", "2026-11-22", "2026-11-25"]


def test_empty_range_is_empty_not_error(call):
    body = call("get_progress", "ST001", "teen", student_id="ST001", from_="2026-01-01", to="2026-01-31")
    assert body == {"ok": True, "data": {"entries": []}}


def test_student_without_roadmap_is_not_found_not_empty(call):
    body = call("get_roadmap", "P015", "parent", student_id="ST015")
    assert error_code(body) == "not_found"
    assert "ST015" in body["error"]["message"]


def test_name_with_stray_space_and_case_is_cleaned(call):
    students = call("list_students", "C02", "coach", name="  AARAV  khanna ")["data"]["students"]
    assert students == [
        {"student_id": "ST011", "name": "Aarav Khanna", "grade": 11, "coach_id": "C02", "status": "active"}
    ]


def test_shared_first_name_returns_every_match(call):
    students = call("list_students", "C02", "coach", name="aarav")["data"]["students"]
    assert [s["student_id"] for s in students] == ["ST003", "ST011"]


def test_name_outside_scope_returns_nothing(call):
    assert call("list_students", "P001", "parent", name="Aarav")["data"]["students"] == []


def test_paused_student_is_reported_as_paused(call):
    students = call("list_students", "C03", "coach", name="Arjun")["data"]["students"]
    assert students[0]["status"] == "paused"


def test_superseded_faqs_are_never_returned(call):
    for query, current, old in [
        ("How do I reschedule a session?", "F017", "F002"),
        ("What is the refund policy?", "F018", "F003"),
    ]:
        results = call("search_faqs", "P001", "parent", query=query)["data"]["results"]
        ids = [r["faq_id"] for r in results]
        assert ids[0] == current and old not in ids


def test_clean_name_keeps_mixed_case():
    assert clean_name("Kiara D'Souza") == "Kiara D'Souza"
    assert clean_name(" aarav khanna") == "Aarav Khanna"


def test_parse_log_date_formats():
    assert parse_log_date("17/12/2026") == date(2026, 12, 17)
    assert parse_log_date("2026-11-02") == date(2026, 11, 2)
    with pytest.raises(ValueError):
        parse_log_date("Dec 7")


def test_st002_roadmap_flags_the_milestone_a_later_log_contradicts(call):
    data = call("get_roadmap", "ST002", "teen")["data"]
    milestone = next(m for g in data["goals"] for m in g["milestones"] if m["milestone_id"] == "ST002-G1-M2")
    assert milestone["status"] == "done"  # the stored status is returned as is, not corrected
    assert len(data["warnings"]) == 1
    assert "ST002-G1-M2" in data["warnings"][0] and "L057" in data["warnings"][0]


def test_roadmaps_without_contradictions_have_no_warnings_key(call):
    for sid, parent in (("ST001", "P001"), ("ST004", "P005"), ("ST012", "P012")):
        assert "warnings" not in call("get_roadmap", parent, "parent", student_id=sid)["data"]
