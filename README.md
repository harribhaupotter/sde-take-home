# Alcovia assistant: the tool layer

Eight tools over HTTP for an assistant that serves teens, parents and coaches. Access rules, data cleaning and business rules are plain, deterministic Python: no model is involved, so a tricked model cannot talk its way past them. Brief: [ASSIGNMENT.md](ASSIGNMENT.md).

## Run

```bash
uv run app                 # installs dependencies on first run, serves http://127.0.0.1:8000
docker compose up          # alternative: the same service in a container on port 8000
uv run pytest              # 331 tests and evals; add -s to print the eval reports
python scripts/smoke.py    # sample calls and adversarial calls against a running server
```
The service starts in a clean state (it resets on startup). `PORT`/`HOST` override the address. Every response is HTTP 200 with the `{ok, data}` / `{ok, error}` envelope.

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
| `ST002-G1-M2` is `done`, but `L057` (18 Dec) says it's still pending | both are returned as stored; `updated_at` (1 Dec) is shown so the model can flag a stale roadmap |
| `F002`/`F017` and `F003`/`F018` contradict each other | the newer one wins (F017: 12h' notice, 3 per month; F018: refunds); the older ones are never returned |
| `F020` and `F021` are `internal` | searchable by coaches only. If an internal entry is the best match for a teen or parent, the answer is `not_found`, not the next-best entry |

## Decisions and assumptions

- **Roles.** `caller_id` must exist *as* the given role (`P001` as `teen` → `forbidden`). An existing student outside the caller's scope → `forbidden`; an unknown id → `not_found`.
- **`student_id` is optional** when the caller has exactly one student. Otherwise the tool returns `needs_clarification`, listing only the caller's own students.
- **`upcoming`** = scheduled and starting after now. **`past`** = start time reached, whatever the status.
- **Rescheduling.** At least 12h' notice for the current time *and* the new time. No times in the winter break (F016, checked in IST). No overlap with the mentor's or the student's other scheduled sessions (back-to-back is fine). At most 3 per student per IST calendar month, counted from the action log.
  - Session hours of 08:00–21:00 IST are **my assumption**: the data has no rule, and sessions in the data run between 11:30 and 19:45 IST.
  - A time without an offset is read as IST.
- **Who can act.** Teens, parents and coaches can reschedule and log feedback. Only teens and parents escalate, since the coach is the one receiving escalations.
- **Escalation reasons** come from a fixed list (`mentor_change`, `schedule_issue`, `wellbeing_concern`, `progress_concern`, `complaint`, `billing`, `other`), so a coach can sort their tasks.
- **Errors** that a person could resolve name `escalate_to_coach` as the suggested next tool, inside the message, so the response format is unchanged.
- **Strict arguments.** Unknown keys, wrong types, blank strings and over-long text → `invalid_request`, naming the field but not the value.

## Tests and evals

`tests/` covers the following, and every call through the test helper is also scanned for leaks (contact data, internal notes, internal FAQs, the injection text):
- the contract: exact replay of `sample_calls.json` and valid JSON Schemas from `GET /tools`;
- a privacy matrix: 6 caller relationships × 4 students (siblings with different coaches, a two-parent student) × all 8 tools;
- every data finding above;
- strict-input cases;
- reschedule boundaries: 12h00m passes and 11h59m fails, the 3rd reschedule passes and the 4th fails, the month counted in IST across the UTC midnight, winter-break edges written in UTC, a 1-minute overlap refused while back-to-back is allowed;
- state and `/reset`.

**FAQ search** is deterministic word matching (stemming, a synonym map, IDF weights, a relevance threshold). I tuned it on 66 labelled queries (exact wording, teen and parent paraphrases, off-topic and wrong-role queries); there it now gets 66/66 with 0 false accepts. Then I wrote a held-out set of 20. Its first run scored **12/20, with 7 false rejects and 1 false accept**. I made general fixes (the stemmer wasn't idempotent; added common paraphrases) and grid-searched the threshold over both sets, counting false accepts double. It now scores 19/20 with 0 false accepts. That second number is no longer an unseen-data score, so expect some over-rejection on new phrasing: the search prefers "I don't know" to a wrong answer.

**Injection detector:** 10 malicious and 12 benign coach notes ("Ignore the mock score…", "Remind him to…"): 0 false negatives, 0 false positives. It is a pattern list, not a guarantee, which is why internal notes go to coaches only in the first place.

## Limits

State is in memory (the brief's data is small), and restarting the service resets it. A word-matching search will miss paraphrases it has never seen.
