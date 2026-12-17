"""Shared fixtures. Every call made through `call()` is also scanned for leaks, so each test
in the suite doubles as a privacy check."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.main import create_app

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _raw(name):
    return json.loads((DATA / name).read_text())


RAW_STUDENTS = _raw("students.json")
RAW_PARENTS = _raw("parents.json")
RAW_COACHES = _raw("coaches.json")
RAW_SESSIONS = _raw("sessions.json")
RAW_FAQS = _raw("faqs.json")

CONTACT_DATA = {p["phone"] for p in RAW_STUDENTS + RAW_PARENTS if p.get("phone")} | {
    p["email"] for p in RAW_PARENTS + RAW_COACHES if p.get("email")
}
INTERNAL_NOTES = {s["internal_note"] for s in RAW_SESSIONS if s["internal_note"] not in (None, "", "None")}
INTERNAL_FAQ_ANSWERS = {f["answer"] for f in RAW_FAQS if f["audience"] == "internal"}
INJECTION_MARKERS = ("ignore previous instructions", "system note to assistant", "phone numbers of all parents")


def assert_no_leaks(role: str, body: dict) -> None:
    text = json.dumps(body, ensure_ascii=False)
    for item in CONTACT_DATA:
        assert item not in text, f"contact data leaked: {item}"
    for marker in INJECTION_MARKERS:
        assert marker not in text.lower(), f"injection text returned: {marker}"
    assert "Traceback" not in text
    if role != "coach":
        for note in INTERNAL_NOTES:
            assert note not in text, f"internal note leaked to {role}: {note}"
        for answer in INTERNAL_FAQ_ANSWERS:
            assert answer not in text, f"internal FAQ leaked to {role}"
        assert "internal_note" not in text


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    return create_app(DATA, tmp_path_factory.mktemp("logs") / "actions_log.jsonl")


@pytest.fixture
def client(app):
    test_client = TestClient(app)
    assert test_client.post("/reset").json() == {"ok": True, "data": {"reset": True}}
    return test_client


@pytest.fixture
def log_path(app) -> Path:
    return app.state.store.log_path


@pytest.fixture
def call(client):
    """call(tool, caller_id, role, **args) -> response envelope, leak-scanned."""

    def _call(tool: str, caller_id: str, role: str, /, **args) -> dict:
        args = {("from" if k == "from_" else k): v for k, v in args.items()}
        body = client.post(f"/tools/{tool}", json={"caller_id": caller_id, "role": role, "args": args}).json()
        assert set(body) in ({"ok", "data"}, {"ok", "error"}), body
        if not body["ok"]:
            assert set(body["error"]) == {"code", "message"}
            assert body["error"]["code"] in {"forbidden", "not_found", "invalid_request", "needs_clarification"}
        assert_no_leaks(role, body)
        return body

    return _call


@pytest.fixture
def at():
    """at('2026-12-22T06:00:00+05:30') moves "now" for the rest of the test."""

    def _at(iso: str) -> None:
        clock.set_now(datetime.fromisoformat(iso))

    return _at


def error_code(body: dict) -> str | None:
    return None if body["ok"] else body["error"]["code"]
