"""Do the tests notice when a rule breaks? Break one rule at a time and run the suite.

Each mutation below is a one-line change that weakens a single privacy rule or business rule.
It is applied to a temporary copy of the repo (the real files are never touched) and the full
suite is run there. A mutation the suite still passes on "survived": that rule is untested.

    uv run python scripts/mutation_check.py          # all mutations, about a minute
    uv run python scripts/mutation_check.py notice   # only those whose name contains "notice"
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (name, file, exact original text, replacement)
MUTATIONS = [
    # privacy
    ("teen sees every student", "app/policy.py", "ids = {caller.caller_id}", "ids = set(ds.students)"),
    (
        "parent link needs only one side",
        "app/policy.py",
        "if sid in ds.students and caller.caller_id in ds.students[sid].parent_ids",
        "if sid in ds.students",
    ),
    (
        "coach link needs only one side",
        "app/policy.py",
        "if sid in ds.students and ds.students[sid].coach_id == caller.caller_id",
        "if sid in ds.students",
    ),
    ("families see internal notes", "app/policy.py", 'return caller.role == "coach"', "return True"),
    (
        "families see internal FAQs",
        "app/policy.py",
        'return {"all", "internal"} if caller.role == "coach" else {"all"}',
        'return {"all", "internal"}',
    ),
    (
        "hidden FAQ falls through to the next match",
        "app/faq_search.py",
        "if not scored or scored[0][0].audience not in audiences:",
        "if not scored:",
    ),
    (
        "injection text is not removed",
        "app/sanitize.py",
        "if text is None or not looks_like_injection(text):",
        "if True:",
    ),
    # FAQ correctness
    (
        "superseded FAQs are searchable",
        "app/faq_search.py",
        "live = [f for f in faqs if f.superseded_by is None]",
        "live = list(faqs)",
    ),
    ("FAQ threshold too loose", "app/faq_search.py", "THRESHOLD = 0.5", "THRESHOLD = 0.3"),
    (
        "generic words treated as subjects",
        "app/faq_search.py",
        "GENERIC = frozenset(_stem(w) for w in GENERIC_WORDS)",
        "GENERIC = frozenset()",
    ),
    (
        "query subjects need not be covered",
        "app/faq_search.py",
        "if covered * 2 <= sum(subjects.values()):",
        "if False:",
    ),
    # reschedule rules
    ("paused students can reschedule", "app/rules.py", 'if student.status != "active":', "if False:"),
    ("past sessions can move", "app/rules.py", "if session.start <= now:", "if False:"),
    (
        "notice on the current time off by a minute",
        "app/rules.py",
        "if session.start - now < NOTICE:",
        "if session.start - now < NOTICE - timedelta(minutes=1):",
    ),
    (
        "notice on the new time off by a minute",
        "app/rules.py",
        "if new_start - now < NOTICE:",
        "if new_start - now < NOTICE - timedelta(minutes=1):",
    ),
    ("monthly limit raised", "app/rules.py", "MONTHLY_LIMIT = 3", "MONTHLY_LIMIT = 4"),
    ("winter break starts a day late", "app/rules.py", "day.day >= 30", "day.day >= 31"),
    (
        "winter break checks only the start",
        "app/rules.py",
        " or in_winter_break((local_end - timedelta(seconds=1)).date())",
        "",
    ),
    (
        "mentor clashes ignored",
        "app/rules.py",
        "if other.mentor_id != session.mentor_id and other.student_id != session.student_id:",
        "if other.student_id != session.student_id:",
    ),
    (
        "back-to-back counted as a clash",
        "app/rules.py",
        "if new_start < other_end and other.start < new_end:",
        "if new_start <= other_end and other.start <= new_end:",
    ),
    ("same time accepted as a move", "app/rules.py", "if new_start == session.start:", "if False:"),
    # inputs and state
    ("date-only time not questioned", "app/tools/actions.py", "if _DATE_ONLY.match(text):", "if False:"),
    ("progress 'from' made exclusive", "app/tools/reads.py", "e.date >= start", "e.date > start"),
    (
        "reset keeps the log",
        "app/store.py",
        '            self._restore()\n            self.log_path.write_text("", encoding="utf-8")',
        "            self._restore()",
    ),
    ("restart forgets the log", "app/store.py", "            self._replay()", "            pass"),
    (
        "escalation to a missing coach",
        "app/tools/actions.py",
        "coach_id = policy.assigned_coach(ctx.ds, student)",
        "coach_id = student.coach_id",
    ),
]


def run(name: str, path: str, old: str, new: str) -> bool:
    """True if the suite fails on the mutant (the mutation is caught)."""
    with tempfile.TemporaryDirectory(prefix="alcovia-mutant-") as tmp:
        copy = Path(tmp)
        for folder in ("app", "tests", "data"):
            shutil.copytree(ROOT / folder, copy / folder, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(ROOT / "pyproject.toml", copy / "pyproject.toml")
        target = copy / path
        source = target.read_text(encoding="utf-8")
        if source.count(old) != 1:
            raise SystemExit(f"{name}: expected the original text exactly once in {path}, found {source.count(old)}")
        target.write_text(source.replace(old, new), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:warnings", "-p", "no:cacheprovider"],
            cwd=copy,
            capture_output=True,
            text=True,
            timeout=300,
        )
        return result.returncode != 0


def main() -> int:
    wanted = sys.argv[1] if len(sys.argv) > 1 else ""
    chosen = [m for m in MUTATIONS if wanted in m[0]]
    survived = []
    for name, path, old, new in chosen:
        caught = run(name, path, old, new)
        print(f"{'caught  ' if caught else 'SURVIVED'}  {name}", flush=True)
        if not caught:
            survived.append(name)
    print(f"\n{len(chosen) - len(survived)}/{len(chosen)} mutations caught by the tests.")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
