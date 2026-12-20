# Skill lifecycle: how `reference-convention` was learned, tested, rejected and approved

A **skill** is a reusable check written as read-only SQL. Python runs it on each item's snapshot and
gives the result to the investigator as evidence (D26). A skill is drafted by a model from reviewer
corrections, tested in Python on held-out cases, and used only after a person approves it.

```
TRAIN cases -> investigator -> reviewer marks right/wrong (simulated today) -> skill writer drafts SQL
   -> Python tests on held-out TRAIN cases (+ agent test since D29) -> person approves or rejects
   -> active: Python runs it for every applicable item; conflicts with the agent go to a person
```

Everything below is copied from `skills/reference-convention/v1.json`, `v2.json`, `v3.json` and
`app/skills/`. SQL is the exact stored text, only re-wrapped across lines.

## 1. The skill writer

- Model `gpt-6.3-astra`, reasoning effort `medium`, structured output (schema `SkillDraft` in
  [`app/skills/writer.py`](../app/skills/writer.py)), no tools.
- Input: 20 TRAIN reviewer records (8 of them agent mistakes). Each record holds the case's ledger and
  bank rows, the agent's answer and reason, the correct label, and `"reviewer": "simulated (TRAIN answer key)"`
  ([`app/skills/reviewer.py`](../app/skills/reviewer.py)). Demo and EVAL cases are never used, and Stage D
  calibration later excluded these cases.
- Output: a title, a plain-language `applies_when`, an applicability SQL, the skill SQL (one row per bank
  row with `bank_id` and `signal`), the ledger fields bound to its `?` marks, evidence requirements, one
  interpretation per signal (meaning and suggested exception type, or none), and a rationale.

**System prompt (verbatim):**

```text
You write one reusable investigation skill for a bank reconciliation agent.

The agent investigates one target ledger row at a time in a read-only SQLite snapshot:
- ledger(id, date, counterparty, reference, amount, currency, fx_rate, account)
- bank(id, date, description, amount, currency, account); description = "<statement ref> / <beneficiary> / <bank code>"
- ledger_history(id, date, reference)
All values are TEXT. Allowed: one SELECT (CTEs allowed) and common functions such as instr,
substr, replace, upper, lower, length, trim, abs, round, sum, count, coalesce, iif, like.

You get reviewer records: the agent's answer for a TRAIN case, the reviewer's correct label, and the
case's rows. Some are mistakes, some are confirmations. Find the general rule behind the focus
topic and write a skill that captures it.

Rules:
- Generalize. No row ids, no specific reference numbers, names, or amounts from the examples.
- Values of the target ledger row come in only through parameters (applicability_params, sql_params).
- `sql` must return one row per bank row in the snapshot, with columns bank_id and signal.
- Every value `signal` can take must have exactly one interpretation.
- A signal that means "references look normal" has suggested_exception_type null.
```

**Focus (user message), v1:**

> How the ledger reference relates to the statement reference in the bank description, and what that
> relationship says about whether the bank row is a normal settlement of the ledger row, a duplicate, or a
> data problem.

**Focus, v2 (the same text plus a scope line, added after v1 was rejected):**

> Scope: Only classify how the statement reference relates to the ledger reference. Do not check amounts,
> dates, currencies, names, or bank codes. Exactly one signal may suggest an exception type (the one the
> reference relation itself proves); every other signal must have suggested_exception_type null.

## 2. How a draft is tested

[`app/skills/check.py`](../app/skills/check.py), in the same read-only SQL sandbox the agent uses:

- **Positives** (20 held-out TRAIN DUPLICATE cases): pass if the skill applies and points to DUPLICATE.
- **Counterexamples** (20 held-out TRAIN cases of other types): pass only if the skill **stays silent**
  (suggests no exception type). A skill that names some other type there is outside its scope.
- **Static checks**: no literal copied from the examples (row ids, 3+ digit numbers); no duplicate signals;
  since D29, no "no type" signal whose meaning reads as a match (`normal`, `match`, `clean`, ...).
- **Agent test** (since D29, `python -m app.skills agent-test`): 8 held-out TRAIN cases (4 COUNTERPARTY,
  4 FIELD_CORRUPTION) run with and without the skill. It fails if any case flagged without the skill
  becomes MATCH with it.
- `approve` refuses a version that has not passed the tests (and the agent test, where required).

## 3. v1: drafted, tested, rejected

Drafted 2026-12-20T07:28:37Z by the writer ($0.1293; investigator runs for the corrections $0.2811).
Title: *Distinguish counterparty settlement references from duplicated ledger references and corrupted
statement fields.* It went beyond references: 10 signals, 7 of them about field integrity, beneficiary and
bank code.

| Signal | Suggested type |
|---|---|
| EXACT_LEDGER_REFERENCE | DUPLICATE |
| NORMAL_CP_REFERENCE, NO_REFERENCE_LINK, UNEXPECTED_OUR_REFERENCE | none |
| MALFORMED_DESCRIPTION, INVALID_STATEMENT_DATE, INVALID_STATEMENT_CURRENCY, EXCESS_AMOUNT_PRECISION | FIELD_CORRUPTION |
| BENEFICIARY_CONFLICT | BENEFICIARY_MISMATCH |
| DESCRIPTION_BANK_CODE_CONFLICT | COUNTERPARTY_MISMATCH |

Its SQL hard-coded the dataset's invalid-currency placeholder: `... OR bank_currency='ZZZ' THEN 'INVALID_STATEMENT_CURRENCY'`.

**Test results:** positives **20/20**, counterexamples **12/20**, passed **no**. The 8 failures:

| Case | Actually | Skill said (signal) |
|---|---|---|
| recon-002983 | FIELD_CORRUPTION | FIELD_CORRUPTION (EXCESS_AMOUNT_PRECISION) |
| recon-002715 | FIELD_CORRUPTION | FIELD_CORRUPTION (EXCESS_AMOUNT_PRECISION) |
| recon-002049 | FIELD_CORRUPTION | FIELD_CORRUPTION (INVALID_STATEMENT_DATE) |
| recon-000951 | BENEFICIARY_MISMATCH | BENEFICIARY_MISMATCH (BENEFICIARY_CONFLICT) |
| recon-002560 | BENEFICIARY_MISMATCH | BENEFICIARY_MISMATCH (BENEFICIARY_CONFLICT) |
| recon-003187 | COUNTERPARTY_MISMATCH | COUNTERPARTY_MISMATCH (DESCRIPTION_BANK_CODE_CONFLICT) |
| recon-003924 | COUNTERPARTY_MISMATCH | COUNTERPARTY_MISMATCH (DESCRIPTION_BANK_CODE_CONFLICT) |
| recon-000421 | PARTIAL_MATCH | **BENEFICIARY_MISMATCH** (BENEFICIARY_CONFLICT): a real error |

Seven are right labels outside the skill's scope (the strict "stay silent" rule). One is a real error: a
PARTIAL_MATCH (abbreviated name) called BENEFICIARY_MISMATCH, which the policy table turns into *reject*.
An earlier run of the tests reported 18 static errors; that was a tester bug (the literal check matched
across string literals), fixed and recorded in the file as `tests_superseded`.

**Rejection (audit entry in `v1.json`, verbatim):**

```json
"status": "rejected",
"rejected_by": "suren",
"rejected_at": "2026-12-20T07:33:42+00:00",
"rejection_reason": "Out of scope: added 7 field-integrity/beneficiary/bank-code signals learned from 6 examples, with dataset-specific literals (e.g. 'ZZZ'); one real error on held-out counterexamples (PARTIAL_MATCH called BENEFICIARY_MISMATCH, which the policy turns into reject); counterexamples 12/20 under the strict 'stay silent' rule. Replaced by a v2 limited to reference signals."
```

## 4. v2: redrafted with a narrower scope, approved

Drafted 2026-12-20T07:33:59Z from the same 20 corrections (reused, so no new investigator cost; writer
$0.1039). Title: *Distinguish duplicate ledger-reference echoes from normal counterparty settlement references.*

**Applies when** (params: `reference`, `reference`, `reference`):

```sql
SELECT CASE WHEN substr(trim(?), 1, 8) IN ('OUR-REF-', 'OUR-PAY-', 'OUR-INS-')
             AND length(trim(?)) = 14
             AND substr(trim(?), 9) GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]'
            THEN 1 ELSE 0 END AS applies
```

**Skill SQL** (params: `reference`):

```sql
WITH target AS (SELECT trim(?) AS ledger_ref),
statement_refs AS (
  SELECT id AS bank_id,
         trim(substr(coalesce(description, '') || '/', 1,
                     instr(coalesce(description, '') || '/', '/') - 1)) AS statement_ref
  FROM bank)
SELECT s.bank_id,
  CASE
    WHEN s.statement_ref = t.ledger_ref THEN 'EXACT_OUR_REFERENCE_ECHO'
    WHEN substr(s.statement_ref, 1, 7) IN ('CP-REF-', 'CP-PAY-', 'CP-INS-')
         AND substr(s.statement_ref, 8) = substr(t.ledger_ref, 9) THEN 'CP_SHARED_IDENTIFIER'
    WHEN (substr(s.statement_ref, 1, 7) IN ('CP-REF-', 'CP-PAY-', 'CP-INS-')
          AND substr(s.statement_ref, 8) GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]')
      OR (substr(s.statement_ref, 1, 8) IN ('OUR-REF-', 'OUR-PAY-', 'OUR-INS-')
          AND substr(s.statement_ref, 9) GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]')
    THEN CASE WHEN substr(s.statement_ref, -6) = substr(t.ledger_ref, -6)
              THEN 'OTHER_OUR_SHARED_IDENTIFIER' ELSE 'DIFFERENT_IDENTIFIER' END
    ELSE 'UNRECOGNIZED_REFERENCE'
  END AS signal
FROM statement_refs s CROSS JOIN target t
```

| Signal | Suggested type |
|---|---|
| EXACT_OUR_REFERENCE_ECHO | DUPLICATE |
| CP_SHARED_IDENTIFIER | none ("the normal settlement reference relationship") |
| OTHER_OUR_SHARED_IDENTIFIER, DIFFERENT_IDENTIFIER, UNRECOGNIZED_REFERENCE | none |

**Test results:** positives **20/20**, counterexamples **20/20**, static errors none (as recorded), passed **yes**.

**Approval (audit entry in `v2.json`, verbatim):**

```json
"status": "active",
"approved_by": "Suren",
"approved_at": "2026-12-20T07:37:22+00:00"
```

**What went wrong in use (D28):** on EVAL, v2 raised verdict and type accuracy but lowered R_w by 0.038. Its
`CP_SHARED_IDENTIFIER` meaning, "the normal settlement reference relationship", talked the agent out of
counterparty and field-corruption flags: a consistent reference was read as "this is a match". The static
check added in D29 now rejects that wording; re-checked today, v2 fails it on two signals
(`CP_SHARED_IDENTIFIER`, `OTHER_OUR_SHARED_IDENTIFIER`: the word "normal").

## 5. v3: hand edit of v2, agent-tested, approved

Written by hand at the user's request (D29), no writer call: `derived_from` v2. **SQL, applicability SQL,
signals and suggested types are identical to v2** (checked: the stored strings are equal). Only wording
changed: the title (*... from consistent counterparty references*), and the meanings and evidence
requirements no longer say "normal". The key signal now reads:

> CP_SHARED_IDENTIFIER: Reference consistent: the statement uses a recognized CP-prefixed reference with the
> same six-digit identifier as the ledger (the REF, PAY, or INS component may differ). Other fields still
> need checking ...

**Test results:** positives **20/20**, counterexamples **20/20**, static errors **none** (including the D29
check), passed **yes**. **Agent test:** passed, 0 suppressed (flagged with the skill 3/8, without 2/8; cost $0.20):

| Case | Actually | With v3 | Without |
|---|---|---|---|
| recon-001036 | COUNTERPARTY_MISMATCH | MATCH | MATCH |
| recon-001806 | COUNTERPARTY_MISMATCH | FIELD_CORRUPTION | MATCH |
| recon-002225 | COUNTERPARTY_MISMATCH | MATCH | MATCH |
| recon-002030 | COUNTERPARTY_MISMATCH | MATCH | MATCH |
| recon-002019 | FIELD_CORRUPTION | FIELD_CORRUPTION | FIELD_CORRUPTION |
| recon-003894 | FIELD_CORRUPTION | MATCH | MATCH |
| recon-002843 | FIELD_CORRUPTION | FIELD_CORRUPTION | VALUE_DATE_MISMATCH |
| recon-001837 | FIELD_CORRUPTION | MATCH | MATCH |

Eight cases is a weak test, and two attempts disagreed on some cases (run-to-run noise, D29).

**Approval (audit entry in `v3.json`, verbatim):**

```json
"status": "active",
"approved_by": "Suren",
"approved_at": "2026-12-20T16:48:58+00:00"
```

**Which version is in force:** v3. Since D35, approving a version marks any older active version of the same
skill `superseded`. v2 was marked retroactively (`v2.json`, verbatim):

```json
"status": "superseded",
"superseded_by": 3,
"superseded_at": "2026-12-20T16:48:58+00:00",
"superseded_note": "recorded retroactively in D35; v3's approval (approved_at) is when it took effect"
```

**In the audit log** (D35): every approve, reject and supersede is also written to the append-only audit log as a
`skill_decision` event (ledger id `skill:reference-convention`): at decision time by `python -m app.skills
approve|reject`, and on every import, so a fresh log (`make demo` resets it) carries the history. The same
decision is never logged twice. A fresh log shows, oldest first:

| Version | Decision | By | Decided at (UTC) |
|---|---|---|---|
| v1 | reject | suren | 2026-12-20T07:33:42 |
| v2 | approve | Suren | 2026-12-20T07:37:22 |
| v3 | approve | Suren | 2026-12-20T16:48:58 |
| v2 | supersede (by v3) | Suren | 2026-12-20T16:48:58 |

## 6. How real reviewer corrections would feed the loop

Today the reviewer is **simulated** from TRAIN labels. The review screen already records everything a real
correction needs. **This is a design; it is not built:**

1. **Collect.** Each `human_decision` event in `output/audit.db` with `"decision": "reject"` holds the
   reviewer's corrected verdict, exception type, resolution and matched bank rows, plus a required note. The
   suggestion it rejects (agent answer, reason, snapshot path) is the event it points to
   (`suggestion_event_id`). Approvals are confirmations.
2. **Convert.** Turn each (suggestion, decision) pair into the record format the writer already reads:
   ledger and bank rows from the snapshot, `predicted` from the suggestion, `correct` from the decision,
   `reviewer` = the person's name, and their note.
3. **Group.** Pick a focus once enough corrections share a pattern (for example, several rejected MATCH
   answers corrected to COUNTERPARTY_MISMATCH), so the writer sees a rule and not a single case.
4. **Draft and test** as now, but with held-out cases taken from *other* reviewed items, never the ones
   the draft learned from.
5. **Approve.** A person approves or rejects each version, as now; the decision goes into the version
   file and the append-only audit log (D35).

Risks to manage: reviewers can disagree or be wrong (look at agreement before learning from a pattern);
too few corrections per pattern (v1 learned 7 signals from 6 examples and overreached); and a skill that
suppresses flags (the agent test exists for exactly this).
