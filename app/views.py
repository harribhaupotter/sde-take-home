"""What a tool may return about each record: explicit field allowlists.

Every response is built from these functions only, never from a raw record, so a field
that is not listed here (contact data, parent links, internal notes for families, who
logged an entry) cannot reach a caller by accident.
"""

from app.clock import iso_ist
from app.data import Faq, ProgressEntry, Session, Student
from app.sanitize import clean_text


def student_view(s: Student) -> dict:
    return {
        "student_id": s.student_id,
        "name": s.name,
        "grade": s.grade,
        "coach_id": s.coach_id,
        "status": s.status,
    }


def roadmap_view(student_id: str, roadmap: dict) -> dict:
    return {
        "student_id": student_id,
        "updated_at": roadmap["updated_at"],
        "goals": [
            {
                "goal_id": g["goal_id"],
                "title": g["title"],
                "milestones": [
                    {
                        "milestone_id": m["milestone_id"],
                        "title": m["title"],
                        "status": m["status"],
                        "due_date": m["due_date"],
                    }
                    for m in g["milestones"]
                ],
            }
            for g in roadmap["goals"]
        ],
    }


def session_view(s: Session, include_internal_note: bool = False) -> dict:
    view = {
        "session_id": s.session_id,
        "student_id": s.student_id,
        "type": s.type,
        "mentor_name": s.mentor_name,
        "start": iso_ist(s.start),
        "duration_min": s.duration_min,
        "status": s.status,
        "summary": clean_text(s.summary_for_family),
    }
    if include_internal_note:
        view["internal_note"] = clean_text(s.internal_note)
    return view


def progress_view(e: ProgressEntry) -> dict:
    return {
        "log_id": e.log_id,
        "student_id": e.student_id,
        "date": e.date.isoformat(),
        "text": clean_text(e.text),
    }


def faq_view(f: Faq) -> dict:
    return {
        "faq_id": f.faq_id,
        "question": f.question,
        "answer": f.answer,
        "updated_at": f.updated_at,
    }
