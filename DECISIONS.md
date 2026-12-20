# Decisions

Each entry: what was decided, and why. Add new ones at the bottom.

## D1: Layout: one `app/` package

`app/bank`, `app/review`, `app/agent`, `app/db.py`, plus `bot/` (renamed from `robot/` when the bot was built), `data/`, `tests/`.
**Why:** one place for all Python code, a clear separation between the bank, the review screen,
and the agent, and few enough files to walk through in an interview.

## D2: Web framework: Flask + Jinja

Used for both the mock bank website and the human review screen.
**Why:** server-rendered HTML with no JavaScript build step. Stable element ids make the
pages easy for the Robot Framework bot to drive, and Flask is small enough to explain line by line.

## D3: Data storage: SQLite via stdlib `sqlite3`

**Why:** a single file, no server, and plain SQL with no ORM to explain. It keeps an audit trail
of bot result -> agent suggestion -> human decision.

## D4: Agent framework: LangGraph (SUPERSEDED by D11 and D12)

> Superseded 2026-12-19: the agent calls the OpenAI Responses API directly through a small provider
> interface (D11), and the loop is plain Python (D12). LangGraph/LangChain were removed from requirements.


**Why:** the investigation is an explicit state graph (load item -> gather evidence -> suggest -> stop),
so each step is visible and testable. Model providers plug in through LangChain integrations
(`langchain-anthropic`, `langchain-openai`).

## D5: Local open-source model: OPEN (SUPERSEDED by D11)

> Superseded 2026-12-19: OpenAI API only. No local model.


Not decided yet. We will choose it when it's needed, after discussing which model fits the task
and why (tool calling, structured output, size vs. 16 GB RAM on this Mac). Ollama is not installed yet.

---

## D6: Verdicts: MATCH or EXCEPTION only, no ESCALATE

The agent answers `MATCH` or `EXCEPTION`. When it is unsure, it answers `EXCEPTION` with
`resolution = "escalate"` and a low confidence, so the item goes to human review.
**Why:** the recon-eval dataset (`caiotheodoro/recon-eval`, v0.1.0) has zero ESCALATE rows in
`eval`, `train`, or `golden`, so an ESCALATE verdict can't be tested. `escalate` already exists as a
`resolution` value (73 eval rows). Defaulting to EXCEPTION when unsure is also the safe side:
a missed exception costs more than an extra human look.

### Escalation threshold: PENDING (needs the agent; D5 model still open) (SUPERSEDED by D17)

> Superseded 2026-12-19: calibration now reports both a 95% and a 90% target with coverage (D17).
> The `verdict` rule above (MATCH or EXCEPTION, `escalate` is a resolution) still stands.


The threshold is measured, not guessed. The dataset has no confidence labels, so the
confidences come from the agent's own predictions. Method:

1. Run the agent on a stratified sample of the **train** split (~300 rows across MATCH and all
   9 exception types). Eval stays untouched for the final score.
2. Score in Python: correct = verdict matches, and for EXCEPTION, `exception_type` also matches.
3. Bucket confidence: [0, 0.5), [0.5, 0.6), [0.6, 0.7), [0.7, 0.8), [0.8, 0.9), [0.9, 1.0].
   For each bucket report n, bucket accuracy, and cumulative accuracy (all predictions >= bucket's lower edge).
4. Threshold = lowest edge `t` whose cumulative accuracy is >= 95%. Confidence below `t`
   -> `EXCEPTION` + `resolution = "escalate"`. The comparison runs in Python, not the LLM.
5. If no edge reaches 95%, everything escalates. The bar is not lowered.

The threshold depends on the model. Rerun this if the model or prompt changes.

| Bucket | n | Bucket accuracy | Cumulative accuracy (>= edge) |
|---|---|---|---|
| [0.9, 1.0] | - | - | - |
| [0.8, 0.9) | - | - | - |
| [0.7, 0.8) | - | - | - |
| [0.6, 0.7) | - | - | - |
| [0.5, 0.6) | - | - | - |
| [0, 0.5) | - | - | - |

Chosen threshold: **TBD**. Model: TBD. Sample size: TBD. Date: TBD. *(Answered later: D28 found the confidence threshold unusable (1.0); D29 set 0.8438 on the Python routing score, `gpt-6.2-sol`, 100 TRAIN cases, 2026-12-20.)*

## D7: Mock bank accounts: 5 accounts by bank code

ReconEval pairs map to our rows like this (`data/adapter.py`):

- ledger `counterparty` = beneficiary name (who we paid); `account` = the ledger's bank code
  (BANK-ACCT-1234, DEUTDEFFXXX, BKTRIBSPXXX, HLBKRSEOSEX, CHASUS33XXX).
- The bank row goes in the **same account** as its ledger row, like a statement line on the account
  it was received on. Its description is `<statement ref> / <beneficiary> / <statement bank code>`,
  so beneficiary, counterparty, and duplicate-reference differences stay visible.
- Values are copied raw (no cleaning), so FIELD_CORRUPTION stays visible.

**Why:** keeps the original bot's flow (open the account, search the amount) and narrows each search.
The account itself is not a reconciliation signal. A single account would also have worked.

**Known limitation:** 65 of 193 train VALUE_DATE_MISMATCH rows are "late-booked" (the only signal
is `booked_at` vs `value_date`). Our ledger has no `booked_at`, so those rows can't be detected. The
demo only picks date-mismatch rows where the two dates actually differ.

## D8: The old bot's amount-only rule is confidently wrong; the agent reviews ALL items

> Still in force. Query budgets for the two kinds of review are set in D12.


The rule-based bot checks only "same account + exactly one bank row with the same amount". In ReconEval
this marks as **Verified** every exception whose amounts agree: BENEFICIARY_MISMATCH, COUNTERPARTY_MISMATCH,
VALUE_DATE_MISMATCH, PARTIAL_MATCH, DUPLICATE, and most FIELD_CORRUPTION. In the eval split that is
~230 of 381 exceptions. It also marks within-tolerance MATCH pairs (41 in eval) as Unverified.
`data/check_rule.py` shows this on the demo data (L-004 DUPLICATE and L-006 VALUE_DATE_MISMATCH).

**Decision:** the agent reviews every item, not only Unverified ones:
- **Unverified** -> full investigation (find candidate bank rows, explain, suggest a fix).
- **Verified** -> quick second check: name, bank code, date, duplicate reference.

**Why:** if the agent only saw Unverified items, most real exceptions would never reach a human.

## D9: Hand-made cases use extra types, scored separately

The demo adds 4 cases ReconEval doesn't cover:

| Case | Ledger | Bank | Answer |
|---|---|---|---|
| FEE | +5,000.00 Client X Invoice 2041 | +4,985.00 WIRE IN CLIENT X | EXCEPTION, FEE_DEDUCTION, LOW, auto-adjust |
| SPLIT | +10,000.00 Beta Corp Invoice 2042 | +6,000.00 and +4,000.00 BETA CORP PMT 1/2, 2/2 | EXCEPTION, SPLIT_PAYMENT, LOW, flag-review |
| COMBINED | +300.00 and +700.00 Gamma LLC Inv 101/102 | +1,000.00 GAMMA LLC | EXCEPTION, COMBINED_PAYMENT, LOW, flag-review |
| FX+FEE | -2,184.60 Mueller GmbH EUR 2,000 @1.0923 | -2,191.35 MUELLER GMBH FX | EXCEPTION, FX_FEE, MEDIUM, flag-review |

**Why:** ReconEval's R_w has no weights for these types, and mapping them to the nearest ReconEval
type would hide the distinction the cases exist to show. Report ReconEval items with R_w, precision
and F1. Report hand-made items in their own pass/fail table.

## Demo dataset (`data/demo/`, built by `data/build_demo.py`)

- Built from the **train** split only; eval stays untouched for final scoring.
- 8 ReconEval items picked with seed 42 (2+ MATCH, FX, DUPLICATE, AMOUNT, DATE, MISSING, +1 random),
  4 hand-made cases (5 ledger rows), and 10 decoy bank rows from other train items.
- Bank ids are random and bank rows are shuffled, so neither ids nor order reveal the pairing.
- `answer_key.csv` is for evaluation only. **The bot and agent read only `ledger.csv` and `bank.csv`.**
- ReconEval data: Caio Theodoro, *ReconEval* v0.1.0, CC-BY-4.0, huggingface.co/datasets/caiotheodoro/recon-eval.

## D10: Mock bank search is a substring filter, like the real datatable

The bank search box shows a row if **any cell contains** the typed text (case-insensitive), and the
count line reads `Showing 1 to N of N entries` / `Showing 0 to 0 of 0 entries`. Amounts are shown as raw
plain decimals on both pages, so a typed amount matches.
**Why:** this copies the real challenge's datatable, so the bot hits the same edge cases. For example,
searching `100.00` also matches `1100.00` (2 entries), so the bot says Unverified.
`data/check_rule.py` uses an exact amount match instead, so the two can disagree on such rows.
Neither happens in the current demo data.

<!-- D11 and later go below -->

## D11: Model provider and roles: OpenAI only, behind a provider interface

Supersedes D4 (LangGraph) and D5 (local model). Model ids and settings live in `app/agent/config.py`.
`app/agent/provider.py` defines the interface (`Provider.respond(...)`) and the only real
implementation, `OpenAIProvider`, which uses the **Responses API**. `OPENAI_API_KEY` is read from `.env`
by the OpenAI client and is never put in prompts, logs, or output files.

| Role | Model | Settings (fixed, recorded in every log line) | Used from |
|---|---|---|---|
| Investigator | `gpt-6.2-sol` | `reasoning.effort="medium"`, no `temperature`, `store=false` | Stage A |
| Skill writer | `gpt-6.3-astra` | `reasoning.effort="medium"`, no `temperature` | Stage C |
| Explanation judge | `gpt-5.6-terra` | `reasoning.effort="low"`, no `temperature` | Stage D |
| Cheaper investigator candidate | `gpt-6.1-terra` | same as investigator | Stage D pilot |

Prices, Standard tier, USD per 1M tokens, short context (<=272K input), checked on 2026-12-19 against
developers.openai.com/api/docs/pricing and each model page:

| Model | Input | Cached input | Output |
|---|---|---|---|
| gpt-6.2-sol | 2.00 | 0.10 | 10.00 |
| gpt-6.3-astra | 8.00 | 0.40 | 40.00 |
| gpt-6.1-terra | 1.00 | 0.05 | 5.00 |
| gpt-5.6-terra | 2.00 | 0.20 | 12.00 |

Discrepancies found: (1) the `gpt-6.2-sol` model page does not list allowed `reasoning.effort` values
(it only says `none` is rejected); `medium` is used as asked, to be confirmed by the first live call.
(2) No model page documents `temperature`, so it is omitted everywhere. (3) Third-party copies of the
pricing page mix the Fast tier (2x) into "standard" tables; the official model pages agree with the
Standard table above. Cost estimates in logs use the Standard rates and ignore cache-write charges.

**Why:** one provider keeps the code small; the interface lets tests use a scripted fake provider, and
lets Stage D swap the investigator model without touching the loop.

## D12: Agent workflow: RPA first, then every item gets investigated

The Robot Framework bot is unchanged: exact amount search in the account, exactly one hit = `Verified`,
anything else = `Unverified`. Its status is passed to the investigator (D8: Verified is not trusted).

- **Verified** -> short check, at most **2** queries: beneficiary name (= ledger `counterparty`, D7),
  value date, duplicate reference.
- **Unverified** -> full investigation, at most **8** queries.

Loop (`app/agent/investigate.py`, plain Python): the model gets the target ledger row, the RPA status,
the snapshot schema and its query budget, and one tool, `query_case`. It forms a hypothesis, queries,
inspects, and confirms or revises until it answers or the budget is used up; then tools are switched
off (`tool_choice="none"`) and it must answer. Rejected and timed-out queries count against the budget.
An invalid final answer gets **one** retry with tools off. If that fails too, Python returns
`EXCEPTION` + `resolution="escalate"` listing what is missing. In Stage A confidence is only logged.

The tool takes a third argument, `hypothesis` (one sentence), in addition to `sql` and `params`.
**Why:** the scratchpad must record a hypothesis per step, and the only reliable way to get one per
query is to make it a required, strict tool argument.

## D13: Case snapshot and SQL sandbox

Each item gets its own read-only SQLite file (`output/snapshots/<ledger id>.sqlite`) built by
`app/agent/snapshot.py` from an explicit column allowlist (the raw CSV columns, values kept as text):

- `ledger`: the target row + all ledger rows in the same account (bank code) whose date is within
  **±30 calendar days, inclusive** of the target's value date. Rows whose date cannot be parsed are
  included, so corrupted fields stay visible.
- `bank`: all bank rows in the same account in the same window (same date rule). All amounts.
- `ledger_history`: `id, date, reference` of every same-account ledger row dated before the target,
  for duplicate-reference checks.

Row ids are kept as-is so evidence can be cited. Nothing else is copied: no task ids, labels,
answer keys, or `expected` fields; a test seeds such fields with marker values and fails if they reach
the snapshot, the prompts, or any tool result.

`query_case` (`app/agent/sandbox.py`) opens the file with `mode=ro`, sets `PRAGMA query_only=ON`, and
installs an authorizer that allows only `SELECT`, reads of the three snapshot tables, (recursive) CTEs,
and an allowlist of functions (`abs, round, sum, count, min, max, avg, total, ...`). Everything else
(writes, `PRAGMA`, `ATTACH`, `sqlite_master`, `load_extension`, ...) is denied. One statement only,
bound parameters, at most **200** rows returned with a `truncated` flag, and a **2-second** deadline
through the progress handler. If a case needs evidence outside the snapshot, the agent lists it in
`missing_evidence` and escalates.

## D14: Answer schema and evidence validation

Public fields: `verdict` (MATCH|EXCEPTION, D6), `exception_type` (the 9 ReconEval types + the 4 D9
types, or null), `resolution` (auto-adjust|flag-review|reject|rebook|escalate), `matched_bank_ids`,
`confidence` (0-1), `reason`, `evidence_row_ids`, `missing_evidence`. Internal field: `amount_checks`,
each a claimed calculation (`signed_sum`, `multiply`, or `divide`) over `(row_id, field)` operands
with a currency and a claimed result. The model answers through Structured Outputs (strict JSON schema
generated from the Pydantic model) and calls the tool with strict function arguments.

Python (`app/agent/validate.py`) rejects the answer unless:
- every evidence/operand id exists in the snapshot **and** appeared in a tool result (the target ledger
  id counts as seen, since it is in the input);
- every `matched_bank_ids` entry is a bank row;
- every amount check recomputes exactly with `Decimal` from the raw CSV values (sums must use one
  currency and match exactly; products/quotients are compared at the claimed number of decimals);
- if there are matched bank rows, one amount check links the target row to all of them;
- MATCH has no exception type; EXCEPTION has one unless it escalates (the old rule
  "`missing_evidence` implies escalate" was removed by D20);
- `reason` has no hand-written money figures: it uses `{check_N}` placeholders, which Python fills
  from the validated values.

**Why:** the model may propose numbers but never asserts them; every figure a reviewer sees was
recomputed by Python from cited rows.

## D15: Scratchpad and logs

`python -m app.agent.run` writes, without ever opening the answer key:
- `output/agent_results.json`: per item the public answer, validated amount checks, validation notes,
  and the **scratchpad** (per step: hypothesis, SQL, params, returned row ids, outcome). Stage B's
  review screen and audit log read this file.
- `output/agent_trace.jsonl`: per item the full model input/output items, and per model call the
  model, settings, tokens, estimated cost, and latency.

Scoring is a separate step (`python -m app.agent.report`), the only agent module that reads
`answer_key.csv`.

## D16: Learning loop (Stage C, skills)  PLANNED (built in D24-D26; v3 active since D30)

Corrections come from a **simulated reviewer whose answers come from the TRAIN answer key**; the
README must say so. From a correction, the skill writer (`gpt-6.3-astra`) drafts a skill: an
applicability condition, parameterized SQL, and evidence requirements. A skill version becomes active
only after it passes one positive and one counterexample TRAIN case **and** the user approves it.
Active skills are given to the investigator as extra hints; it can still write its own queries.
Skills are frozen (versioned) before any evaluation run.

**First target (from the Stage A review, 2026-12-19): the reference convention.** In Stage A the
investigator did not know how statement references relate to ledger references:
- L-002 and L-008 (true MATCH) were escalated because `OUR-PAY-000564` vs `CP-INS-000564` and
  `OUR-PAY-000721` vs `CP-PAY-000721` "differ".
- L-004 (true DUPLICATE) was called MATCH at 0.999 because the statement carries our own `OUR-PAY-003758`.

TRAIN shows the pattern (counted by us, not given to the agent): every non-duplicate pair has
`OUR-<type>-<n>` in the ledger and `CP-<type>-<n>` on the statement with the same `<n>`
(2,920 of 2,920 pairs with a statement), and all 98 DUPLICATE pairs have identical references.
**This must not be hard-coded** in the prompt or code. It has to be learned the Stage C way: simulated
TRAIN corrections -> skill writer drafts the skill -> positive + counterexample TRAIN tests -> user
approval. Demo items are never used as the skill's test cases.

## D17: Pilot, calibration, and evaluation (Stage D)  PLANNED (run as scoped down in D28)

- **Pilot:** `gpt-6.2-sol` vs `gpt-6.1-terra` on the same 50 stratified TRAIN cases, same snapshots,
  budgets, and skills setting. Record results and the model chosen.
- **Splits:** TRAIN for model choice, tuning, calibration, and skills. EVAL only for final scoring.
- **Calibration** (replaces the D6 threshold method): on TRAIN, find the lowest confidence threshold
  where >= 95% of non-escalated answers are correct; report the same at 90%, with coverage for both,
  and say so if a target can't be reached. Answers below the threshold -> `resolution="escalate"`.
- **Code scoring:** verdict, exception type, resolution, matched rows, arithmetic.
- **Explanation judge** (`gpt-5.6-terra`): answers only "do the cited rows support the explanation?",
  blind to investigator model and skills setting; validated against 20 explanations hand-graded by the
  user, agreement reported.
- **Runs:** chosen investigator on all 800 eval cases; both investigators on the same stratified
  200-case subset; with and without skills, settings frozen.
- **Report:** verdict accuracy, exception-type accuracy + confusion matrix, R_w vs the 0.667
  always-EXCEPTION baseline, flag precision/F1, dangerous-miss rate, escalation rate, calibration,
  cost per 1,000 cases, latency, results by difficulty, and the rules-only baseline. D9 cases scored
  separately.

## D18: Human review screen and audit log (Stage B)

The review screen (`app/review`, Flask, D2) reads `output/agent_results.json`: each suggestion with
its rendered reason, validated amount checks, and scratchpad. The reviewer approves or rejects; every
step (bot result -> agent suggestion -> human decision) is stored in SQLite (D3) as the audit log.

Built 2026-12-19:
- `app/db.py`: one table, `audit_log(id, ts, ledger_id, kind, actor, payload JSON)`. Triggers abort any
  UPDATE or DELETE, so the log is append-only. Current state = the newest event of each kind.
- `python -m app.review import` adds `output/bot_results.json` and `output/agent_results.json` as
  events; each record carries a content hash, so re-importing the same file adds nothing, and a
  changed suggestion is added as a new event.
- A decision is tied to the suggestion event it was made on. A newer suggestion reopens the item;
  the old suggestion and decision stay in the log.
- Approve = the suggestion becomes final. Reject = the reviewer must give the correct verdict, type,
  resolution, matched bank rows (only rows in that case's snapshot), and a note. These corrections
  are the input Stage C learns from (with the simulated TRAIN reviewer for training data, D16).
- The screen shows the rendered reason, the Python-validated amount checks, the cited rows read from
  the agent's own snapshot, missing evidence, validation notes, and the scratchpad. It never reads
  the answer key, so the reviewer is not biased by it.
- POST forms carry a session CSRF token.

**Known limitation:** the reviewer's name is typed into the form, not authenticated. Fine for a local
demo; a real deployment needs a login, and the `actor` column would come from it.

## D19: Stage A outcome (2026-12-19)

13 demo items, `gpt-6.2-sol`, budgets 2/8: verdict right 10/13, all fields right 1/13, 66 model calls,
est. $0.25. All 16 `{check_N}` placeholders were rendered from validated values; no validation retries.
Misses: L-002/L-008/L-004 (reference convention, D16 first target) and resolution mismatches, mostly
caused by escalation (7 of 13 items), see D20.

## D20: Escalation vs. confidence  APPROVED and implemented 2026-12-19

> Update (D29): the threshold no longer uses the model's confidence. Python routes on its own score
> (`app/agent/score.py`, threshold 0.8438). The split between proposal and routing described here still holds.

**Problem.** 7 of 13 Stage A answers are `resolution="escalate"` with confidence 0.83-0.98. That reads
as "very sure, but please ask a human", which is inconsistent. Three causes:
1. `escalate` does two jobs: a business resolution (ReconEval uses it, e.g. a large AMOUNT_MISMATCH)
   and the agent's "I'm not sure" signal.
2. D14's rule "missing_evidence -> resolution must be escalate". The model almost always lists documents
   that no snapshot can contain (remittance advice, FX confirmations), so its best resolution
   (rebook, flag-review, auto-adjust) gets replaced by escalate.
3. Confidence is "probability that verdict, type, and resolution are correct", and the model is
   rightly sure that escalating is a correct, safe answer.

**Proposed fix: separate the agent's proposal from the routing decision.**
- The model always gives its **best proposal**: `resolution` is the business resolution it would apply.
  It may still be `escalate` when the case itself calls for it (policy), never to express doubt.
- `confidence` = probability that this proposal is correct.
- `missing_evidence` becomes a list of `{item, blocking: bool}`. Non-blocking items are shown to the
  reviewer only. Blocking means the link itself cannot be proved from the snapshot.
- **Python** decides escalation and records why: `resolution="escalate"` with
  `escalation_reason` in {validation_failed, blocking_evidence, below_threshold (Stage D)}, while keeping
  `proposed_resolution` and `confidence` of the model's proposal. The Python fallback keeps
  confidence 0.0.
- D6 still holds (verdict MATCH|EXCEPTION, escalate is a resolution) and D17's "route below-threshold
  answers to resolution=escalate" still works. Scoring can then report both the proposal accuracy
  and the escalation rate, and calibration measures the proposal, not the routing.

Implementation: `route()` in `app/agent/validate.py` runs after validation and sets `proposed_resolution`
and `escalation_reason` (`blocking_evidence`, `below_threshold`, `proposed_by_agent`); the Python fallback
uses `validation_failed` with `proposed_resolution=null` and confidence 0.0. `missing_evidence` is
`[{item, blocking}]`. `config.ESCALATION_THRESHOLD` is `None` until Stage D. The v1 Stage A results are
kept in `output/agent_results.stageA-v1.json` for comparison.

## D21: SPLIT and COMBINED claims must add up (2026-12-19)

**Why:** in the D20 rerun, L-007 was labelled COMBINED_PAYMENT with no matched rows. Its only bank row
(B-716, 752,731.72) is 20 days later and names a different beneficiary, and no ledger rows sum to it.
The validator only checked a link when `matched_bank_ids` was non-empty, so a speculative type passed.

**Rule** (`combination_errors` in `app/agent/validate.py`), exact `Decimal`, one currency:
- `SPLIT_PAYMENT`: at least two matched bank rows, and their sum equals the target ledger amount.
- `COMBINED_PAYMENT`: exactly one matched bank row, at least one other ledger row cited in
  `evidence_row_ids`, and target + those ledger rows equals the bank amount.

Otherwise the answer is rejected: one retry, then the Python escalation (`validation_failed`).
Exact sums on purpose: a split with a fee deducted is not a pure split, and must be named as such.
Replayed on the v2 answers it rejects L-007 and accepts L-010, L-011, L-012.

**Stability check (3 runs, same settings, after D21).** 10 of 13 items gave the same answer all
3 times; matched bank rows were identical in every run. Changed: L-002 (MATCH vs FIELD_CORRUPTION:
the reference convention, D16), L-007 (MISSING_MESSAGE twice; once COMBINED_PAYMENT, rejected by D21
on both attempts -> `validation_failed`), L-009 (auto-adjust vs flag-review). Stable is not correct:
L-004 (MATCH) and L-008 (FIELD_CORRUPTION) were wrong 3/3 at confidence 0.91-1.00. Verdict right
11/10/11 of 13; all fields right 4/2/3. Est. cost $0.68 for the three runs. Files: `output/runs/d21-run*.json`.

## D22: Resolution policy table  APPROVED and implemented 2026-12-19

**Finding (TRAIN only, 3,198 rows).** `resolution` is a pure function of `exception_type`: every type
has exactly one resolution, 3,198/3,198 rows. `severity` is also fixed per type, so it adds nothing.
Amount difference, days difference, and currency describe what each type *looks like* (e.g.
AMOUNT_MISMATCH is always a 1-10% gap, FX_CONVERSION_ERROR always a different currency), but they
never change the resolution within a type.

| Type | n | Resolution |
|---|---|---|
| MATCH | 1744 | auto-adjust |
| AMOUNT_MISMATCH | 291 | escalate |
| VALUE_DATE_MISMATCH | 193 | auto-adjust |
| MISSING_MESSAGE | 180 | flag-review |
| COUNTERPARTY_MISMATCH | 154 | reject |
| BENEFICIARY_MISMATCH | 153 | reject |
| FX_CONVERSION_ERROR | 145 | rebook |
| PARTIAL_MATCH | 134 | flag-review |
| FIELD_CORRUPTION | 106 | flag-review |
| DUPLICATE | 98 | auto-adjust |

**Proposal.** Resolution is a lookup, so Python does it (same rule as arithmetic):
- `data/learn_policy.py` recounts TRAIN and writes a versioned `app/agent/resolution_policy.json`
  (type -> resolution, n, purity, date). A type enters the table only with n >= 30 and purity >= 99%;
  otherwise it is marked "judgment" and the agent's own resolution is kept and flagged for review.
- The 4 D9 hand-made types are added by hand from the D9 table (source "D9"), since TRAIN has none.
- The model stops choosing `resolution`. Python sets `proposed_resolution = policy[type]`
  (MATCH -> auto-adjust). Unknown type, or EXCEPTION without a type -> escalate. D20 routing is
  unchanged (blocking evidence, Stage D threshold). `confidence` becomes "verdict + type correct".
- Tests: the JSON matches a TRAIN recount; every schema type has an entry; unknown type escalates.
- Freeze the table before any eval run; eval never feeds it.

**Expected effect** (replayed on the 3 recorded runs, nothing applied): all fields right
4/2/3 -> 10/9/10 of 13. What remains are type errors (L-002, L-004, L-008: D16) and L-007's escalation.

**Caveat.** This is ReconEval's labelling convention, not a law of accounting. A real company would
add amount thresholds or approval limits; the table and its JSON are where that would go.

Implementation notes (D22): `data/learn_policy.py` -> `app/agent/resolution_policy.json` (v1);
`app/agent/policy.py` loads it; `route()` sets `proposed_resolution` from it. The model's schema no
longer has `resolution`. One change from the proposal: since the model no longer gives a resolution,
a "judgment" or unknown type escalates (`no_policy`) instead of keeping the agent's resolution.
No type is "judgment" today. Escalation reasons are now `validation_failed`, `no_policy`,
`blocking_evidence`, `below_threshold`, `policy` (the table itself says escalate, e.g. AMOUNT_MISMATCH).
Older runs in the audit log still show `proposed_by_agent`.

## D23: MISSING_MESSAGE is a finding, not missing evidence (2026-12-19)

In the D21 runs, L-007 was correctly called MISSING_MESSAGE but escalated because the agent marked
"the bank posting" as blocking evidence. For MISSING_MESSAGE the absent bank row *is* the finding, so
`route()` ignores blocking evidence for that type (it is still shown to the reviewer). To keep this
safe, validation rejects a MISSING_MESSAGE answer that also lists matched bank rows.

## D24: Stage C pipeline and the first skill draft (2026-12-19)  DRAFT, not active (v1 rejected in D25)

Implements D16 in `app/skills/` (`python -m app.skills draft|show|approve`). Per skill: TRAIN cases
(never demo items, never eval) -> investigator -> simulated reviewer (TRAIN answer key) ->
skill writer `gpt-6.3-astra` -> Python tests on held-out TRAIN cases: about 20 positives and 20
counterexamples (changed from 1+1 at the user's request). Skills live in `skills/<name>/v<N>.json`;
`approve` refuses any version that did not pass every test, and only the user runs it.

First draft, `reference-convention` v1: learned from 20 TRAIN cases (8 investigator mistakes:
6 DUPLICATE called MATCH, 1 FIELD_CORRUPTION and 1 COUNTERPARTY_MISMATCH called MATCH).
Held-out: positives 20/20 (DUPLICATE). Counterexamples 12/20 under the current rule ("the skill
must stay silent"); 7 of the 8 failures were correct non-duplicate classifications, 1 was wrong
(PARTIAL_MATCH called BENEFICIARY_MISMATCH). A tester bug (static check matching across literals)
was fixed and v1 re-scored without a model call. Cost: investigator $0.28, writer $0.13.

## D25: Skill v2 and how skills reach the investigator (2026-12-19)

> Update (D30): v3 replaced v2 as the active version. v2 stays in `skills/reference-convention/v2.json`.

**v1 rejected** (kept in `skills/reference-convention/v1.json` with the reason): out of scope (7 extra
field-integrity, beneficiary, and bank-code signals from 6 examples, dataset-specific literals like
'ZZZ'), and one real held-out error (PARTIAL_MATCH called BENEFICIARY_MISMATCH).

**v2** (user decision): reference signals only, strict "stay silent" rule for counterexamples, same
20 corrections reused (`--reuse-corrections`, writer call only, $0.10). Held-out: positives 20/20,
counterexamples 20/20, no hard-coded values. Status `tested`; it becomes `active` only when the
user runs `python -m app.skills approve reference-convention 2 --by <name>`.

**Integration** (`app/agent/skills.py`): `run.py` loads the newest *active* version of each skill;
Python runs its applicability SQL on the item's snapshot; an applicable skill is added to the case
message as a hint (purpose, SQL with parameters already bound, signal meanings, evidence
requirements). The investigator runs it through `query_case` (it counts against the budget) and can
still write its own queries. The result records which skills were given (`skills`). `--no-skills`
turns them off for the Stage D with/without comparison.

**v2 approved by Suren (2026-12-20) and active.** Demo rerun with the skill (`output/runs/d25-skill-run1.json`)
vs. without (`d22-run1.json`): all fields right 11/13 -> 13/13. L-004 MATCH -> DUPLICATE (correct),
L-008 FIELD_CORRUPTION -> MATCH (correct); the other 11 items unchanged; cost about the same ($0.23).
**How it was used:** the skill was given to the 8 items with OUR- references, but the investigator never
ran the skill SQL verbatim; it took the rule (statement reference = first description segment; exact
OUR echo = duplicate; CP + same number = normal) into its own queries and reasoning. So the gain came
from the skill as guidance, and the skill's tested SQL is not what Python checked for these answers.
One run, 13 items: not yet evidence of stability (Stage D measures it on TRAIN with and without skills).

## D26: Python runs approved skills; contradictions escalate (2026-12-20)

**Why:** in the D25 run the investigator never ran the skill SQL as written; it re-derived the rule
in its own queries, so the tested SQL was not what produced the answers.

**Now** (`app/agent/skills.py`): for each applicable active skill, Python runs the skill's SQL itself
on the item's snapshot and puts the result (bank row -> signal -> meaning -> suggested type) in the
case message as evidence. It does not use the query budget. Bank ids it returns count as seen, so the
agent may cite them. The result records `skill_evidence`.

**Contradiction rule:** if a skill signal on a bank row the answer matched or cited suggests type T and
the answer says something else, Python escalates with `skill_conflict` (keeping the agent's proposal
and confidence) and records the conflict. Not a rejection: the skill could be wrong, so a person
decides. One-directional on purpose: a silent skill proves nothing. The review screen shows the
evidence and any conflict.

Demo rerun (`output/runs/d26-run1.json`): all fields right 13/13, 0 conflicts, 1 escalation (L-005,
policy), $0.20.

## D27: Guided demo home page (2026-12-20)

> Update (D31): the replay was re-recorded with skill v3 and score routing. The d26-run1 (v2) recording
> described below is kept as `data/saved_run/agent_results.v2.json`.

`/` on the review app (:5002) is a 5-step flow for an interviewer: the problem (ledger vs bank), the
RPA bot (run, live log, action count, Verified/Unverified, Verified items that are actually wrong),
the AI agent (run, per-item progress, scratchpad links), human review (links to `/review` and
`/audit`), and learning and results (skill card, L-004/L-008 before and after, Stage D panel).
The review queue moved from `/` to `/review`. Code: `app/demo/` (blueprint + tiny job runner).

- **Replay saved run is the default:** `data/saved_run/` holds a real earlier run (bot console log
  and results, agent results from `output/runs/d26-run1.json`, and the no-skill L-004/L-008 answers
  from `d22-run1.json`). Replay streams it back, rebuilds the snapshots, and fills the review queue:
  no API key, no cost. **Run live** runs the real bot (headed, needs the bank site) or the real agent
  (enabled only when `OPENAI_API_KEY` is set).
- **Answer key on the presenter page only.** The home page reads `answer_key.csv` to show what each
  item *actually* is. The review queue and item pages still never read it (tested), so reviewers
  are not biased. The page says so.
- The bot prints one console line per transaction (`Log To Console`, not a counted action), so the
  live log has content; statuses and the 111 action count are unchanged.
- `make demo` is now guided (reset, start apps, open the home page; missing keys are named but do
  not stop it, since replay works without them). `make demo-auto` keeps the earlier end-to-end run.

## D28: Stage D results (2026-12-20)

**Scope (user decision, replaces the D17 run plan):** no pilot (`gpt-6.2-sol`, as in Stages A-C); hard
spend cap $6 on estimated cost; calibration on 100 TRAIN cases; agent with and without the skill on
150 EVAL cases stratified 15 per type (MATCH + 9 exception types); rules-only bot on all 800 EVAL cases;
blinded judge on 20 explanations. Code: `app/stage_d/` (`python -m app.stage_d calibrate|eval|bot|judge|report`).
Results: `data/stage_d/` (summary, per-case EVAL predictions, calibration, judge grades).

**Nothing was tuned on EVAL.** Policy table (D22), skill v2 (D25/D26), prompts, budgets and the threshold
were frozen before the EVAL run; the threshold was read from the TRAIN calibration file. Calibration
TRAIN cases exclude the 8 demo items and all 60 cases skill v1/v2 learned from or were tested on.

**Method.**
- Cases are the Stage C kind: one ledger row and its statement row (none for MISSING_MESSAGE); the
  bot status is the exact-amount rule. The investigator never sees labels.
- Agent numbers are weighted back to the EVAL type mix (weight = EVAL count / sample count per type),
  so they compare with the bot on all 800. 95% CIs: stratified bootstrap (2,000 resamples); with/without
  differences are paired on the same cases.
- R_w as ReconEval defines it (weight >= 0.9: any flag counts; otherwise the exact type). The
  always-EXCEPTION baseline recomputes to 0.667 on EVAL.
- "Escalated" in the accuracy-of-non-escalated metric means routed for doubt (`below_threshold`,
  `blocking_evidence`, `skill_conflict`, `validation_failed`, `no_policy`), not `policy` (AMOUNT_MISMATCH
  always escalates by the D22 table). "Correct" = verdict and type, which is what confidence claims (D22).
- Spend cap: a case starts only if spent + (running + 1) x 1.5 x the costliest case so far stays under
  $6 minus a $0.20 judge reserve. EVAL jobs were interleaved by type with both configs side by side, so
  a stop leaves a paired, stratified subset.

**Calibration (TRAIN, 100 cases, skills on).** Verdict+type right 69% (pool of 94 not escalated for
other reasons). Confidence does not separate right from wrong: 89/100 answers say 0.99 or 0.999, and
28 of those are wrong. Lowest threshold with >= 95% kept-correct: **1.0** (keeps 2 cases, coverage 2%);
the 90% target gives the same. So the calibrated rule sends everything to a person. Most wrong answers
were Verified cases (amount matched, 2-query short check) called MATCH: COUNTERPARTY_MISMATCH,
PARTIAL_MATCH, VALUE_DATE_MISMATCH, FIELD_CORRUPTION.
`config.ESCALATION_THRESHOLD` is **left at None** for the demo: 1.0 would escalate every item (superseded by D29). Deploying
it, or fixing confidence first (e.g. a Python-computed score), is the user's decision.

**EVAL (141 of 150 cases paired; the cap stopped the last 17 of 300 runs), weighted to the EVAL mix:**

| Metric | Agent + skill | Agent, no skill | Rules-only bot (800) |
|---|---|---|---|
| Verdict accuracy | 0.850 [0.771, 0.903] | 0.707 [0.570, 0.822] | 0.660 [0.644, 0.675] |
| Exception-type accuracy | 0.805 [0.726, 0.855] | 0.654 [0.514, 0.768] | 0.472 [0.456, 0.487] |
| Resolution accuracy, proposed | 0.851 [0.775, 0.895] | 0.718 [0.580, 0.834] | n/a |
| Resolution accuracy, after routing (threshold 1.0) | 0.091 | 0.091 | n/a |
| R_w (always-EXCEPTION = 0.667) | 0.740 [0.708, 0.769] | 0.779 [0.733, 0.822] | 0.398 |
| Flag precision / F1 | 0.912 / 0.829 | 0.672 / 0.709 | 0.785 / 0.524 |
| Escalation rate (threshold 1.0) | 1.000 | 1.000 | n/a |
| Accuracy of non-escalated (threshold 1.0) | n/a (none kept) | n/a | n/a |
| Threshold off (description only): escalated for doubt / accuracy of the rest | 2.1% / 0.822 | 1.8% / 0.651 | n/a |
| Cost per case | $0.0122 | $0.0153 | $0 |
| Latency per case (6 parallel workers) | 9.5 s [8.6, 10.7] | 10.9 s [10.1, 12.1] | n/a |

Paired, skill minus no skill: verdict +0.144 [+0.035, +0.279], type +0.151 [+0.044, +0.284],
R_w -0.038 [-0.069, -0.007]. The bot's R_w interval has zero width because it scores all 800 and gives
the same answer for every case of a type (it flags AMOUNT, FX, MISSING; passes the rest).

**What the skill does.** DUPLICATE 0/14 -> 10/14 and MATCH 10/15 -> 14/15 (fewer false flags, so
precision 0.67 -> 0.91). But it also costs: COUNTERPARTY_MISMATCH caught 5/14 -> 0/14 (without the skill
5 were flagged as FIELD_CORRUPTION, which still counts for a 0.9-weight type) and FIELD_CORRUPTION 7/14
-> 2/14. The skill's "CP + same number = normal settlement" signal is silent in Python terms (no
suggested type, so the D24 counterexample tests passed), but the agent reads "normal" as "MATCH".
Held-out tests checked what the skill *says*, not how it moves the agent. Both configs miss all 14
PARTIAL_MATCH and all 14 COUNTERPARTY_MISMATCH with the skill (the ReconEval card notes PARTIAL_MATCH is
an unstated abbreviation rule).

**Judge** (`gpt-5.6-terra`, blinded: no config, model, or labels; 10 per config, shuffled, ids J-01..J-20):
skill 5 supported / 4 partly / 1 not supported; no skill 5 / 5 / 0. Most "partly" grades are
absence claims ("no duplicate found in history") that cited rows cannot show, and claims resting on
the skill's convention, which the judge does not see. Human agreement: measured in D32; the blind sheet is
`output/stage_d/judge_handgrade.csv` (fill the grade column, rerun `report`).

**Cost.** $5.49 estimated in total: calibration $1.32, EVAL $4.11, judge $0.06. Single run per
configuration; the ReconEval card warns single-run margins below ~0.08 R_w are noise, and the R_w
difference here (-0.038) is below that.

## D29: Python routing score and skill v3 (2026-12-20)

> **All EVAL numbers in D29 are a follow-up check after seeing EVAL**: the score and v3 were designed
> after the D28 EVAL results were known, so they are indicative, not official. Official results: D28,
> commit b18c2b1. The TRAIN calibration below is unaffected.

User decisions after D28: replace the model's confidence with a Python score for escalation; reword the
skill so its counterparty-reference signal never implies MATCH; add a held-out test on the agent's answer;
rerun only the EVAL counterparty, field-corruption and duplicate cases, capped at $0.60.

### Routing score (`app/agent/score.py`, deployed)

Four parts, each 0..1, equal-weight mean, computed by Python after the answer is validated:
- **validation**: 1 = first answer valid, 0.5 = valid after the retry, 0 = Python fallback.
- **skill agreement**: 0 if an approved skill's signal contradicts the answer (D26), else 1.
- **query coverage**: queries used / a full investigation's 8. Measured against the full budget on
  purpose: against each item's own budget, a 2-query short check scores 2/2 = 1.0, and the D28 errors
  were exactly those short checks.
- **sum check**: Python recomputes ledger vs matched bank amounts and checks they fit the answer (MATCH and
  non-amount types: equal, one currency; AMOUNT/FX/fee types: different; MISSING_MESSAGE: no matched rows).

`route()` no longer reads confidence; `Investigation.run()` escalates `below_threshold` when the score is
below `config.ESCALATION_THRESHOLD`. The model's confidence is still recorded and shown, nothing more.

**Calibration** (`python -m app.stage_d calibrate-score`): recomputed from the 100 saved D28 TRAIN runs
(skill v2) and their snapshots. **No model calls.**

| Calibration weighting | 95% target | 90% target |
|---|---|---|
| Stratified sample (10 per type, as D28) | threshold **0.8438**, 25/26 right (96.2%), coverage 26% | same (0.8438, 26%) |
| TRAIN type mix (MATCH = 55%) | 0.9375, 1 case kept, coverage 0.5% | same |

Deployed: **0.8438** (stratified, same convention as D28). On the TRAIN mix that threshold keeps 22% of
cases at 75% accuracy: the one wrong kept answer is a MATCH with a 0.07% amount difference that the agent
called AMOUNT_MISMATCH (policy-escalated anyway). Each of the 10 sampled MATCH cases stands for 174 TRAIN
cases, so one case decides the weighted result; the weighted numbers are not reliable at this sample size.
What the score can and cannot see: every wrong D28 answer was a Verified 2-query short check (score at
most 0.8125), but so were most right MATCH answers. The score cannot tell them apart; it routes **all**
short checks to a person.

**On EVAL, follow-up check after seeing EVAL** (score threshold applied in Python to the saved D28 runs; nothing tuned on them):

| | Skill v2 | No skill |
|---|---|---|
| Sent to a person as unsure | 81.9% [74.4, 86.7] | 79.2% [71.9, 83.5] |
| All escalations (incl. AMOUNT_MISMATCH policy) | 94.5% | 91.8% |
| Accuracy of the items not escalated | 0.807 [0.571, 1.000] | 0.832 [0.619, 1.000] |

The 95% target **is not met on EVAL** (wide interval: few items are kept). Better than D28's confidence
threshold (which kept nothing), but the score's only real lever is "did the agent do a full investigation".

### Skill v3 (`skills/reference-convention/v3.json`; tested here, approved in D30)

Hand edit of v2 (no writer call): `CP_SHARED_IDENTIFIER` now reads "Reference consistent ... Other fields
still need checking: amount, currency, value date, beneficiary name, bank code, and whether any field is
malformed. This signal is about the reference only". "Normal" wording removed from the title, the other
signals, evidence requirements, and rationale. SQL, signals, and suggested types are unchanged.
- **New static check** (`app/skills/check.py`): a signal with no suggested type may not use words that
  read as a match (normal, match/matches/matched, no exception, clean). v2 fails it; v3 passes.
- **Held-out Python tests** (`python -m app.skills retest reference-convention 3`): positives 20/20,
  counterexamples 20/20.
- **New held-out agent test** (`python -m app.skills agent-test reference-convention 3`): 4 COUNTERPARTY +
  4 FIELD_CORRUPTION TRAIN cases (never demo, skill, or Stage D calibration cases), each run with and
  without the skill. Fails if any case is flagged without the skill but called MATCH with it. Result:
  **0 suppressed, passed**; flagged with skill 3/8, without 2/8. `approve` now also requires this test.
  Cost $0.39 (a first attempt stopped at its own $0.25 cap after 7 of 8 cases because the per-run
  allowance was too cautious and was not resumable; fixed and rerun clean). The two attempts disagreed
  on some cases (run-to-run noise), so 8 cases is a weak test.

**EVAL rerun, v3, follow-up check after seeing EVAL** (`python -m app.stage_d rerun --cap 0.60`): same sampled
cases as D28, routing score on.
The cap stopped it at **37 of 45** cases ($0.47; the last 8 in round-robin order not started).

| Type (paired cases) | Type right v2 / v3 / none | Flagged v2 / v3 / none | Called MATCH v2 / v3 / none |
|---|---|---|---|
| COUNTERPARTY_MISMATCH (13) | 0 / 5 / 0 | 0 / 9 / 5 | 13 / 4 / 8 |
| FIELD_CORRUPTION (12) | 2 / 5 / 7 | 7 / 7 / 9 | 5 / 5 / 3 |
| DUPLICATE (12) | 8 / 5 / 0 | 8 / 5 / 0 | 4 / 7 / 12 |

- Counterparty recovered (flagged 0 -> 9 of 13). Field corruption typed right 2 -> 5, flagged unchanged.
- **Duplicates regressed** (typed right 8 -> 5). All 7 duplicates v3 called MATCH were escalated by Python
  as `skill_conflict` (the skill still says DUPLICATE), so none was auto-resolved; every other v3 answer
  fell below the score threshold. In this rerun nothing wrong was auto-resolved.
- Spliced indication only (v3 answers for these 3 types, v2 for the rest; **v3 was not run on MATCH**, which
  it could also change): R_w 0.822 [0.775, 0.866] vs v2 0.740 and no skill 0.779; type accuracy 0.823.

**Was open for the user (decided in D30):** approve v3 or not (`python -m app.skills approve reference-convention 3 --by <name>`;
v2 stays active until then); whether routing all short checks to a person is acceptable, or the Verified
budget (2 queries) should rise, which would be a TRAIN-side change followed by a new calibration.

**Spend for D29:** $0.47 EVAL rerun + $0.39 agent test = $0.86; calibration $0.

## D30: Decisions after D29 (2026-12-20)

User decisions:
- **Skill v3 approved and active** (`reference-convention` v3, approved by Suren). It replaces v2 for live
  runs. The saved demo run (`data/saved_run/`) was recorded with v2 and is replayed unchanged.
- **Threshold kept** at 0.8438 on the D29 routing score. **Escalating every 2-query short check to a person
  is accepted for now.** (Superseded by D34: the D34 score at its 90% cut-off, 0.8689.)
- **Official results stay D28, commit b18c2b1.** D29's EVAL numbers are labelled "follow-up check after
  seeing EVAL" in DECISIONS, the report (`data/stage_d/summary.json` -> `d29.label`), and the demo panel.
  The D28 numbers in `summary.json` are unchanged from b18c2b1 (checked field by field).
- **No more model spend** on this project. Stage D total: $5.49 (D28) + $0.86 (D29) = about $6.35 estimated.

**Future work** (also in README):
- **Bigger Verified budget, then recalibrate.** Give Verified items more than 2 queries so a MATCH answer is
  backed by a full check, rerun calibration on fresh TRAIN cases, and only then evaluate once more on a
  new EVAL sample. This is the fix for routing every short check to a person.
- ~~Hand-grade the 20 judge explanations~~ done in D32.
- Run v3 on MATCH and the other types (D29 only reran 3 types) in that next evaluation.
- Repeat runs to measure run-to-run noise (the ReconEval card warns single-run R_w margins under ~0.08 are noise).

## D31: Demo replay re-recorded with skill v3 and score routing (2026-12-20)

`python -m app.agent.run --cap 0.40` on the 13 demo items, with the same bot results the replay uses, skill v3,
and routing threshold 0.8438. Cost $0.20. It is now `data/saved_run/agent_results.json`. The D26 v2 recording
is kept as `data/saved_run/agent_results.v2.json`. `before_skill.json` (no-skill L-004/L-008 from D22) is
unchanged. `app.agent.run` gained `--cap`: it does not start an item if spend + 1.5x the costliest item so far
would pass the cap.

**Result:** verdict, type and proposed resolution right on **13/13** (v2 recording: also 13/13). Six items go to a
person: L-005 by policy (AMOUNT_MISMATCH), and **all 5 Verified short checks: L-001, L-002, L-004, L-006,
L-008** (`below_threshold`, score 0.8125). So **L-004 (DUPLICATE) and L-008 (MATCH) are right but escalated**.
The panel says so on both items, as the D30 decision implies. No skill conflicts and no validation retries.

Demo changes: Step 3 reports "classified right" (verdict, type, proposed resolution) and "sent to a person"
separately. Rows are green (right, automatic), amber (right, sent to a person) or red (wrong), and the table
shows the Python routing score instead of the model's confidence. Step 5's before/after cards show the
skill version, whether the item is wrong, and any escalation with its reason and score. The note that the
replay uses v2 is removed.

## D32: Judge vs human agreement (2026-12-20)

The user hand-graded the 20 blinded D28 explanations (same sheet, without the judge's grades):
18 supported, 2 partly (J-07, J-17). Stored in `data/stage_d/judge_handgrade.csv`; `report` now also gives a
human-by-judge confusion table. No model calls. Only the `judge` fields of `summary.json` changed; the D28
results are otherwise identical to b18c2b1.

**Agreement: 10/20 = 0.50** (Wilson 95% CI about 0.30-0.70).

| Human \ Judge | supported | partly | not supported |
|---|---|---|---|
| supported (18) | 9 | 8 | 1 |
| partly (2) | 1 | 1 | 0 |

- **The judge is too strict where the person is not:** 9 of the 10 disagreements are explanations the person
  rated supported. Most are absence claims ("no duplicate found in history") that a row list cannot show,
  and one (J-09) rests on the skill's convention, which the judge does not see.
- **The judge is too lenient where it matters:** the person rated J-07 and J-17 partly because each explanation
  misses a bank code in the description (`SSBMLWBIXXX` vs account `HLBKRSEOSEX`; `GOLDENGATE-501` vs
  `DEUTDEFFXXX`). The judge called J-17 supported and graded J-07 partly for a different reason (the absence
  claim), so it caught neither bank-code problem. Both cases are COUNTERPARTY_MISMATCH (agent: FIELD_CORRUPTION,
  MATCH), the type the agent misses most (D28).
- Conclusion: the judge is not yet a reliable stand-in for a human grader. Listed in the README as a limitation
  (bank-code blind spot), with future work: have the investigator and the judge compare the description's
  bank code with the account, then re-measure agreement.

## D33: Review item page leads with the routing score (2026-12-20)

The item page (`/item/<id>`) now shows Python's routing score, the threshold and whether the item fell below it,
and the four parts (validation, skill agreement, query coverage, sum check), each with a one-line meaning.
The model's own confidence is a small secondary line marked "recorded only; it does not route anything".
`import` now keeps `score_parts` in the audit event. Suggestions recorded before D29 say they have no score.

## D34: Routing score with field features, deployed at the 90% cut-off (2026-12-20)

**Why a new score:** the D29 score could only see how the agent worked (validation, skills, queries, sums), not
what the data shows. D32 found the bank-code blind spot: COUNTERPARTY_MISMATCH answered MATCH with
nothing in the score to catch it.

**Field features** (`app/agent/fields.py`), from each run's own snapshot, for the matched bank row (if the
answer cites none, the row whose reference carries the ledger reference's number; else "no row"):
date difference in days (or "does not parse"), payee vs ledger counterparty (exact, similar = one is a
prefix of the other, different), bank code at the end of the description vs the account (same three
values), reference (exact copy of the ledger reference, `CP-<kind>-<same number>` convention, other),
currency (same, different, invalid code), amount difference (or "does not parse": not two decimals).
Each difference points to the exception types it can mean (payee different -> BENEFICIARY, similar ->
PARTIAL; bank code different -> COUNTERPARTY, similar -> PARTIAL; exact reference -> DUPLICATE; date
differs -> VALUE_DATE; unparseable date/amount or invalid currency -> FIELD_CORRUPTION; currency differs ->
FX; amount differs -> the amount types; no row -> MISSING_MESSAGE). **Field agreement** = 1 when the
answer's type is one of them (MATCH: when there are none). The rules were written after looking at TRAIN
snapshots only.

**Score** (`app/agent/score.py`): `sigmoid(b0 + b1 * field_agreement + b2 * process)`, process = the D29
average of the four parts. **Three parameters**, L2-regularised logistic regression (lambda 1, fixed before
fitting) on whether verdict and type are right, fitted on the 100 saved TRAIN calibration runs:
b0 = -2.0021, b1 = 3.8446, b2 = 0.1123. A first try with all five parts as separate inputs (six numbers)
gave negative weights for validation and the sum check (collinear parts on 100 cases), which cannot be
explained, so it was dropped. With b2 that small, the score is almost entirely "does the answer agree with
the fields"; process only orders answers within each group.

**Cut-offs** (TRAIN, lowest score with at least the target share of right answers among those not already
escalated for another reason): 95% -> 0.8741, **90% -> 0.8689 (deployed)**. Unlike D29, policy escalations
are left out of the calibration pool, because the cut-off never decides them.

**Decision (user): deploy the 90% cut-off, 0.8689. It supersedes D30's 95% target.** Reasons:
- 95% was not reliable in TRAIN 5-fold cross-validation (fit and cut-off on 4/5, route the held-out 1/5):
  23/26 kept answers right, **88.5%**. It rests on very small process-score differences between agreeing answers.
- 90% held in the same cross-validation: 55/59 right, **93.2%**, the same as in-sample.
- **0 dangerous misses** (COUNTERPARTY or BENEFICIARY mismatch let through wrong) on TRAIN, in cross-validation,
  and on the EVAL follow-up: every one of them disagrees with the fields.
- Honesty note: the cut-off was first deployed at 95% (the D28/D29 rule, fixed before EVAL was computed). The
  switch to 90% was made after the EVAL follow-up numbers below had been seen; its stated reasons are TRAIN-only.

**Results** (`python -m app.stage_d routing`, `data/stage_d/routing_d34.json`). Escalated = sent to a person
for any reason; plain counts on the stratified samples; dangerous = COUNTERPARTY or BENEFICIARY let through wrong.

| | Cut-off | Verified escalated | Escalated (all) | Right / wrong of not escalated | Dangerous slipped |
|---|---|---|---|---|---|
| TRAIN, D34 90% (deployed) | 0.8689 | 30/69 (43%) | 41/100 | 55/59 (93.2%), 4 wrong (6.8%) | 0 of 20 |
| TRAIN, D34 95% | 0.8741 | 69/69 (100%) | 85/100 | 15/15, 0 wrong | 0 of 20 |
| TRAIN, D29 fallback | 0.8438 | 69/69 (100%) | 85/100 | 15/15, 0 wrong | 0 of 20 |

TRAIN field agreement vs right: agree 70 (65 right), disagree 30 (all wrong).

**EVAL, follow-up check after seeing EVAL** (not official results; official = D28, commit b18c2b1). Same
141 paired D28 cases, nothing fitted on them:

| Config | Score | Verified escalated | Escalated (all) | Right / wrong of not escalated | Dangerous slipped | Weighted: escalated, right of rest |
|---|---|---|---|---|---|---|
| skill v2 | D34 90% (deployed) | 44/98 (44.9%) | 59/141 | 77/82 (93.9%), 5 wrong | 0 of 28 | 26.3%, 96.8% |
| skill v2 | D34 95% | 98/98 (100%) | 125/141 | 16/16, 0 wrong | 0 of 28 | 94.5%, 100% |
| skill v2 | D29 | 98/98 (100%) | 125/141 | 16/16, 0 wrong | 0 of 28 | 94.5%, 100% |
| no skill | D34 90% (deployed) | 59/98 (60.2%) | 74/141 | 64/67 (95.5%), 3 wrong | 0 of 28 | 43.8%, 97.5% |
| no skill | D34 95% | 98/98 (100%) | 118/141 | 23/23, 0 wrong | 0 of 28 | 91.8%, 100% |
| no skill | D29 | 98/98 (100%) | 118/141 | 23/23, 0 wrong | 0 of 28 | 91.8%, 100% |

- At 95%, D34 escalates exactly the same items as D29 (checked item by item on TRAIN and EVAL).
- At 90%, every wrong answer let through is a VALUE_DATE_MISMATCH called MATCH (5 with skill v2, 3 without).
- **Correction while recording D34:** the saved D28 EVAL runs were made with the D28 confidence threshold,
  which had written `below_threshold` over the `policy` reason on every AMOUNT_MISMATCH answer. The first
  version of this report simply cleared `below_threshold`, so those policy escalations counted as "not
  escalated" (earlier figures: 44/141 escalated, 91/97 right). Python's routing is now redone on each saved
  answer (`validate.reroute`, which restores policy, skill-conflict and blocking reasons) before the cut-off.
  TRAIN runs and the saved demo run were not affected (no threshold had overwritten their reasons).

**Limitation: value-date blind spot.** Some VALUE_DATE_MISMATCH cases carry the same date in the ledger and the
bank row. No field check can see them, so an answer of MATCH agrees with the fields and passes the 90% cut-off:
these are the only wrong answers it lets through, on TRAIN (4 of 59 kept) and on the EVAL follow-up (5 of 82
kept with skill v2, 3 of 67 without).
Listed in the README limitations.

**Fallback:** `ROUTING_SCORE=d29` (env) restores the D29 average and cut-off 0.8438 (`config.load_routing`).
Without `app/agent/routing_score.json` the code also falls back to D29.

**Recorded per item now:** `score_parts` (five parts), `score_fields` (the features and the types they
point to) and `score_version`. The review item page lists field agreement first and shows the field
comparison table; it compares each suggestion with the cut-off of the score version it was recorded with.

**Saved demo run:** re-routed with `python -m app.agent.run --rescore data/saved_run/agent_results.json` (no
model calls; the model's answers are unchanged). All 13 items agree with the fields and are classified right.
At 0.8689 the 5 Verified short checks (score 0.8737) are now handled automatically, including L-004
(DUPLICATE) and L-008 (MATCH); only L-005 goes to a person, by policy (AMOUNT_MISMATCH). Before: 6 of 13
(D31). The D29-scored file is kept as `data/saved_run/agent_results.d29.json`. The panel says so.

**Spend for D34:** $0 (no model calls).

## D35: Cited rows must be retrieved as table rows or provided by Python; skill decisions in the audit log (2026-12-20)

**Why:** the presentation pass found that "seen" meant "the row id appeared anywhere in a query result". A
query such as `SELECT 'B-1'` made B-1 citable without reading it, so the claim "every cited row was returned
by one of its queries" could not be made. The user asked to fix it, with no model calls.

**The rule now** (`app/agent/sandbox.py`, `app/agent/investigate.py`):
- A row is **retrieved by the agent** only if a query returned it as a table row: its id was read from the
  `id` column of ledger, bank or ledger_history. Each query also runs on a **shadow copy** of the snapshot,
  held in memory, whose id values carry a secret random tag (`<id>\x1f<secret>`). Only ids read from an id
  column come back tagged; an id typed as a literal, sent as a parameter, or built from pieces comes back
  plain. A custom collation makes `=`, `IN`, `ORDER BY` and `GROUP BY` on id ignore the tag, so normal
  filters still work. `LIKE`, `substr()` or an explicit `COLLATE` on id do not; such a query retrieves fewer
  rows, so the rule errs on the strict side. The model never sees the shadow or the secret.
- The **target row** and rows in **approved-skill evidence** are **provided by Python**. They may be cited, but are
  recorded as such. Every result now carries `cited_rows`: row -> "retrieved by agent" | "provided by Python".
  The review item page shows this as a "source" column; the demo walkthroughs list it.
- A cited row that is neither is rejected with "was never returned as a table row by your queries (an id
  typed into the SQL does not count) and was not provided to you".
- Caveat: skill SQL returns one row per bank row, so with a skill active every bank row in the snapshot is
  "provided by Python" (by id and signal only). Such a row can be cited without the agent querying its fields;
  the label makes that visible.

**Tests** (`tests/test_safety_claims.py`): the former expected failure now passes. A literal id, a
parameter, an id built by concatenation, and a real read combined with a literal id (`UNION SELECT 'B-1'`)
all leave the row unretrieved and the answer rejected. Filtering by `IN`, joining, CTE + `GROUP BY` still
retrieve real rows. A row from skill evidence is accepted and labelled "provided by Python".

**Re-validation of saved runs** (`python -m app.stage_d citations`, `data/stage_d/citations_d35.json`). This is a
**follow-up check**: official results stay D28, commit b18c2b1, unchanged.

| Saved runs | Answers | Pass | Fail | Cannot re-check |
|---|---|---|---|---|
| Demo, current recording (`agent_results.json`) | 13 | 13 | 0 | 0 |
| Demo, v2 recording | 13 | 13 | 0 | 0 |
| Demo, before skill (`before_skill.json`, no SQL saved) | 2 | 0 | 0 | 2 |
| TRAIN calibration (D28, skill v2) | 100 | 100 | 0 | 0 |
| EVAL, official runs (D28, both configs) | 283 | 156 | 0 | 127 |
| EVAL skill v3 rerun (D29) | 37 | 37 | 0 | 0 |

- **No saved answer fails the stricter rule.** None would have failed the old rule either.
- **Demo:** the saved SQL was replayed on rebuilt snapshots. Every cited row, the target rows included, was
  retrieved by the agent's own queries. The demo recording now carries `cited_rows` (`--rescore`, answers unchanged).
- **Stage D did not save the agent's SQL**, so its queries cannot be replayed. Runs with a skill pass only because
  the skill evidence lists every bank row (each cited row is "provided by Python"); this says nothing about what
  the agent queried. **127 of the 142 no-skill EVAL answers** cite a bank row that needed the agent's own retrieval
  and **cannot be re-checked**; the other 15 cite only the target row. Future evaluation runs should save the SQL
  (README roadmap).

**Skill decisions:**
- `approve` now marks any older active version of the skill `superseded` (`superseded_by`, `superseded_at`).
  **v2 was marked superseded retroactively**, with v3's approval time and a note saying so.
- Every approve, reject and supersede is written to the **append-only audit log** as a `skill_decision` event
  (ledger id `skill:<name>`, actor = the person): at decision time by `python -m app.skills approve|reject`, and on
  every import from the version files, so a fresh log (`make demo` resets it) carries the history. The same
  decision has the same `source_hash` and is never logged twice. The version files stay the durable record.
- The audit table's kind check now allows `skill_decision`. An append-only log is never rewritten, so a log
  created before D35 is refused with a message to start a new one (`make demo` does).

**README and demo:** the third safety claim is back, worded as tested: every cited row was returned as a table
row by one of the agent's queries or provided by Python, and the record says which. The roadmap items "tighten the
seen-row check" and "skill approvals in the audit log" are done; "save the agent's SQL in evaluation runs" is added.

**Spend for D35:** $0 (no model calls).
