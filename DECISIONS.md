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

## D4: Agent framework: LangGraph

**Why:** the investigation is an explicit state graph (load item -> gather evidence -> suggest -> stop),
so each step is visible and testable. Model providers plug in through LangChain integrations
(`langchain-anthropic`, `langchain-openai`).

## D5: Local open-source model: OPEN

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

### Escalation threshold: PENDING (needs the agent; D5 model still open)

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

Chosen threshold: **TBD**. Model: TBD. Sample size: TBD. Date: TBD.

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
