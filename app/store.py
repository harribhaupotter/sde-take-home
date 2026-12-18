"""Mutable service state: the live dataset, the action log and id counters.

`reset()` restores the dataset as loaded from disk and empties the action log. On start the
service replays actions_log.jsonl over the original data, so a restart keeps earlier actions:
moved sessions stay moved and new task and feedback ids do not repeat old ones.
"""

import copy
import json
import logging
import threading
from datetime import datetime
from pathlib import Path

from app import clock
from app.data import Dataset, load
from app.faq_search import FaqIndex

log = logging.getLogger("alcovia.store")

ID_PREFIX = {"task": "T", "feedback": "FB"}


class Store:
    def __init__(self, data_dir: Path, log_path: Path):
        self.data_dir = data_dir
        self.log_path = log_path
        self.lock = threading.RLock()
        self._pristine = load(data_dir)
        self.faq_index = FaqIndex(self._pristine.faqs)  # FAQs never change, so one index serves all calls
        self._restore()
        if self.log_path.exists():
            self._replay()
        else:
            self.log_path.write_text("", encoding="utf-8")

    def _restore(self) -> None:
        self.data: Dataset = copy.deepcopy(self._pristine)
        clock.set_now(self.data.now)
        self.actions: list[dict] = []
        self._counters = {"task": 0, "feedback": 0}

    def reset(self) -> None:
        with self.lock:
            self._restore()
            self.log_path.write_text("", encoding="utf-8")

    def _replay(self) -> None:
        """Re-apply the logged actions in order. Only reschedules change data; tasks and feedback
        advance the id counters. A line that cannot be read is skipped and reported, not guessed at."""
        for number, line in enumerate(self.log_path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
                result = entry["result"]
                if entry["tool"] == "reschedule_session":
                    self.data.sessions[result["session_id"]].start = datetime.fromisoformat(result["new_start"])
                elif entry["tool"] == "escalate_to_coach":
                    self._counters["task"] = max(self._counters["task"], int(result["task_id"].split("-")[1]))
                elif entry["tool"] == "log_feedback":
                    self._counters["feedback"] = max(
                        self._counters["feedback"], int(result["feedback_id"].split("-")[1])
                    )
                else:
                    raise ValueError(f"unknown tool {entry['tool']!r}")
            except (ValueError, KeyError, TypeError, IndexError, AttributeError) as err:
                log.warning("actions_log.jsonl line %d skipped on replay: %s", number, err)
                continue
            self.actions.append(entry)
        if self.actions:
            log.info("replayed %d actions from %s", len(self.actions), self.log_path)

    def _format_id(self, kind: str, number: int) -> str:
        return f"{ID_PREFIX[kind]}-{number:04d}"

    def peek_id(self, kind: str) -> str:
        """The id the next record of this kind will get; it is used only once record_action succeeds."""
        return self._format_id(kind, self._counters[kind] + 1)

    def next_id(self, kind: str) -> str:
        self._counters[kind] += 1
        return self._format_id(kind, self._counters[kind])

    def record_action(self, tool: str, caller_id: str, role: str, args: dict, result: dict) -> None:
        """Append one successful action to actions_log.jsonl, then to memory. Callers change state only
        after this returns, so a failed write leaves the service exactly as it was."""
        entry = {
            "ts": clock.iso_ist(clock.now()),
            "tool": tool,
            "caller_id": caller_id,
            "role": role,
            "args": args,
            "result": result,
        }
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.actions.append(entry)

    def actions_for(self, tool: str, student_id: str) -> list[dict]:
        return [a for a in self.actions if a["tool"] == tool and a["result"].get("student_id") == student_id]

    @staticmethod
    def action_time(entry: dict) -> datetime:
        return datetime.fromisoformat(entry["ts"])
