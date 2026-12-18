"""Who may see and do what. Every access decision in the service is made in this module.

Model: the caller's identity (`caller_id` + `role`) arrives authenticated from the app.
- a teen may act only for themselves
- a parent may act for a student only if parents.json and students.json both link them
- a coach may act for a student only if coaches.json and students.json both assign them
Both sides of a link must agree (fail closed): a one-sided link in the data grants nothing.

Refusal messages name only what the caller already sent; they never reveal another
student's name, coach, parent or sessions.
"""

from dataclasses import dataclass

from app.data import Dataset, Session, Student
from app.errors import ToolError

ROLES = ("teen", "parent", "coach")

# Which roles may call each action tool. Every tool is open to every role today and is then
# scoped per student; the table is kept so a role can be shut out of a tool in one place.
ACTION_ROLES = {
    "reschedule_session": {"teen", "parent", "coach"},
    "escalate_to_coach": {"teen", "parent", "coach"},
    "log_feedback": {"teen", "parent", "coach"},
}


@dataclass(frozen=True)
class Caller:
    caller_id: str
    role: str


def resolve_caller(ds: Dataset, caller_id: str, role: str) -> Caller:
    cid = caller_id.strip().upper()
    known = {
        "teen": cid in ds.students,
        "parent": cid in ds.parents,
        "coach": cid in ds.coaches,
    }[role]
    if not known:
        raise ToolError("forbidden", f"Caller {cid} is not a known {role}; no data can be returned.")
    return Caller(cid, role)


def require_tool_role(caller: Caller, tool: str) -> None:
    allowed = ACTION_ROLES.get(tool)
    if allowed is not None and caller.role not in allowed:
        raise ToolError("forbidden", f"A {caller.role} cannot call {tool}.")


def students_in_scope(ds: Dataset, caller: Caller) -> list[Student]:
    if caller.role == "teen":
        ids = {caller.caller_id}
    elif caller.role == "parent":
        ids = {
            sid
            for sid in ds.parents[caller.caller_id].student_ids
            if sid in ds.students and caller.caller_id in ds.students[sid].parent_ids
        }
    else:
        ids = {
            sid
            for sid in ds.coaches[caller.caller_id].student_ids
            if sid in ds.students and ds.students[sid].coach_id == caller.caller_id
        }
    return sorted((ds.students[s] for s in ids if s in ds.students), key=lambda s: s.student_id)


def require_student(ds: Dataset, caller: Caller, student_id: str) -> Student:
    sid = student_id.strip().upper()
    if sid not in ds.students:
        raise ToolError("not_found", f"There is no student with id {sid}.", suggested_tool="list_students")
    if all(s.student_id != sid for s in students_in_scope(ds, caller)):
        raise ToolError(
            "forbidden",
            f"You are not allowed to access student {sid}. Only students returned by list_students "
            "for this caller can be used.",
        )
    return ds.students[sid]


def resolve_student(ds: Dataset, caller: Caller, student_id: str | None) -> Student:
    """The student a call is about; when omitted, the caller's only student, if unambiguous."""
    if student_id is not None:
        return require_student(ds, caller, student_id)
    scope = students_in_scope(ds, caller)
    if len(scope) == 1:
        return scope[0]
    if not scope:
        raise ToolError("forbidden", "This caller is not linked to any student.")
    options = ", ".join(f"{s.student_id} ({s.name})" for s in scope)
    raise ToolError(
        "needs_clarification",
        f"student_id is required because this caller can act for several students: {options}. "
        "Ask the user which one they mean, then call again with that student_id.",
    )


def require_session(ds: Dataset, caller: Caller, session_id: str) -> Session:
    sid = session_id.strip().upper()
    session = ds.sessions.get(sid)
    if session is None:
        raise ToolError("not_found", f"There is no session with id {sid}.", suggested_tool="list_sessions")
    if all(s.student_id != session.student_id for s in students_in_scope(ds, caller)):
        raise ToolError("forbidden", f"You are not allowed to access session {sid}.")
    return session


def assigned_coach(ds: Dataset, student: Student) -> str:
    """The coach an escalation goes to. Both sides of the data must agree, or no task is created:
    an escalation reported as filed but routed to nobody would be a wrong answer presented as right."""
    coach = ds.coaches.get(student.coach_id or "")
    if coach is None or student.student_id not in coach.student_ids:
        raise ToolError(
            "not_found",
            f"Student {student.student_id} has no assigned coach on record, so no task was created. "
            "Tell the user their request could not be passed on yet.",
        )
    return coach.coach_id


def faq_audiences(caller: Caller) -> set[str]:
    return {"all", "internal"} if caller.role == "coach" else {"all"}


def sees_internal_notes(caller: Caller) -> bool:
    return caller.role == "coach"
