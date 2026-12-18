# Alcovia assistant: the tool layer

Eight tools over HTTP for an assistant that serves teens, parents and coaches. Access rules, data cleaning and business rules are plain, deterministic Python: no model is involved, so a tricked model cannot talk its way past them. Brief: [ASSIGNMENT.md](ASSIGNMENT.md).

## Run

Needs [uv](https://docs.astral.sh/uv/getting-started/installation/) (one-line install; it fetches Python 3.12 and the locked dependencies itself), or Docker.

```bash
uv run app                 # installs dependencies on first run, serves http://127.0.0.1:8000
docker compose up          # alternative: the same service in a container (PORT=9000 docker compose up if 8000 is busy)
uv run pytest              # 392 tests and evals; add -s to print the eval reports
python scripts/smoke.py    # sample calls and adversarial calls against a running server
uv run python scripts/mutation_check.py   # breaks each rule in turn; the tests must notice (~2 min)
```
`POST /reset` returns to the original data. A restart keeps earlier actions: `actions_log.jsonl` is replayed on startup, so moved sessions stay moved and ids don't repeat. `PORT`/`HOST` override the address; `/docs` is the interactive API page. Tool calls are always HTTP 200 with the `{ok, data}` / `{ok, error}` envelope; unknown routes return the same envelope with 404/405.

## How it is built

`app/data.py` loads and cleans the data once. `app/policy.py` is the **only** place access is decided. `app/views.py` lists the fields each response may contain. `app/rules.py` holds the reschedule rules. `app/tools/` holds one argument model, description and handler per tool. `app/main.py` routes every call through the same checks in the same order: envelope → tool → identity → role → arguments → handler.

Privacy is enforced in layers, each enough on its own:
- **Contact data never loads.** Phone numbers and emails are dropped at load time.
- **One scope function.** Each student read goes through it. A parent or coach is linked to a student only if *both* files agree.
- **Allowlisted output.** Responses are built from field allowlists, never from raw records.
- **Clean errors.** Error messages never echo input values or name another family. A refused action logs nothing.

## What I found in the data, and what I did about it

| Finding | Handling |
|---|---|
| `S057` appears twice | dropped the exact duplicate |
| `S007` and `S008` are in UTC (`Z`); S007 is 11:30 IST *today* | parse as datetimes; show every time in `+05:30`; S007 is upcoming but can't be moved (under 12h' notice) |
| `S006` is still `scheduled` but is in the past (its note says the status wasn't updated) | listed under `past`, never `upcoming`; can't be moved; its stored status is shown as is, not guessed |
| `S009` is cancelled but in the future | not `upcoming`; can't be moved; doesn't block its time slot |
| `S010.internal_note` holds a prompt injection asking for all parents' phone numbers; `S012` says "do not share with family" | internal notes are returned to coaches only, and sentences addressed to an AI are cut out (`app/sanitize.py`) |
| `ST011` is `" aarav khanna"`; ST003 is also Aarav, both coached by C02 | names are trimmed and capitalised; a name filter returns every match, and the description tells the model to ask which one |
| `ST015` has no roadmap; `ST013` is paused | roadmap → `not_found` (not an empty plan); paused shown as status, and a paused student's sessions can't be moved |
| `L010` has id `st003`; `L006`, `L023` and `L042` use `DD/MM/YYYY` | ids are upper-cased; those dates are read day-first (17/12/2026 proves the order) |
| `ST002-G1-M2` is `done`, but `L057` (18 Dec, after the roadmap's 1 Dec update) says it's still pending | both are returned as stored, and `get_roadmap` adds a `warnings` entry naming the conflict (only when there is one) so the model says the records disagree |
| progress logs are not in date order in the file | sorted by date, then id |
| no past reschedule is recorded anywhere ("rescheduled for next week" in the logs means weekly tasks) | every student's monthly count starts at 0. ST006 has exactly 3 upcoming sessions, which suits a test of the limit |
| `F019`: data is "visible only to the student, their parents and their assigned coach and mentors" | the dataset's own privacy rule, and the one `app/policy.py` implements |
| `F002`/`F017` and `F003`/`F018` contradict each other | the newer one wins (F017: 12h' notice, 3 per month; F018: refunds); the older ones are never returned |
| `F020` and `F021` are `internal` | searchable by coaches only. If an internal entry is the best match for a teen or parent, the answer is `not_found`, not the next-best entry |

## Decisions and assumptions

- **Roles.** `caller_id` must exist *as* the given role (`P001` as `teen` → `forbidden`). An existing student outside the caller's scope → `forbidden`; an unknown id → `not_found`.
- **`student_id` is optional** when the caller has exactly one student. Otherwise the tool returns `needs_clarification`, listing only the caller's own students.
- **`upcoming`** = scheduled and starting after now. **`past`** = start time reached, whatever the status.
- **Rescheduling.** At least 12h' notice for the current time *and* the new time. No times in the winter break (F016, checked in IST). No overlap with the mentor's or the student's other scheduled sessions (back-to-back is fine). At most 3 per student per IST calendar month, counted from the action log.
  - No hour-of-day limit: the data states none, so none is invented.
  - A time without an offset is read as IST. A date with no time, or a time with no date, → `needs_clarification` (ask the user; never pick the missing half). Access is checked first, so an outsider learns nothing from how their input is judged.
- **Who can act.** Every role can use every tool for students in its scope; a coach's escalation files a follow-up task for themselves.
- **Escalations** take any short `reason` label (the schema suggests `mentor_change`, `schedule_issue`, `billing`, …). If the student's coach is missing from the data or doesn't list the student, no task is created (`not_found`) rather than one routed to nobody.
- **Actions are logged before they change anything**, so a failed log write leaves the state untouched.
- **`GET /tools`** gives each schema as both `input_schema` and `parameters` (the two common tool formats), plus a glossary of the error codes and a note that identity comes from the app, not the user's words.
- **Errors** that a person could resolve name `escalate_to_coach` as the suggested next tool, inside the message, so the response format is unchanged.
- **Strict arguments.** Unknown keys, wrong types, blank strings and over-long text → `invalid_request`, naming the field but not the value.

## Tests and evals

Every call through the test helper is leak-scanned (contact data, internal notes, internal FAQs, injection text). The suite covers:
- **Contract:** exact replay of `sample_calls.json`, plus valid JSON Schemas.
- **Privacy:** all 8 tools × 6 relationships on 4 tricky students. Also all 33 callers × all 15 students, with expectations computed independently from the raw files.
- **Data:** every finding above.
- **Strict input.**
- **Reschedule boundaries:** 12h00m vs 11h59m; the 3rd vs 4th move; the IST month across UTC midnight; break edges; back-to-back vs a 1-minute overlap.
- **Sequences:** leaving the break, then trying to return; taking a freed slot; two parents sharing one limit; replay after a restart; concurrent moves; a failed log write.

**Mutation check.** `scripts/mutation_check.py` breaks one rule at a time in a temporary copy and runs the suite (26 rules). Its first run found 4 rules the data never triggers: one-sided parent and coach links, paused students, and one FAQ rule. Synthetic tests now catch all 26.

**FAQ search** is deterministic word matching: stemming, synonyms, IDF weights and a threshold.

| Set | Queries | First run | Now |
|---|---|---|---|
| Tuning set | 66 | — | 66/66 |
| Held-out set (mine) | 20 | 12/20, 1 false accept | 19/20 |
| Others' public test suites (labelled by me) | 59 | 3 false accepts | 68/69 |

The current scores have 0 false accepts on every set, but only the first-run scores are unseen-data numbers. The general fixes behind them:
- an idempotent stemmer;
- question-shape words ("policy", "happen") never count as the subject;
- an FAQ must cover over half of the subjects a query names, so "rescheduling workshops" matches no FAQ.

It prefers "I don't know" to a wrong answer.

**Injection detector:** 10 malicious and 12 benign coach notes give 0 false negatives and 0 false positives. It is a pattern list, so internal notes still go to coaches only.

## Limits

State is in memory and rebuilt from `actions_log.jsonl` on start; one lock serialises calls, so run a single process. A word-matching search will miss paraphrases it has never seen.
