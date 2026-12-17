"""Mutable service state: the live dataset, the action log and id counters.

`reset()` restores the dataset as loaded from disk and empties the action log. The service
also resets on start, so the in-memory state and actions_log.jsonl always agree.
"""

import copy
import json
import threading
from datetime import datetime
from pathlib import Path

from app import clock
from app.data import Dataset, load
from app.faq_search import FaqIndex


class Store:
    def __init__(self, data_dir: Path, log_path: Path):
        self.data_dir = data_dir
        self.log_path = log_path
        self.lock = threading.RLock()
        self._pristine = load(data_dir)
        self.faq_index = FaqIndex(self._pristine.faqs)  # FAQs never change, so one index serves all calls
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.data: Dataset = copy.deepcopy(self._pristine)
            clock.set_now(self.data.now)
            self.actions: list[dict] = []
            self._counters = {"task": 0, "feedback": 0}
            self.log_path.write_text("", encoding="utf-8")

    def next_id(self, kind: str) -> str:
        self._counters[kind] += 1
        prefix = {"task": "T", "feedback": "FB"}[kind]
        return f"{prefix}-{self._counters[kind]:04d}"

    def record_action(self, tool: str, caller_id: str, role: str, args: dict, result: dict) -> None:
        """Append one successful action to memory and to actions_log.jsonl."""
        entry = {
            "ts": clock.iso_ist(clock.now()),
            "tool": tool,
            "caller_id": caller_id,
            "role": role,
            "args": args,
            "result": result,
        }
        self.actions.append(entry)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def actions_for(self, tool: str, student_id: str) -> list[dict]:
        return [a for a in self.actions if a["tool"] == tool and a["result"].get("student_id") == student_id]

    @staticmethod
    def action_time(entry: dict) -> datetime:
        return datetime.fromisoformat(entry["ts"])
