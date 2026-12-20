# Bank Recon Agent: from RPA bot to AI agent

> **Headline numbers** (held-out ReconEval EVAL split, official run D28, commit `b18c2b1`)
>
> | | AI agent + skill | Rules-only RPA bot |
> |---|---|---|
> | Verdict right (match vs exception) | **85%** [77, 90] | 66% |
> | Exception type right | **81%** [73, 86] | 47% |
> | Severity-weighted recall R_w | **0.740** (0.779 without the skill) | 0.398 |
> | Cost and time per item | **$0.0122**, 9.5 s | $0 |
> | Escalated for a person's judgement (D34 routing, follow-up check) | **26%**; 97% of the rest right; 0 wrong counterparty or beneficiary answers let through | n/a |
>
> The 13-item demo scores 13/13 but is hand-picked; the EVAL numbers above are the real measure.
> Brackets: 95% confidence intervals.

## What this project is, in plain English

Every month or quarter, a finance team has to **reconcile** its books: check that each payment in
the company's own ledger really shows up on the bank statement, with the right amount, date and
recipient. Payments that don't line up are called **exceptions** (a fee was taken off, the amount was
converted at the wrong exchange rate, the payment was sent twice, the name is wrong, and so on).
Someone has to find the cause of each one.

This project shows two generations of automation doing that job, side by side:

1. **The old way: a rule-based robot (RPA bot).** It logs in to a bank website, searches the bank for
   each ledger amount, and marks the item **Verified** if exactly one bank row has that exact amount,
   otherwise **Unverified**. It is fast but blind: it cannot say *why* something is wrong, and an exact
   amount match can still hide a problem (wrong recipient, duplicate, corrupted fields).
   The bot is taken from the public
   [robocorp/example-quarter-close-challenge](https://github.com/robocorp/example-quarter-close-challenge).
2. **The new way: an AI investigator.** For every item, an AI model looks at the ledger and bank data,
   decides whether it is a clean **MATCH** or an **EXCEPTION**, names the type of exception, and writes
   a short reason that points to the exact rows it used as evidence.

**The 9 exception types** (from the ReconEval dataset; weight = how much a miss counts in R_w):

| Type | What went wrong | Weight |
|---|---|---|
| `AMOUNT_MISMATCH` | The bank amount differs from the ledger amount | 1.0 |
| `FX_CONVERSION_ERROR` | A foreign-currency payment was converted at the wrong rate | 1.0 |
| `BENEFICIARY_MISMATCH` | The money went to a different payee name | 0.9 |
| `COUNTERPARTY_MISMATCH` | The payee name matches, but the bank code differs from the account | 0.9 |
| `VALUE_DATE_MISMATCH` | The bank posted it on a different date | 0.6 |
| `MISSING_MESSAGE` | There is no bank row for it at all | 0.6 |
| `PARTIAL_MATCH` | An abbreviated name or truncated bank code | 0.5 |
| `DUPLICATE` | The statement repeats our own reference: paid twice | 0.2 |
| `FIELD_CORRUPTION` | A malformed date, amount or currency | 0.2 |

Anything else is a clean **MATCH**. The demo adds four hand-made types: `FEE_DEDUCTION`, `SPLIT_PAYMENT`,
`COMBINED_PAYMENT` and `FX_FEE`.

The system can also **learn**: reviewer corrections are turned into reusable "skills" (checks written
as SQL), which a person must approve before the AI may use them
([how one skill was drafted, rejected, redrafted and approved](docs/skill_lifecycle.md)).

## Safety: who does what, and what is tested

- **The model investigates.** It writes read-only SQL against a snapshot of one item, cites the rows it
  relied on, and proposes a verdict and exception type. It never sees the answer key.
- **Python does everything that must be exact.** It checks that every cited row exists in the snapshot,
  recomputes every money figure (the reason text only contains Python-validated numbers), sets the
  resolution from a policy table learned on TRAIN (D22), runs approved skills itself (D26), and decides
  escalation with its own routing score (D29, field features since D34).
- **A person makes every final decision.** The AI only suggests. A reviewer approves or rejects each
  suggestion on the review screen, and every step is written to an append-only audit log (database triggers
  block edits and deletes).

**Checked by tests** ([`tests/test_safety_claims.py`](tests/test_safety_claims.py)):
- **The AI's SQL cannot write to ledger or bank data.** INSERT, UPDATE, DELETE, DROP, CREATE, REPLACE,
  `WITH ... UPDATE` and `VACUUM INTO` sent through a full investigation are all rejected; afterwards the
  snapshot holds exactly what it was built with, and `ledger.csv` and `bank.csv` are byte-identical.
- **Nothing becomes final without a person.** The only code that records a decision is the review page, and
  it needs a reviewer's name and an explicit approve or reject. Replaying the whole demo (bot and agent)
  records no decision and leaves all 13 items pending.
- **Every row the AI cites was shown to it, and the record says how** (D35). A cited row is accepted only if
  one of the agent's queries returned it as a table row (its id read from a table's id column; an id typed
  into the SQL, as a literal, a parameter or built from pieces, does not count), or if Python provided it: the
  target row, or a row listed in approved-skill evidence. The review page labels each cited row "retrieved by
  agent" or "provided by Python". Skill evidence lists every bank row in the snapshot by id and signal, so with
  a skill active a bank row can be cited without the agent querying its fields; the label shows when that happened.

## How it works (architecture)

```mermaid
flowchart LR
    D[("Ledger + bank data<br/>data/demo/*.csv")]
    B["Mock bank website<br/>app/bank"]
    R["RPA bot<br/>bot/reconcile.robot"]
    S["Per-item snapshot<br/>read-only SQLite"]
    A["AI investigator<br/>app/agent"]
    P["Python checks<br/>validate, policy, routing score"]
    H["Human review screen<br/>app/review"]
    L[("Audit log<br/>output/audit.db")]
    K["Approved skills<br/>skills/"]

    D --> B
    R -- "logs in, searches each amount" --> B
    B -- "Verified / Unverified" --> A
    D --> S --> A
    K -- "evidence" --> A
    A -- "suggestion + cited rows" --> P
    P -- "auto-suggest or escalate" --> H
    H -- "approve / reject" --> L
    H -. "corrections teach new skills (Stage C)" .-> K
```

Step by step, for one ledger item:

| # | Who | What happens |
|---|---|---|
| 1 | **RPA bot** (Robot Framework) | Opens the mock bank site in a real browser, searches the item's amount, and marks it Verified or Unverified. |
| 2 | **Python** | Builds a small read-only database (snapshot) with only this item and nearby rows from the same account. Labels and answers are never copied in. |
| 3 | **Python** | Runs any approved skills against the snapshot and passes their results to the AI as evidence. |
| 4 | **AI investigator** (OpenAI model) | Writes SQL queries against the snapshot, reads the results, and returns a verdict, an exception type, the rows it relied on, and a reason. It has a fixed query budget. |
| 5 | **Python** | Checks the answer: each cited row must have been returned as a table row by the agent's queries or provided by Python, money figures are recomputed. Picks the resolution from a policy table. Computes a **routing score** that decides whether a person must look at it. |
| 6 | **Human reviewer** | Sees the suggestion, the evidence rows and the AI's working notes, then approves or rejects (rejecting requires a correction). |
| 7 | **Audit log** | Records bot result, AI suggestion and human decision as separate rows, plus skill approvals, rejections and supersessions. Database triggers block edits and deletes. |

**Why the AI can't cheat:** the bot and the AI only ever read `ledger.csv` and `bank.csv`. The answer
key (`answer_key.csv`) and the raw dataset are used only by the scoring scripts, after predictions are saved.

**A real query the agent wrote** (demo item L-010, the first of its 4 queries, copied from
`data/saved_run/agent_results.json`; the trailing spaces in `'%Beta%  '` are the model's):

```sql
-- hypothesis: A bank row near the posting date or bearing the invoice, beneficiary, or exact amount
--             can identify the payment or its components.
SELECT * FROM bank WHERE date BETWEEN ? AND ? OR description LIKE ? OR description LIKE ?
  OR CAST(amount AS REAL)=? ORDER BY date,id
-- params ['2026-03-02', '2026-03-10', '%2042%', '%Beta%  ', 10000]  ->  3 rows: B-130, B-132, B-195
```

It found the two instalments (6,000.00 + 4,000.00). Python then recomputed both sums (10,000.00, and 0.00
against the ledger) before accepting the answer `SPLIT_PAYMENT`.

## How to run it

**You need:** macOS or Linux, Python 3.12, Node.js (for the bot's browser), and `make`.
An OpenAI API key is only needed to run the AI live; the default demo replays a saved real run for free.

```bash
make setup     # creates .venv, installs packages and the bot's browser, creates .env
               # then open .env and fill in BANK_USER and BANK_PASSWORD (any values you like;
               # they are the mock bank's login) and OPENAI_API_KEY (only for live runs)
make demo      # starts both apps and opens the guided home page
make stop      # stops the apps
make test      # runs the test suite (no API key needed)
```

`make demo` opens **http://127.0.0.1:5002**, a guided page with five steps: the problem, the RPA bot,
the AI agent, human review, and learning + results. "Replay saved run" is selected by default. Switch
to "Run live" to drive the real bot and call the AI (needs the API key).

| Address | What you see |
|---|---|
| http://127.0.0.1:5002/ | Guided 5-step demo (start here) |
| http://127.0.0.1:5002/review | Review queue: every AI suggestion waiting for a decision |
| http://127.0.0.1:5002/item/L-005 | One item: AI reason, evidence rows, routing score, approve / reject |
| http://127.0.0.1:5002/audit | The append-only audit log |
| http://127.0.0.1:5001/review-transactions | The mock company page the bot works on |

Other options: `make demo-auto` also runs the bot (in a visible browser) and the AI from the terminal
and prints a summary. `HEADLESS=true` hides the bot's browser, `NO_OPEN=1` skips opening a browser,
and `AGENT_MODEL` in `.env` picks the model. Note that `make demo` resets earlier results in `output/`.

Every individual command (run only the bot, only the agent, scoring, skills, evaluation) is listed in
[`CLAUDE.md`](CLAUDE.md).

## Navigating the codebase

```
app/
  bank/        mock bank website the bot drives (Flask): company ledger page + "Arcadia Bank (mock)"
  agent/       the AI investigator
  review/      human review screen: queue, item page, audit log (Flask)
  demo/        guided 5-step home page
  skills/      Stage C: learn skills from reviewer corrections
  stage_d/     Stage D: evaluation (calibration, scoring, rules-only baseline, explanation judge)
  db.py        append-only SQLite audit log
bot/           the rule-based RPA bot (Robot Framework) and its own README
data/          demo data, data-building scripts, the saved demo run, evaluation outputs
skills/        versioned skills, one JSON file per version (draft / tested / active / rejected)
tests/         pytest tests
docs/          business value and skill lifecycle write-ups
DECISIONS.md   every design decision (D1-D35) and why it was made
CLAUDE.md      full command reference
Makefile, run_demo.sh   one-command setup and demo
```

**Suggested reading order** (each file starts with a short docstring explaining its job):

| To understand... | Read |
|---|---|
| The old bot's rule | [`bot/README.md`](bot/README.md), [`bot/reconcile.robot`](bot/reconcile.robot), [`data/check_rule.py`](data/check_rule.py) |
| The input data | [`data/demo/ledger.csv`](data/demo/ledger.csv), [`data/demo/bank.csv`](data/demo/bank.csv) |
| What the AI is told | [`app/agent/prompts.py`](app/agent/prompts.py) |
| The investigation loop | [`app/agent/investigate.py`](app/agent/investigate.py) (query, inspect, answer, validate) |
| What the AI can see and run | [`app/agent/snapshot.py`](app/agent/snapshot.py) (column allowlist), [`app/agent/sandbox.py`](app/agent/sandbox.py) (read-only SQL) |
| How Python checks the AI | [`app/agent/validate.py`](app/agent/validate.py), [`app/agent/policy.py`](app/agent/policy.py), [`app/agent/score.py`](app/agent/score.py) |
| The answer format | [`app/agent/schema.py`](app/agent/schema.py) |
| Human review and audit trail | [`app/review/__init__.py`](app/review/__init__.py), [`app/db.py`](app/db.py) |
| Learning skills | [`docs/skill_lifecycle.md`](docs/skill_lifecycle.md), [`app/skills/__init__.py`](app/skills/__init__.py), [`skills/reference-convention/`](skills/reference-convention/) |
| Evaluation | [`app/stage_d/__main__.py`](app/stage_d/__main__.py), [`app/stage_d/metrics.py`](app/stage_d/metrics.py) |
| Why each choice was made | [`DECISIONS.md`](DECISIONS.md) |
| Hours saved, cost, risk | [`docs/business_value.md`](docs/business_value.md) |

## Project stages

The work was built in four stages:

| Stage | What | Run |
|---|---|---|
| A | Investigator: one read-only SQL tool, Python-checked evidence and arithmetic | `python -m app.agent.run`, `python -m app.agent.report` |
| B | Review screen + append-only audit log | `python -m app.review import`, `python -m app.review` |
| C | Skills learned from (simulated) reviewer corrections, approved by a person | `python -m app.skills draft reference-convention` |
| D | Calibration on TRAIN, evaluation on EVAL, rules-only baseline, explanation judge; routing score fitted on saved TRAIN runs | `python -m app.stage_d calibrate`, then `eval`, `bot`, `judge`, `report`; `routing` (D34) |

## Results in one paragraph

On the held-out test split, the rules-only bot got the verdict right 66% of the time (all 800 cases).
The AI investigator with its learned skill got it right **85%** of the time and named the exception
type correctly **81%** of the time (vs 47% for the bot), at about **1.2 cents and 10 seconds per item**
(measured on a stratified sample of 141 cases, weighted to the full mix). The learned skill was a trade-off:
it raised accuracy but **lowered severity-weighted recall R_w by 0.038** (0.740 vs 0.779 without it, 95% CI of
the drop 0.007 to 0.069), because it talked the agent out of some counterparty flags; skill v3 rewords it
(D29). The weak spot is knowing when
it is sure: the AI's own confidence was useless (0.99 on right and wrong answers alike), so it was
replaced by a Python-computed routing score that checks the answer against the ledger and bank fields
(D34). On the TRAIN calibration runs it sends 41% of items to a person, and 93% of the rest are right, with
no wrong counterparty or beneficiary answer let through; on the EVAL follow-up, weighted to the full mix, 26%
go to a person and 97% of the rest are right. Full tables, confidence intervals and caveats are below.

## Glossary

| Term | Meaning |
|---|---|
| Ledger | The company's own record of payments. |
| Bank statement | What the bank says actually happened. |
| Verified / Unverified | The old bot's label: exactly one bank row has the same amount, or not. |
| MATCH / EXCEPTION | The AI's verdict: the item reconciles cleanly, or something is wrong. |
| Exception type | The kind of problem, e.g. `AMOUNT_MISMATCH`, `FX_CONVERSION_ERROR`, `DUPLICATE`, `COUNTERPARTY_MISMATCH`. |
| Resolution | What to do about it (looked up from a policy table, not chosen by the AI). |
| Escalation / routing | Sending an item to a person because the system is not sure, or because policy requires it. |
| Skill | A reusable SQL check learned from corrections; used only after a person approves it. |
| ReconEval, TRAIN / EVAL | The public reconciliation dataset used here. TRAIN is used for tuning; EVAL is held out for scoring only. |
| R_w | Severity-weighted recall: how many real problems were caught, counting serious ones more. |

## Results

### Official results: D28, commit `b18c2b1`

Held-out ReconEval EVAL split, never used for tuning. Agent `gpt-6.2-sol` with and without skill v2 on
141 paired cases (stratified across MATCH and all 9 exception types; the $6 spend cap stopped 17 of 300
runs), weighted back to the EVAL type mix. Rules-only bot on all 800 EVAL cases. 95% stratified-bootstrap
confidence intervals in brackets.

| Metric | Agent + skill v2 | Agent, no skill | Rules-only bot |
|---|---|---|---|
| Verdict accuracy | 0.850 [0.771, 0.903] | 0.707 [0.570, 0.822] | 0.660 [0.644, 0.675] |
| Exception-type accuracy | 0.805 [0.726, 0.855] | 0.654 [0.514, 0.768] | 0.472 [0.456, 0.487] |
| Resolution accuracy (agent's proposal) | 0.851 [0.775, 0.895] | 0.718 [0.580, 0.834] | n/a |
| Severity-weighted recall R_w (always-EXCEPTION: 0.667) | 0.740 [0.708, 0.769] | 0.779 [0.733, 0.822] | 0.398 |
| Flag precision / F1 | 0.912 / 0.829 | 0.672 / 0.709 | 0.785 / 0.524 |
| Escalated to a person | 100% | 100% | n/a |
| Cost per case | $0.0122 | $0.0153 | $0 |
| Latency per case | 9.5 s | 10.9 s | n/a |

What it shows:
- The agent beats the rules-only bot on verdict and exception-type accuracy, and both configurations beat the
  always-EXCEPTION R_w baseline (0.667). Flag precision beats the bot only with the skill.
- **Escalation did not work.** At the time it routed on the model's own confidence, which was 0.99 for right
  and wrong answers alike, so the TRAIN-calibrated threshold came out at 1.0 and everything went to a person.
- **Skill v2 was a mixed result.** It raised verdict and type accuracy (+0.14, +0.15, paired) and fixed duplicates, but
  lowered R_w (-0.038): its "normal settlement reference" signal talked the agent out of counterparty and
  field-corruption flags.
- Blinded judge (`gpt-5.6-terra`, 20 explanations): 10 supported, 9 partly, 1 not supported. Hand-graded by a
  person, also blind: 18 supported, 2 partly. **Judge-human agreement: 10/20 (0.50, 95% CI about 0.30-0.70).**
  The judge is stricter than the person on absence claims ("no duplicate found"): 9 of the 10 disagreements are
  explanations the person rated supported. On the other side, it missed both problems the person found (see
  Limitations), so it is not yet a reliable stand-in for a human grader.

### Cost per case

Official D28 cost: **$0.0122 per case** with the skill ($0.0153 without), weighted to the EVAL mix; 3.6 model calls and 2.5 SQL queries
per case on average (plain mean over the stratified sample). Stage D logged cost, not tokens, so the token split below comes
from the saved demo run (13 items, 56 calls; `data/saved_run/agent_results.json`), which is a little dearer
per item because it has decoy rows and more full investigations:

| Part | Tokens per item | Price per 1M tokens (`gpt-6.2-sol`, Standard) | Cost per item |
|---|---|---|---|
| Fresh input | 4,295 | $2.00 | $0.0086 |
| Cached input (earlier turns re-sent) | 3,878 | $0.10 | $0.0004 |
| Output (incl. 23 reasoning tokens) | 660 | $10.00 | $0.0066 |
| **Total** | 8,833 | | **$0.0156** |

Input dominates because each turn re-sends the conversation so far; caching makes most of the repeat cheap.
Cost = (fresh x $2 + cached x $0.10 + output x $10) / 1M ([`app/agent/provider.py`](app/agent/provider.py)).
Prices were checked on 2026-12-19; all costs are estimates from token counts, not invoices.

### Pinned model and settings for the official run (`b18c2b1`)

| Setting | Value |
|---|---|
| Investigator | `gpt-6.2-sol`, OpenAI Responses API, SDK `openai==3.74.1` |
| Reasoning effort | `medium` (no temperature set) |
| Request options | `store=False` (encrypted reasoning passed back), `parallel_tool_calls=False`, strict JSON-schema answer |
| Tool | one: `query_case` (read-only SQL on the item's snapshot) |
| Query budget | 2 for bot-Verified items, 8 for Unverified |
| Sandbox | max 200 rows per result, 2 s per query, snapshot window 30 days |
| Skill | `reference-convention` v2 (with-skill configuration) |
| Escalation | model confidence, threshold 1.0 calibrated on TRAIN (since replaced: D29, D34) |
| Judge / skill writer | `gpt-5.6-terra` (effort `low`) / `gpt-6.3-astra` (effort `medium`) |

The model's answers are not deterministic, so a rerun at `b18c2b1` gives somewhat different numbers; the saved
runs in `output/stage_d/` are what `python -m app.stage_d report` scores.

### Follow-up check after seeing EVAL (D29, not official results)

These were designed after the official numbers above were known, so they are indicative only.
- **Python routing score** replaced the model's confidence: validation, skill agreement, query coverage
  (out of a full 8-query investigation) and an amount check. Threshold 0.8438, calibrated on the saved TRAIN
  runs with no model calls (96% of kept answers right, 26% of cases kept). Applied to the official EVAL
  answers: 82% go to a person as unsure, and the rest are 81% right [57, 100]. The 95% target is not met.
- **Skill v3** rewords the counterparty-reference signal to "reference consistent, other fields still need
  checking". Rerun on 37 EVAL counterparty, field-corruption and duplicate cases: counterparty flagged
  0 -> 9 of 13, field corruption typed right 2 -> 5 of 12, duplicates typed right 8 -> 5 of 12 (the missed
  duplicates were escalated as skill conflicts, so none went unescalated).

### Routing score with field features (D34, no model calls)

Python now compares the matched bank row with the ledger row field by field: date difference, payee
(exact, similar, different), the bank code in the description vs the account, reference (exact copy, the
counterparty's `CP-` convention, other), currency, and amount difference
([`app/agent/fields.py`](app/agent/fields.py)). **Field agreement** = 1 when the answer's type explains
exactly the differences found. The score is `1 / (1 + exp(-(b0 + b1 * field agreement + b2 * process)))`,
where process is the old D29 average; b0, b1, b2 are fitted on the 100 saved TRAIN runs
(`python -m app.stage_d routing`, results in `data/stage_d/routing_d34.json`).

- On TRAIN, all 30 answers that disagree with the fields are wrong; 65 of the 70 that agree are right.
  The 5 others are 4 VALUE_DATE_MISMATCH cases with no visible date difference, and one MATCH with a
  small amount difference.
- Escalated = sent to a person for any reason. Dangerous = COUNTERPARTY or BENEFICIARY mismatch let through wrong.

| | Cut-off | Verified escalated | Escalated (all) | Right of not escalated | Dangerous slipped |
|---|---|---|---|---|---|
| TRAIN, D34 at 90% (deployed) | 0.8689 | 30/69 (43%) | 41/100 | 55/59 (93%) | 0 of 20 |
| TRAIN, D34 at 95% | 0.8741 | 69/69 (100%) | 85/100 | 15/15 | 0 of 20 |
| TRAIN, D29 (fallback) | 0.8438 | 69/69 (100%) | 85/100 | 15/15 | 0 of 20 |
| EVAL follow-up, D34 at 90% (deployed) | 0.8689 | 44/98 (45%) | 59/141 | 77/82 (94%) | 0 of 28 |
| EVAL follow-up, D34 at 95% | 0.8741 | 98/98 (100%) | 125/141 | 16/16 | 0 of 28 |
| EVAL follow-up, D29 (fallback) | 0.8438 | 98/98 (100%) | 125/141 | 16/16 | 0 of 28 |

EVAL rows: skill v2, the 141 paired D28 cases, plain counts on the stratified sample. Weighted to the EVAL
mix, the 90% cut-off sends 26% of items to a person (policy escalations included) and 97% of the rest are right. **Why 90% and not 95%:** in 5-fold
cross-validation on TRAIN, the answers kept at the 95% cut-off were only 88.5% right, while the 90% cut-off held
at 93.2%, with 0 counterparty or beneficiary misses. At 95% the new score would send exactly the same items to a
person as D29. The switch to 90% was decided after the EVAL follow-up numbers had been seen (D34).

## How it was evaluated

- **Splits.** TRAIN for everything that is tuned: the resolution policy, skills, and thresholds. EVAL only for
  scoring. The demo and Stage C cases are excluded from calibration.
- **Cases.** One ledger row and its statement row per case (no statement for MISSING_MESSAGE). The bot
  status comes from the exact-amount rule. The investigator never sees labels, and only the scoring step reads them.
- **Stratified sample, weighted back.** Equal counts per type so rare types are measured, then each case is
  weighted by (EVAL count / sample count) of its type, so the numbers compare with the bot on all 800.
- **R_w** as ReconEval defines it: for types with weight >= 0.9, any flag counts; otherwise the exact type
  must be right. Always-EXCEPTION recomputes to 0.667.
- **Spend cap.** A case starts only if the spend so far, plus a worst-case allowance for running cases,
  stays under the cap; jobs are interleaved by type so a stop leaves a balanced, paired subset.

## Current settings (D30, D34)

- Escalation routes on the D34 Python score (field agreement + process checks), **cut-off 0.8689 for the 90%
  target**, which replaces D30's 95% target. A 2-query short check (bot status Verified) that agrees with the
  fields is no longer escalated: on TRAIN 43% of Verified items are escalated instead of 100%. Escalated items
  are flagged as needing a person's judgement; every other item still waits for a person's approval. The old D29 score is a fallback: `ROUTING_SCORE=d29`.
- Skill `reference-convention` **v3** is active (approved by a person). `approve` requires the held-out
  Python tests and a held-out agent test: with vs without the skill, no flagged case may turn into MATCH.
- The saved demo run (`data/saved_run/agent_results.json`) was recorded with v3 (D31) and re-routed with
  the D34 score at 0.8689 (`python -m app.agent.run --rescore`, no model calls, answers unchanged). All 13
  items are classified right, and only L-005 (AMOUNT_MISMATCH, by policy) goes to a person; the 5 Verified
  short checks, including L-004 and L-008, are not escalated (6 were under D29). The v2
  recording is kept as `agent_results.v2.json` and the D29-scored file as `agent_results.d29.json`.

## Limitations

- One run per configuration. The ReconEval card warns that single-run R_w margins below about 0.08 are noise.
- The calibration sample is small (100 TRAIN cases, 10 MATCH), so weighting it to the real type mix is unstable.
- PARTIAL_MATCH (an unstated abbreviation rule in ReconEval) is missed by every configuration.
- The reviewer in Stage C is simulated from TRAIN labels, not a person (see below).
- Costs are estimates from token counts and list prices.
- **Bank-code blind spot.** The bank description ends with a bank code (`<ref> / <beneficiary> / <bank code>`).
  Explanations do not compare it with the account, and the judge does not notice when it is missing. In the hand
  grades, J-07 (`SSBMLWBIXXX` vs account `HLBKRSEOSEX`) and J-17 (`GOLDENGATE-501` vs `DEUTDEFFXXX`) were rated
  partly for this reason; the judge called J-17 supported and graded J-07 partly for an unrelated reason. Both
  are COUNTERPARTY_MISMATCH cases (the agent said FIELD_CORRUPTION and MATCH), which fits the agent's weak
  counterparty results. Since D34, Python's routing score compares the bank code itself, so such answers go to a
  person; the explanations and the judge still do not.
- **Older runs cannot all be re-checked for citations.** The stricter D35 rule was replayed on the saved runs
  (`python -m app.stage_d citations`, a follow-up; official numbers unchanged): no answer fails. But Stage D did
  not save the agent's SQL, so the 127 no-skill EVAL answers that cite a bank row cannot be re-checked, and
  with-skill answers pass only because skill evidence lists every bank row.
- **Value-date blind spot.** Some VALUE_DATE_MISMATCH cases have the same date in the ledger and the bank row.
  No field check can see them, so an answer of MATCH agrees with the fields and passes the 90% cut-off. They are
  the only wrong answers it lets through, on TRAIN (4 of 59 kept) and on the EVAL follow-up (5 of 82, D34).

## Roadmap (future work, in priority order)

Effort is a rough estimate for one engineer who knows the code; model spend is estimated from D28's cost per
run (about $0.018).

| # | Item | Why | Effort | Model spend |
|---|---|---|---|---|
| 1 | **Bigger Verified budget, then recalibrate**: give bot-Verified items more than 2 queries, refit the D34 score on fresh TRAIN cases, evaluate once on a new EVAL sample | A MATCH should rest on a full check; gives a clean (not follow-up) measure of D34 routing | 2-3 days | about $10 |
| 2 | **Repeat runs and run v3 on every type**, MATCH included (3 repeats of the EVAL sample) | Single-run R_w margins under about 0.08 are noise; D29 reran only 3 types | 1 day | about $15-20 |
| 3 | **Bank code in explanations and in the judge**: have the investigator and the judge compare the description's bank code with the account, then re-measure judge-human agreement (0.50 today) | D32's blind spot: explanations and the judge still miss it, even though routing now checks it | 1 day | about $1 |
| 4 | **Investigate the value-date blind spot**: find what marks these cases in the data, since the dates are identical | The only wrong answers the 90% cut-off lets through | 0.5-1 day | $0 |
| 5 | **Save the agent's SQL in evaluation runs**, so every future run can be re-checked like the demo | D35 could not re-check 127 EVAL answers | 0.5 day | $0 |
| 6 | **Real reviewer corrections feed Stage C** ([design](docs/skill_lifecycle.md#6-how-real-reviewer-corrections-would-feed-the-loop)) | Replaces the simulated reviewer | 2-3 days | about $0.40 per draft (v1: $0.13 writer + $0.28 investigator) |

## Where the Stage C corrections come from

Stage C learns from reviewer corrections. **The reviewer is simulated: its answers come from the
ReconEval TRAIN answer key, not from a person.** The pipeline runs the investigator on TRAIN cases
(never the demo items, never the eval split), the simulated reviewer marks each answer right or
wrong using the TRAIN label, and the skill writer (`gpt-6.3-astra`) drafts a skill from those
records. A draft is tested in Python on held-out TRAIN cases (about 20 positives and 20
counterexamples), plus a held-out agent test (D29), and becomes active only when a person approves it
(`python -m app.skills approve <name> <version> --by <name>`).

The investigator itself never sees TRAIN labels; only the skill writer sees the corrections. The full
history of the one skill (writer prompt, v1's rejection, the SQL and tests of v2 and v3, the approval
entries) is in [`docs/skill_lifecycle.md`](docs/skill_lifecycle.md).

## Data

ReconEval: Caio Theodoro, *ReconEval* v0.1.0, CC-BY-4.0,
huggingface.co/datasets/caiotheodoro/recon-eval. The demo (`data/demo/`) is built from TRAIN only;
`answer_key.csv` is for scoring and is never given to the bot or the agent.
