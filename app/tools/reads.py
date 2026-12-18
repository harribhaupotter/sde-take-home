"""The five read tools."""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, field_validator

from app import policy, views
from app.errors import ToolError
from app.tools.registry import Args, Context, Tool

STUDENT_ID_DOC = (
    "Student id such as ST001, taken from list_students. Optional when the caller acts for exactly one "
    "student (a teen, or a parent with one child); otherwise required."
)
OptionalStudentId = Annotated[str | None, Field(default=None, min_length=1, max_length=20, description=STUDENT_ID_DOC)]


# ---------------------------------------------------------------- list_students
class ListStudentsArgs(Args):
    name: Annotated[
        str | None,
        Field(
            default=None,
            min_length=1,
            max_length=100,
            description="Optional part of a student's name, e.g. 'Aarav'. Case and extra spaces are ignored.",
        ),
    ]


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def list_students(ctx: Context, args: ListStudentsArgs) -> dict:
    students = policy.students_in_scope(ctx.ds, ctx.caller)
    if args.name is not None:
        wanted = _norm(args.name)
        students = [s for s in students if wanted in _norm(s.name)]
    return {"students": [views.student_view(s) for s in students]}


# ---------------------------------------------------------------- get_roadmap
class StudentArgs(Args):
    student_id: OptionalStudentId


_NOT_DONE = re.compile(
    r"\b(pending|incomplete|unfinished|not (yet )?(submitted|done|finished|completed?|started))\b", re.IGNORECASE
)


def roadmap_warnings(ctx: Context, student_id: str, roadmap: dict) -> list[str]:
    """Flag a milestone marked done that a later progress entry, naming it, says is not done.

    The two records disagree and neither can be preferred, so the tool reports both rather than
    presenting the roadmap's status as settled (ST002-G1-M2 vs L057 in the data)."""
    updated = date.fromisoformat(roadmap["updated_at"])
    later = [e for e in ctx.ds.progress if e.student_id == student_id and e.date > updated]
    found = []
    for goal in roadmap["goals"]:
        for m in goal["milestones"]:
            if m["status"] != "done":
                continue
            for e in later:
                if m["title"].casefold() in e.text.casefold() and _NOT_DONE.search(e.text):
                    found.append(
                        f"Milestone {m['milestone_id']} ('{m['title']}') is 'done' on this roadmap (updated "
                        f"{roadmap['updated_at']}), but the later progress entry {e.log_id} ({e.date.isoformat()}) "
                        "says it is not done yet. Tell the user the records disagree; do not state either as fact."
                    )
    return found


def get_roadmap(ctx: Context, args: StudentArgs) -> dict:
    student = policy.resolve_student(ctx.ds, ctx.caller, args.student_id)
    roadmap = ctx.ds.roadmaps.get(student.student_id)
    if roadmap is None:
        raise ToolError(
            "not_found",
            f"Student {student.student_id} has no roadmap on record yet (joined {student.joined_on}). "
            "Do not describe goals or milestones for this student.",
            suggested_tool="escalate_to_coach",
        )
    view = views.roadmap_view(student.student_id, roadmap)
    warnings = roadmap_warnings(ctx, student.student_id, roadmap)
    if warnings:  # only present when there is something to flag, so the usual shape is unchanged
        view["warnings"] = warnings
    return view


# ---------------------------------------------------------------- list_sessions
class ListSessionsArgs(Args):
    student_id: OptionalStudentId
    status: Annotated[
        Literal["upcoming", "past"] | None,
        Field(
            default=None,
            description="'upcoming' = scheduled sessions that have not started yet; 'past' = sessions whose "
            "start time has passed, whatever their status. Omit for all sessions.",
        ),
    ]


def list_sessions(ctx: Context, args: ListSessionsArgs) -> dict:
    student = policy.resolve_student(ctx.ds, ctx.caller, args.student_id)
    sessions = [s for s in ctx.ds.sessions.values() if s.student_id == student.student_id]
    if args.status == "upcoming":
        sessions = [s for s in sessions if s.start > ctx.now and s.status == "scheduled"]
    elif args.status == "past":
        sessions = [s for s in sessions if s.start <= ctx.now]
    sessions.sort(key=lambda s: (s.start, s.session_id))
    internal = policy.sees_internal_notes(ctx.caller)
    return {"sessions": [views.session_view(s, include_internal_note=internal) for s in sessions]}


# ---------------------------------------------------------------- get_progress
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GetProgressArgs(Args):
    student_id: OptionalStudentId
    from_: Annotated[
        str | None,
        Field(default=None, alias="from", description="First day to include, YYYY-MM-DD (inclusive). Optional."),
    ]
    to: Annotated[
        str | None,
        Field(default=None, description="Last day to include, YYYY-MM-DD (inclusive). Optional."),
    ]

    @field_validator("from_", "to")
    @classmethod
    def _iso_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _DATE.match(value):
            raise ValueError("must be a date in YYYY-MM-DD form")
        try:
            date.fromisoformat(value)
        except ValueError:
            raise ValueError("is not a real calendar date") from None
        return value


def get_progress(ctx: Context, args: GetProgressArgs) -> dict:
    start = date.fromisoformat(args.from_) if args.from_ else None
    end = date.fromisoformat(args.to) if args.to else None
    if start and end and start > end:
        raise ToolError("invalid_request", "'from' must be on or before 'to'.")
    student = policy.resolve_student(ctx.ds, ctx.caller, args.student_id)
    entries = [
        e
        for e in ctx.ds.progress
        if e.student_id == student.student_id and (start is None or e.date >= start) and (end is None or e.date <= end)
    ]
    entries.sort(key=lambda e: (e.date, e.log_id))
    return {"entries": [views.progress_view(e) for e in entries]}


# ---------------------------------------------------------------- search_faqs
class SearchFaqsArgs(Args):
    query: Annotated[
        str,
        Field(
            min_length=2,
            max_length=300,
            description="The user's question in their own words, e.g. 'can I move my session?'.",
        ),
    ]


def search_faqs(ctx: Context, args: SearchFaqsArgs) -> dict:
    hits = ctx.store.faq_index.search(args.query, policy.faq_audiences(ctx.caller))
    if not hits:
        raise ToolError(
            "not_found",
            "No programme FAQ answers this question. Do not guess an answer; tell the user you don't have "
            "that information, and offer to pass the question to their coach.",
            suggested_tool="escalate_to_coach",
        )
    return {"results": [views.faq_view(faq) for faq, _ in hits]}


ERRORS_STUDENT = (
    "Errors: forbidden = the caller may not see this student (do not retry with other ids); "
    "not_found = no such student id; needs_clarification = student_id was omitted and the caller has "
    "several students: ask the user which one, then call again; invalid_request = bad arguments, "
    "the message names the field."
)

TOOLS = [
    Tool(
        "list_students",
        "List the students the current user is allowed to act for, with student_id, name, grade, coach_id and "
        "status ('active' or 'paused'). Call this first to turn a name ('my son', 'Aarav') into a student_id "
        "for the other tools. A teen sees only themselves, a parent their own children, a coach their assigned "
        "students. The optional name filter matches any part of the name; it can return several students with "
        "the same first name, in which case ask the user which one they mean. An empty list means no student "
        "with that name is linked to this user; it does not mean the student does not exist elsewhere. "
        "Errors: invalid_request = bad arguments.",
        ListStudentsArgs,
        list_students,
    ),
    Tool(
        "get_roadmap",
        "Get a student's roadmap: their goals, each with milestones that have a title, status ('done', "
        "'in_progress' or 'not_started') and due_date. Use it for questions like 'what's left on the roadmap?' "
        "or 'is the prototype done?'. updated_at says when the roadmap was last updated; mention it if a "
        "status might be out of date. A milestone that is not done and past its due_date is overdue. If the "
        "response has a 'warnings' list, a later progress entry contradicts a milestone's status: tell the user "
        "the records disagree rather than picking one. "
        "not_found with a student that exists means no roadmap has been set up yet: say so, never invent goals. "
        + ERRORS_STUDENT,
        StudentArgs,
        get_roadmap,
    ),
    Tool(
        "list_sessions",
        "List a student's mentor sessions, earliest first: session_id, mentor_name, start (ISO time in India "
        "time, +05:30), duration_min, status ('scheduled', 'completed' or 'cancelled') and summary (what the "
        "family may know about a past session, or null). Use status='upcoming' for 'when is my next session?' "
        "and status='past' for what happened in earlier sessions. Use the session_id from here to call "
        "reschedule_session. For coaches only, each session also has internal_note, which is staff-only: never "
        "repeat it to a teen or parent. " + ERRORS_STUDENT,
        ListSessionsArgs,
        list_sessions,
    ),
    Tool(
        "get_progress",
        "Get a student's dated progress entries written by their coach, earliest first, optionally limited "
        "to a date range ('from' and 'to', both YYYY-MM-DD and inclusive). An empty list means nothing was "
        "logged in that range; say that rather than guessing how the student is doing. " + ERRORS_STUDENT,
        GetProgressArgs,
        get_progress,
    ),
    Tool(
        "search_faqs",
        "Search the programme FAQs (sessions, rescheduling rules, refunds, payments, workshops, breaks, the app, "
        "privacy, certificates and so on) with the user's question. Returns the best-matching entries first, "
        "each with question, answer and updated_at; answer from the first result and quote its wording. Only "
        "current answers are returned: older versions of the same question are left out. Errors: not_found = "
        "no FAQ answers this question, so do not answer from your own knowledge: say you don't know and offer "
        "escalate_to_coach; invalid_request = the query is empty or too long.",
        SearchFaqsArgs,
        search_faqs,
    ),
]
