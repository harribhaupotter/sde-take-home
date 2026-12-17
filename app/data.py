"""Load data/*.json and clean it once, so no tool has to know about the mess.

Personal contact data (phone numbers, email addresses) is dropped here, at load time: no
tool needs it, so it never enters memory and cannot leak through any code path.

Cleaning done here (each item is a quirk found in the data, see README):
- ids are upper-cased (progress log L010 has "st003")
- names are trimmed, and an all-lowercase name is capitalised (ST011 is " aarav khanna")
- session times are parsed as aware datetimes (S007 and S008 are in UTC, the rest in IST)
- exact duplicate sessions are dropped (S057 appears twice)
- the string "None" and empty strings in session notes become None (S011)
- progress dates in DD/MM/YYYY form are read as day/month (L006, L023, L042)
- among FAQs that ask the same question, only the most recently updated one is kept live
  (F002 is superseded by F017, F003 by F018)
"""

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from app.clock import parse_datetime

log = logging.getLogger("alcovia.data")


@dataclass(frozen=True)
class Student:
    student_id: str
    name: str
    grade: int
    coach_id: str
    parent_ids: frozenset[str]
    status: str
    joined_on: str


@dataclass(frozen=True)
class Parent:
    parent_id: str
    student_ids: frozenset[str]


@dataclass(frozen=True)
class Coach:
    coach_id: str
    name: str
    student_ids: frozenset[str]


@dataclass
class Session:
    session_id: str
    student_id: str
    mentor_id: str
    mentor_name: str
    type: str
    start: datetime
    duration_min: int
    status: str
    internal_note: str | None
    summary_for_family: str | None


@dataclass(frozen=True)
class ProgressEntry:
    log_id: str
    student_id: str
    date: date
    text: str


@dataclass(frozen=True)
class Faq:
    faq_id: str
    question: str
    answer: str
    category: str
    updated_at: str
    audience: str
    superseded_by: str | None = None


@dataclass
class Dataset:
    now: datetime
    students: dict[str, Student]
    parents: dict[str, Parent]
    coaches: dict[str, Coach]
    roadmaps: dict[str, dict]
    sessions: dict[str, Session]
    progress: list[ProgressEntry]
    faqs: list[Faq]
    warnings: list[str] = field(default_factory=list)


def _id(value: str) -> str:
    return value.strip().upper()


def clean_name(raw: str) -> str:
    name = " ".join(raw.split())
    if name == name.lower():
        name = " ".join(part.capitalize() for part in name.split(" "))
    return name


def _note(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = raw.strip()
    return None if text in ("", "None", "null") else text


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def parse_log_date(raw: str) -> date:
    text = raw.strip()
    if _ISO_DATE.match(text):
        return date.fromisoformat(text)
    match = _DMY_DATE.match(text)
    if match:  # Indian convention: day first. 17/12/2026 confirms it.
        day, month, year = (int(g) for g in match.groups())
        return date(year, month, day)
    raise ValueError(f"unrecognised date {raw!r}")


def _read(data_dir: Path, name: str):
    return json.loads((data_dir / name).read_text(encoding="utf-8"))


def load(data_dir: Path) -> Dataset:
    warnings: list[str] = []
    meta = _read(data_dir, "meta.json")
    now = parse_datetime(meta["now"])

    students = {}
    for raw in _read(data_dir, "students.json"):
        sid = _id(raw["student_id"])
        students[sid] = Student(
            student_id=sid,
            name=clean_name(raw["name"]),
            grade=int(raw["grade"]),
            coach_id=_id(raw["coach_id"]),
            parent_ids=frozenset(_id(p) for p in raw.get("parent_ids", [])),
            status=raw["status"].strip().lower(),
            joined_on=raw["joined_on"],
        )

    parents = {
        _id(raw["parent_id"]): Parent(_id(raw["parent_id"]), frozenset(_id(s) for s in raw["student_ids"]))
        for raw in _read(data_dir, "parents.json")
    }
    coaches = {
        _id(raw["coach_id"]): Coach(
            _id(raw["coach_id"]), clean_name(raw["name"]), frozenset(_id(s) for s in raw["student_ids"])
        )
        for raw in _read(data_dir, "coaches.json")
    }

    roadmaps = {}
    for raw in _read(data_dir, "roadmaps.json"):
        sid = _id(raw["student_id"])
        roadmaps[sid] = {
            "updated_at": raw["updated_at"],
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
                for g in raw["goals"]
            ],
        }

    sessions: dict[str, Session] = {}
    for raw in _read(data_dir, "sessions.json"):
        session = Session(
            session_id=_id(raw["session_id"]),
            student_id=_id(raw["student_id"]),
            mentor_id=_id(raw["mentor_id"]),
            mentor_name=raw["mentor_name"].strip(),
            type=raw["type"],
            start=parse_datetime(raw["start"]),
            duration_min=int(raw["duration_min"]),
            status=raw["status"].strip().lower(),
            internal_note=_note(raw.get("internal_note")),
            summary_for_family=_note(raw.get("summary_for_family")),
        )
        existing = sessions.get(session.session_id)
        if existing is not None:
            if existing != session:
                warnings.append(f"conflicting duplicate {session.session_id}; kept the first")
            else:
                warnings.append(f"dropped exact duplicate {session.session_id}")
            continue
        sessions[session.session_id] = session

    progress = []
    for raw in _read(data_dir, "progress_logs.json"):
        progress.append(
            ProgressEntry(
                log_id=_id(raw["log_id"]),
                student_id=_id(raw["student_id"]),
                date=parse_log_date(raw["date"]),
                text=raw["text"].strip(),
            )
        )

    faqs = _dedupe_faqs(
        [
            Faq(
                faq_id=_id(raw["faq_id"]),
                question=raw["question"].strip(),
                answer=raw["answer"].strip(),
                category=raw.get("category", ""),
                updated_at=raw["updated_at"],
                audience=raw.get("audience", "all").strip().lower(),
            )
            for raw in _read(data_dir, "faqs.json")
        ]
    )

    for warning in warnings:
        log.info("data: %s", warning)
    return Dataset(now, students, parents, coaches, roadmaps, sessions, progress, faqs, warnings)


def _question_key(question: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", question.lower()).strip()


def _dedupe_faqs(faqs: list[Faq]) -> list[Faq]:
    newest: dict[tuple[str, str], Faq] = {}
    for faq in faqs:
        key = (_question_key(faq.question), faq.audience)
        if key not in newest or faq.updated_at > newest[key].updated_at:
            newest[key] = faq
    result = []
    for faq in faqs:
        winner = newest[(_question_key(faq.question), faq.audience)]
        if winner.faq_id != faq.faq_id:
            faq = Faq(**{**faq.__dict__, "superseded_by": winner.faq_id})
        result.append(faq)
    return result
