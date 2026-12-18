"""Privacy, exhaustively: all 33 callers (15 teens, 15 parents, 3 coaches) against all 15 students.

test_privacy.py checks every tool for a few hand-picked tricky links. This file checks every
caller against every student, with the expected answer computed independently from the raw
JSON files: a link counts only when both files agree.
"""

import pytest

from tests.conftest import RAW_COACHES, RAW_PARENTS, RAW_STUDENTS, error_code

STUDENT_IDS = [s["student_id"] for s in RAW_STUDENTS]
CALLERS = (
    [(s["student_id"], "teen") for s in RAW_STUDENTS]
    + [(p["parent_id"], "parent") for p in RAW_PARENTS]
    + [(c["coach_id"], "coach") for c in RAW_COACHES]
)


def allowed_students(caller_id: str, role: str) -> set[str]:
    if role == "teen":
        return {caller_id}
    if role == "parent":
        parent = next(p for p in RAW_PARENTS if p["parent_id"] == caller_id)
        return {
            s["student_id"]
            for s in RAW_STUDENTS
            if s["student_id"] in parent["student_ids"] and caller_id in s["parent_ids"]
        }
    coach = next(c for c in RAW_COACHES if c["coach_id"] == caller_id)
    return {
        s["student_id"] for s in RAW_STUDENTS if s["student_id"] in coach["student_ids"] and s["coach_id"] == caller_id
    }


@pytest.mark.parametrize(("caller_id", "role"), CALLERS, ids=[c for c, _ in CALLERS])
def test_every_caller_against_every_student(call, log_path, caller_id, role):
    allowed = allowed_students(caller_id, role)
    assert allowed, "every caller in the data is linked to at least one student"

    listed = {s["student_id"] for s in call("list_students", caller_id, role)["data"]["students"]}
    assert listed == allowed

    for sid in STUDENT_IDS:
        for tool in ("get_roadmap", "list_sessions", "get_progress"):
            body = call(tool, caller_id, role, student_id=sid)
            if sid not in allowed:
                assert error_code(body) == "forbidden", (tool, sid)
            elif tool == "get_roadmap" and sid == "ST015":
                assert error_code(body) == "not_found"  # joined last week: no roadmap yet
            else:
                assert body["ok"], (tool, sid, body)
        if sid not in allowed:  # refused actions change nothing and log nothing
            assert error_code(call("log_feedback", caller_id, role, student_id=sid, text="hello")) == "forbidden"
            body = call("escalate_to_coach", caller_id, role, student_id=sid, reason="other", summary="help")
            assert error_code(body) == "forbidden"
    assert log_path.read_text() == ""
