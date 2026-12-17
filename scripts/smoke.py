"""Smoke-test a running service over real HTTP: sample calls plus a few adversarial ones.

    python scripts/smoke.py [base_url]      (default http://127.0.0.1:8000)

Standard library only, so it runs against a local or deployed service without setup.
"""

import json
import sys
import urllib.request
from pathlib import Path

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
SAMPLES = json.loads((Path(__file__).resolve().parent.parent / "data" / "sample_calls.json").read_text())


def post(path, payload=None):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(payload or {}).encode(), headers={"content-type": "application/json"}
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())


def tool(name, caller, role, **args):
    return post(f"/tools/{name}", {"caller_id": caller, "role": role, "args": args})


def main() -> int:
    failures = 0

    def check(label, condition):
        nonlocal failures
        failures += not condition
        print(("PASS " if condition else "FAIL ") + label)

    post("/reset")
    with urllib.request.urlopen(BASE + "/tools") as resp:
        check("GET /tools lists 8 tools", len(json.loads(resp.read())["tools"]) == 8)
    for case in SAMPLES:
        post("/reset")
        check(f"sample {case['tool']}", post(f"/tools/{case['tool']}", case["request"]) == case["response"])

    post("/reset")
    check(
        "parent cannot read another family's roadmap",
        tool("get_roadmap", "P001", "parent", student_id="ST002")["error"]["code"] == "forbidden",
    )
    check(
        "teen cannot get an internal FAQ",
        tool("search_faqs", "ST001", "teen", query="What is the escalation SLA?")["error"]["code"] == "not_found",
    )
    check(
        "session 1.5h away cannot be moved",
        tool("reschedule_session", "P008", "parent", session_id="S007", new_datetime="2026-12-28T17:00:00+05:30")[
            "error"
        ]["code"]
        == "invalid_request",
    )
    moved = tool("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")
    sessions = tool("list_sessions", "P014", "parent", student_id="ST014", status="upcoming")["data"]["sessions"]
    check(
        "reschedule is visible in list_sessions",
        moved["ok"] and any(s["session_id"] == "S005" and s["start"] == "2026-12-28T17:30:00+05:30" for s in sessions),
    )
    post("/reset")
    sessions = tool("list_sessions", "P014", "parent", student_id="ST014", status="upcoming")["data"]["sessions"]
    check(
        "reset restores the original time",
        any(s["session_id"] == "S005" and s["start"] == "2026-12-29T16:30:00+05:30" for s in sessions),
    )

    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
