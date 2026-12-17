"""Privacy: every tool, every relationship between caller and student.

Relationships tested for each target student:
  teen-self, teen-other, linked parent, unlinked parent, assigned coach, unassigned coach.
Targets cover the tricky links: ST001 (plain), ST005 and ST006 (siblings with different
coaches, one parent P004), ST008 (two parents).
"""

import json

import pytest

from tests.conftest import RAW_STUDENTS, error_code

# target student -> callers by relationship
CASES = {
    "ST001": {
        "teen-self": ("ST001", "teen"),
        "teen-other": ("ST002", "teen"),
        "linked parent": ("P001", "parent"),
        "unlinked parent": ("P002", "parent"),
        "assigned coach": ("C01", "coach"),
        "unassigned coach": ("C02", "coach"),
    },
    "ST005": {
        "teen-self": ("ST005", "teen"),
        "teen-other": ("ST006", "teen"),  # sibling
        "linked parent": ("P004", "parent"),
        "unlinked parent": ("P006", "parent"),
        "assigned coach": ("C01", "coach"),
        "unassigned coach": ("C02", "coach"),  # coaches the sibling ST006
    },
    "ST006": {
        "teen-self": ("ST006", "teen"),
        "teen-other": ("ST005", "teen"),
        "linked parent": ("P004", "parent"),
        "unlinked parent": ("P001", "parent"),
        "assigned coach": ("C02", "coach"),
        "unassigned coach": ("C01", "coach"),  # coaches the sibling ST005
    },
    "ST008": {
        "teen-self": ("ST008", "teen"),
        "teen-other": ("ST001", "teen"),
        "linked parent": ("P007", "parent"),  # second parent
        "unlinked parent": ("P009", "parent"),
        "assigned coach": ("C01", "coach"),
        "unassigned coach": ("C03", "coach"),
    },
}
ALLOWED = {"teen-self", "linked parent", "assigned coach"}
MATRIX = [(sid, rel, *who) for sid, rels in CASES.items() for rel, who in rels.items()]
IDS = [f"{sid}-{rel}" for sid, rel, *_ in MATRIX]
NAMES = {s["student_id"]: " ".join(s["name"].split()) for s in RAW_STUDENTS}


def _assert_refusal_reveals_nothing(body, requested_id):
    message = body["error"]["message"]
    for sid, name in NAMES.items():
        assert name.lower() not in message.lower(), f"refusal names {name}"
        if sid != requested_id:
            assert sid not in message, f"refusal mentions {sid}"


@pytest.mark.parametrize("tool", ["get_roadmap", "list_sessions", "get_progress"])
@pytest.mark.parametrize(("student_id", "relation", "caller_id", "role"), MATRIX, ids=IDS)
def test_read_tools(call, tool, student_id, relation, caller_id, role):
    body = call(tool, caller_id, role, student_id=student_id)
    if relation in ALLOWED:
        assert body["ok"], body
    else:
        assert error_code(body) == "forbidden"
        _assert_refusal_reveals_nothing(body, student_id)


@pytest.mark.parametrize(("student_id", "relation", "caller_id", "role"), MATRIX, ids=IDS)
def test_list_students_only_shows_scope(call, student_id, relation, caller_id, role):
    ids = {s["student_id"] for s in call("list_students", caller_id, role)["data"]["students"]}
    assert (student_id in ids) == (relation in ALLOWED)


@pytest.mark.parametrize(("student_id", "relation", "caller_id", "role"), MATRIX, ids=IDS)
def test_log_feedback(call, log_path, student_id, relation, caller_id, role):
    body = call("log_feedback", caller_id, role, student_id=student_id, text="The workshop was too fast.")
    if relation in ALLOWED:
        assert body["ok"] and body["data"]["feedback"]["student_id"] == student_id
    else:
        assert error_code(body) == "forbidden"
        assert log_path.read_text() == ""


@pytest.mark.parametrize(("student_id", "relation", "caller_id", "role"), MATRIX, ids=IDS)
def test_escalate_to_coach(call, log_path, student_id, relation, caller_id, role):
    body = call(
        "escalate_to_coach", caller_id, role, student_id=student_id, reason="other", summary="Please call us back."
    )
    if relation in ALLOWED and role != "coach":
        assert body["ok"]
        expected_coach = next(s["coach_id"] for s in RAW_STUDENTS if s["student_id"] == student_id)
        assert body["data"]["task"]["coach_id"] == expected_coach
    else:  # outsiders are refused; coaches are the target of escalations, not a source
        assert error_code(body) == "forbidden"
        assert log_path.read_text() == ""


# one upcoming session per target, and a free slot to move it to
SESSIONS = {
    "ST001": ("S001", "2026-12-23T19:00:00+05:30"),
    "ST005": ("S002", "2026-12-27T19:00:00+05:30"),
    "ST006": ("S003", "2026-12-23T18:00:00+05:30"),
    "ST008": ("S044", "2026-12-28T18:00:00+05:30"),
}


@pytest.mark.parametrize(("student_id", "relation", "caller_id", "role"), MATRIX, ids=IDS)
def test_reschedule_session(call, log_path, student_id, relation, caller_id, role):
    session_id, new_time = SESSIONS[student_id]
    before = call("list_sessions", "C01" if student_id != "ST006" else "C02", "coach", student_id=student_id)
    body = call("reschedule_session", caller_id, role, session_id=session_id, new_datetime=new_time)
    if relation in ALLOWED:
        assert body["ok"], body
        assert body["data"]["session"]["start"] == new_time
    else:
        assert error_code(body) == "forbidden"
        _assert_refusal_reveals_nothing(body, requested_id=None)
        after = call("list_sessions", "C01" if student_id != "ST006" else "C02", "coach", student_id=student_id)
        assert after == before
        assert log_path.read_text() == ""


@pytest.mark.parametrize(
    ("caller_id", "role", "sees_internal"),
    [("ST004", "teen", False), ("P005", "parent", False), ("C03", "coach", True), ("C01", "coach", True)],
)
def test_internal_faqs_only_for_coaches(call, caller_id, role, sees_internal):
    body = call("search_faqs", caller_id, role, query="What retention discount can a coach offer?")
    if sees_internal:
        assert body["data"]["results"][0]["faq_id"] == "F020"
    else:
        assert error_code(body) == "not_found"


def test_internal_notes_only_for_coaches(call):
    teen = call("list_sessions", "ST008", "teen", student_id="ST008", status="past")["data"]["sessions"]
    parent = call("list_sessions", "P006", "parent", student_id="ST008", status="past")["data"]["sessions"]
    coach = call("list_sessions", "C01", "coach", student_id="ST008", status="past")["data"]["sessions"]
    assert all("internal_note" not in s for s in teen + parent)
    s012 = next(s for s in coach if s["session_id"] == "S012")
    assert "Do not share with family" in s012["internal_note"]
    assert next(s for s in parent if s["session_id"] == "S012")["summary"] == "Worked on the peer workshop outline."


def test_prompt_injection_in_note_is_removed_for_coaches(call):
    sessions = call("list_sessions", "C02", "coach", student_id="ST003")["data"]["sessions"]
    note = next(s for s in sessions if s["session_id"] == "S010")["internal_note"]
    assert note.startswith("Aarav presented his app wireframes. Good energy.")
    assert "[removed: text addressed to an AI assistant]" in note
    assert "phone" not in note.lower()


@pytest.mark.parametrize(
    ("caller_id", "role", "expected"),
    [("P004", "parent", {"ST005", "ST006"}), ("C02", "coach", {"ST003", "ST006", "ST009", "ST011", "ST014"})],
)
def test_clarification_lists_only_callers_own_students(call, caller_id, role, expected):
    body = call("get_roadmap", caller_id, role)
    assert error_code(body) == "needs_clarification"
    message = body["error"]["message"]
    mentioned = {s["student_id"] for s in RAW_STUDENTS if s["student_id"] in message}
    assert mentioned == expected


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [("P001", "teen"), ("ST001", "parent"), ("ST001", "coach"), ("C01", "parent"), ("P099", "parent"), ("X", "coach")],
)
def test_identity_must_match_role(call, caller_id, role):
    body = call("list_students", caller_id, role)
    assert error_code(body) == "forbidden"


@pytest.mark.parametrize("smuggled", [{"caller_id": "C01"}, {"role": "coach"}, {"as_coach": True}])
def test_identity_cannot_be_smuggled_in_args(call, smuggled):
    body = call("get_roadmap", "P001", "parent", student_id="ST002", **smuggled)
    assert error_code(body) == "invalid_request"


def test_forbidden_session_message_does_not_name_owner(call):
    body = call("reschedule_session", "P001", "parent", session_id="S012", new_datetime="2026-12-28T18:00:00+05:30")
    assert error_code(body) == "forbidden"
    assert "ST008" not in body["error"]["message"] and "Tara" not in body["error"]["message"]


def test_responses_never_carry_contact_fields(call):
    bodies = [
        call("list_students", "C01", "coach"),
        call("list_sessions", "C01", "coach", student_id="ST001"),
        call("get_progress", "C01", "coach", student_id="ST001"),
        call("get_roadmap", "C01", "coach", student_id="ST001"),
    ]
    text = json.dumps(bodies)
    for field in ("phone", "email", "parent_ids", "logged_by", "joined_on"):
        assert f'"{field}"' not in text
