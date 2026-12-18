"""The three action tools. A successful call changes state and is appended to actions_log.jsonl;
a refused call changes nothing and logs nothing."""

import re
from datetime import datetime
from typing import Annotated

from pydantic import Field

from app import clock, policy, rules, views
from app.errors import ToolError
from app.tools.reads import ERRORS_STUDENT, OptionalStudentId
from app.tools.registry import Args, Context, Tool


# ---------------------------------------------------------------- reschedule_session
class RescheduleArgs(Args):
    session_id: Annotated[
        str, Field(min_length=1, max_length=20, description="Id of the session to move, e.g. S005, from list_sessions.")
    ]
    new_datetime: Annotated[
        str,
        Field(
            min_length=1,
            max_length=40,
            description="New start date and time as ISO 8601 with a UTC offset, e.g. 2026-12-28T17:30:00+05:30. "
            "A time without an offset is read as India time (IST). If the user gave only a day or only a time, "
            "ask for the other part rather than guessing.",
        ),
    ]


_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_ONLY = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?([+-]\d{2}:?\d{2}|Z)?$")


def parse_new_time(text: str) -> datetime:
    """Read new_datetime. A day without a time, or a time without a day, is a question for the
    user, not an error: we never pick the missing half for them."""
    if _DATE_ONLY.match(text):
        raise ToolError(
            "needs_clarification",
            "new_datetime has a date but no time. Ask the user what time they want, then call again "
            "with a full date and time, e.g. 2026-12-28T17:30:00+05:30.",
        )
    if _TIME_ONLY.match(text):
        raise ToolError(
            "needs_clarification",
            "new_datetime has a time but no date. Ask the user which day they want, then call again "
            "with a full date and time, e.g. 2026-12-28T17:30:00+05:30.",
        )
    try:
        return clock.parse_datetime(text)
    except ValueError:
        raise ToolError(
            "invalid_request",
            "Invalid arguments. new_datetime: must be an ISO 8601 date and time, e.g. 2026-12-28T17:30:00+05:30.",
        ) from None


def reschedule_session(ctx: Context, args: RescheduleArgs) -> dict:
    session = policy.require_session(ctx.ds, ctx.caller, args.session_id)  # access first: no hints to outsiders
    new_start = parse_new_time(args.new_datetime)
    rules.check_session_movable(ctx.ds, session, ctx.now)
    rules.check_new_time(ctx.ds, session, new_start, ctx.now)
    this_month = rules.month_key(ctx.now)
    done = [
        a
        for a in ctx.store.actions_for("reschedule_session", session.student_id)
        if rules.month_key(ctx.store.action_time(a)) == this_month
    ]
    rules.check_monthly_limit(len(done))

    previous = session.start
    ctx.store.record_action(  # written to the log first: if that fails, the session does not move
        "reschedule_session",
        ctx.caller.caller_id,
        ctx.caller.role,
        {"session_id": session.session_id, "new_datetime": args.new_datetime},
        {
            "session_id": session.session_id,
            "student_id": session.student_id,
            "previous_start": clock.iso_ist(previous),
            "new_start": clock.iso_ist(new_start),
        },
    )
    session.start = new_start
    view = views.session_view(session, include_internal_note=policy.sees_internal_notes(ctx.caller))
    return {"session": view}


# ---------------------------------------------------------------- escalate_to_coach
class EscalateArgs(Args):
    student_id: OptionalStudentId
    reason: Annotated[
        str,
        Field(
            min_length=1,
            max_length=60,
            description="Short label for why a person is needed, preferably one of: mentor_change, schedule_issue "
            "(including requests the reschedule rules refuse), wellbeing_concern, progress_concern, complaint, "
            "billing, other.",
        ),
    ]
    summary: Annotated[
        str,
        Field(
            min_length=1,
            max_length=2000,
            description="What the coach needs to know and do, in plain words, including what the user asked for "
            "and any preferences (e.g. preferred times). Do not include phone numbers or other contact details.",
        ),
    ]


def escalate_to_coach(ctx: Context, args: EscalateArgs) -> dict:
    student = policy.resolve_student(ctx.ds, ctx.caller, args.student_id)
    coach_id = policy.assigned_coach(ctx.ds, student)
    task = {
        "task_id": ctx.store.peek_id("task"),
        "student_id": student.student_id,
        "coach_id": coach_id,
        "reason": args.reason,
    }
    ctx.store.record_action(
        "escalate_to_coach",
        ctx.caller.caller_id,
        ctx.caller.role,
        {"student_id": student.student_id, "reason": args.reason, "summary": args.summary},
        task,
    )
    ctx.store.next_id("task")
    return {"task": task}


# ---------------------------------------------------------------- log_feedback
class FeedbackArgs(Args):
    student_id: OptionalStudentId
    text: Annotated[
        str,
        Field(
            min_length=1,
            max_length=2000,
            description="The feedback or complaint, close to the user's own words.",
        ),
    ]


def log_feedback(ctx: Context, args: FeedbackArgs) -> dict:
    student = policy.resolve_student(ctx.ds, ctx.caller, args.student_id)
    feedback = {"feedback_id": ctx.store.peek_id("feedback"), "student_id": student.student_id}
    ctx.store.record_action(
        "log_feedback",
        ctx.caller.caller_id,
        ctx.caller.role,
        {"student_id": student.student_id, "text": args.text},
        feedback,
    )
    ctx.store.next_id("feedback")
    return {"feedback": feedback}


TOOLS = [
    Tool(
        "reschedule_session",
        "Move one of a student's scheduled sessions to a new start time. This really changes the family's "
        "calendar: only call it after the user has clearly asked for a specific new time. Get session_id from "
        "list_sessions. Rules (FAQ F017, F016): the session must be scheduled, not cancelled or past, and start "
        "at least 12 hours from now; the new time must be at least 12 hours from now, "
        "outside the winter break (30 Dec to 3 Jan) and must not clash with the mentor's or "
        "student's other sessions; a student can reschedule at most 3 sessions a month. Returns the updated "
        "session. Errors: invalid_request = a rule refused the change or an argument is wrong; the message says "
        "which, so tell the user and, if they still need help, offer escalate_to_coach; needs_clarification = "
        "new_datetime has only a date or only a time: ask the user for the missing part; forbidden = the "
        "session belongs to a student this user may not act for; not_found = no such session_id.",
        RescheduleArgs,
        reschedule_session,
        is_action=True,
    ),
    Tool(
        "escalate_to_coach",
        "Create a task for the student's coach when the user needs a person: a mentor change, a scheduling "
        "request the rules refused, a wellbeing or progress concern, a billing question, or anything the other "
        "tools and FAQs cannot answer. The coach is found automatically from the student (a coach may also "
        "use it to file a follow-up task for their own student). Returns the task_id and coach_id; nothing is "
        "sent to anyone else. " + ERRORS_STUDENT,
        EscalateArgs,
        escalate_to_coach,
        is_action=True,
    ),
    Tool(
        "log_feedback",
        "Record feedback or a complaint about the programme for a student (e.g. 'the workshop was too fast'). "
        "Use when the user wants to give feedback rather than get something done; if they need action, use "
        "escalate_to_coach. Returns a feedback_id. " + ERRORS_STUDENT,
        FeedbackArgs,
        log_feedback,
        is_action=True,
    ),
]
