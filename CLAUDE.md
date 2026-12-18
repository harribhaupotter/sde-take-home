# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

The Alcovia SDE Intern take-home: an HTTP **tool layer** (8 tools) for a future AI assistant that serves teens, parents and coaches. `ASSIGNMENT.md` is the brief and wins over anything here; `README.md` records every decision and assumption. It is graded by a hidden automated script, so the wire format must never change.

## Commands

```bash
uv run app                                   # serve on 127.0.0.1:8000 (PORT/HOST override)
uv run pytest                                # full suite; -s prints the FAQ and injection eval reports
uv run pytest tests/test_reschedule_rules.py::test_notice_of_11h59m_is_refused   # one test
uv run ruff check . && uv run ruff format .  # lint and format (line length 120)
python scripts/smoke.py http://127.0.0.1:8000  # stdlib-only check against a running server
docker compose up                            # container on port 8000
uv run python scripts/mutation_check.py [name]  # break each rule in a temp copy; tests must fail (~2 min)
```

## Contract (do not change)

- `POST /tools/<name>` with `{caller_id, role, args}` → `{"ok": true, "data": ...}` or `{"ok": false, "error": {"code", "message"}}`, always HTTP 200. Codes: `forbidden`, `not_found`, `invalid_request`, `needs_clarification` only.
- `data` shapes are fixed by `data/sample_calls.json`; `tests/test_contract.py` replays them exactly.
- `GET /tools` → `{"tools": [{name, description, input_schema, parameters}], "identity", "error_codes"}`. The two schema keys hold the same schema. Descriptions are written for an LLM reader: what to call, what to pass, what each error means.
- `POST /reset` restores the data and empties `actions_log.jsonl`. On start, `Store` replays the existing log, so actions survive a restart.
- Unknown routes and methods also get the envelope (with HTTP 404/405), via the exception handler in `main.py`.
- "Now" comes from `data/meta.json` via `app.clock.now()`; never read the system clock. Tests move it with the `at` fixture.

## Architecture

Every call goes through `app/main.py:_run` in a fixed order: envelope → tool lookup → `policy.resolve_caller` → `policy.require_tool_role` → strict args model (`model_validate_json`) → handler. Key rules:

- **`app/policy.py` is the only place access is decided.** Handlers call `resolve_student` / `require_student` / `require_session` before touching data. A parent or coach link counts only if both sides of the data agree. New access rules go here, not in tools.
- **`app/views.py` holds field allowlists.** Never return a raw record. Contact data (phone, email) is dropped in `app/data.py` at load time and must stay out of memory.
- **`app/data.py` cleans the data once:** id case, UTC vs IST times, the duplicate S057, null notes, DD/MM log dates, superseded FAQs. Tools assume clean data.
- **`app/rules.py`** holds the reschedule rules, each citing its source (FAQ F017/F016 or a stated assumption). The monthly limit is counted from `store.actions` by IST month.
- **`app/sanitize.py`** cuts sentences addressed to an AI from returned free text (S010 holds a real injection). Coaches alone get `internal_note`.
- **`app/faq_search.py`** is deterministic word matching with a threshold. If the best match is an FAQ the caller can't see, it returns nothing rather than the next-best entry.
- **Errors:** raise `ToolError(code, message, suggested_tool=...)`. Messages must not echo input values or name another family's student.
- **`app/tools/registry.py`:** each tool is an `Args` subclass (`extra="forbid"`, `strict=True`, strips whitespace), a description and a handler. `is_action` tools log through `store.record_action`, and only on success. **Log first, then mutate:** use `store.peek_id` before the log write and `next_id` after it, and change state only after `record_action` returns.
- `reschedule_session` parses `new_datetime` in the handler, after `require_session`. That way an outsider gets `forbidden` before any datetime feedback. A date-only or time-only value → `needs_clarification`.

## Tests

`tests/conftest.py`'s `call` fixture leak-scans every response (contact data, internal notes for non-coaches, internal FAQs, injection text). Add new cases through it. When adding a rule, add a matching entry to `scripts/mutation_check.py`. If the real data never triggers the rule, test it with a synthetic change to `app.state.store.data` (see `tests/test_sequences.py`). When changing FAQ matching, run `uv run pytest tests/test_evals.py -s`. It reports false accepts and false rejects separately, and a false accept (a wrong answer presented as right) must stay at 0. `faq_heldout.json` and `faq_external.json` were meant as held-out sets; keep tuning changes general rather than fitting individual cases.
