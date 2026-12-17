"""Business rules for moving a session. Each rule cites where it comes from.

Sources:
- F017 (updated 2026-09-01, replaces F002 from 2025-08-10): "at least 12 hours' notice",
  "up to 3 sessions a month".
- F016: "no sessions from 30 December to 3 January".
- Our assumptions (README): the new time also needs 12 hours' notice; a session may not
  overlap another live session of the same mentor or student; sessions run between 08:00
  and 21:00 IST; a paused student's sessions are not moved.
"""

from datetime import date, datetime, time, timedelta

from app.clock import IST, to_ist
from app.data import Dataset, Session
from app.errors import ToolError

NOTICE = timedelta(hours=12)  # F017
MONTHLY_LIMIT = 3  # F017
DAY_START, DAY_END = time(8, 0), time(21, 0)  # assumption; sessions in the data run 11:30-19:45 IST


def in_winter_break(day: date) -> bool:  # F016: 30 Dec to 3 Jan inclusive
    return (day.month == 12 and day.day >= 30) or (day.month == 1 and day.day <= 3)


def _fmt(value: datetime) -> str:
    return to_ist(value).strftime("%a %d %b %Y, %H:%M IST")


def _refuse(message: str, suggested_tool: str | None = None) -> ToolError:
    return ToolError("invalid_request", message, suggested_tool)


def check_session_movable(ds: Dataset, session: Session, now: datetime) -> None:
    student = ds.students[session.student_id]
    if student.status != "active":
        raise _refuse(
            f"Session {session.session_id} cannot be moved: the student's programme is {student.status}.",
            "escalate_to_coach",
        )
    if session.status != "scheduled":
        raise _refuse(f"Session {session.session_id} is {session.status}; only scheduled sessions can be moved.")
    if session.start <= now:
        raise _refuse(
            f"Session {session.session_id} was due on {_fmt(session.start)}, which has already passed, "
            "so it cannot be moved.",
            "escalate_to_coach",
        )
    if session.start - now < NOTICE:
        raise _refuse(
            f"Session {session.session_id} starts on {_fmt(session.start)}, less than 12 hours from now. "
            "Sessions need at least 12 hours' notice to be rescheduled (FAQ F017).",
            "escalate_to_coach",
        )


def check_new_time(ds: Dataset, session: Session, new_start: datetime, now: datetime) -> None:
    new_end = new_start + timedelta(minutes=session.duration_min)
    local_start, local_end = to_ist(new_start), to_ist(new_end)
    if new_start == session.start:
        raise _refuse(f"Session {session.session_id} is already at {_fmt(new_start)}.")
    if new_start <= now:
        raise _refuse(f"The new time {_fmt(new_start)} is in the past.")
    if new_start - now < NOTICE:
        raise _refuse(f"The new time {_fmt(new_start)} is less than 12 hours from now; pick a later time.")
    if in_winter_break(local_start.date()) or in_winter_break((local_end - timedelta(seconds=1)).date()):
        raise _refuse(
            f"The new time {_fmt(new_start)} falls in the winter break (30 December to 3 January, "
            "FAQ F016), when no sessions run."
        )
    if local_start.date() != local_end.date() or not (local_start.time() >= DAY_START and local_end.time() <= DAY_END):
        raise _refuse(f"The new time {_fmt(new_start)} is outside session hours (08:00 to 21:00 IST).")
    for other in ds.sessions.values():
        if other.session_id == session.session_id or other.status != "scheduled":
            continue
        if other.mentor_id != session.mentor_id and other.student_id != session.student_id:
            continue
        other_end = other.start + timedelta(minutes=other.duration_min)
        if new_start < other_end and other.start < new_end:
            who = "the mentor" if other.mentor_id == session.mentor_id else "the student"
            raise _refuse(f"The new time {_fmt(new_start)} clashes with another session for {who}; pick another time.")


def check_monthly_limit(reschedules_this_month: int) -> None:
    if reschedules_this_month >= MONTHLY_LIMIT:
        raise _refuse(
            f"This student has already rescheduled {MONTHLY_LIMIT} sessions this month, the most allowed (FAQ F017).",
            "escalate_to_coach",
        )


def month_key(value: datetime) -> tuple[int, int]:
    local = value.astimezone(IST)
    return local.year, local.month
