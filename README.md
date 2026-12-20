# Bank Recon Agent: from RPA bot to AI agent

A rule-based Robot Framework bot (from
[robocorp/example-quarter-close-challenge](https://github.com/robocorp/example-quarter-close-challenge))
marks each company transaction **Verified** or **Unverified** by searching its exact amount in the
bank. An AI investigator then reviews **every** item and proposes a verdict, exception type and
resolution with a reason. Python checks every claim, decides what goes to a person, and a human
approves or rejects each suggestion.

```
bot (exact amount) -> investigator (SQL over a per-item snapshot) -> Python validation, policy, routing -> human review
```

## Quick start

```bash
make setup        # Python 3.12 + Node.js needed; creates .venv and .env
# fill in OPENAI_API_KEY, BANK_USER, BANK_PASSWORD (and optionally AGENT_MODEL) in .env
make demo         # opens the guided home page at http://127.0.0.1:5002 (no API key needed to replay)
make stop
make test
```

The home page walks through five steps: the problem, the RPA bot, the AI agent, human review, and
learning + results. "Replay saved run" is the default, so the demo needs no key and costs nothing.
All commands are in `CLAUDE.md`; the reason behind each choice is in `DECISIONS.md` (D1-D32).
**Business value** (hours saved, share auto-resolved, cost per 1,000 items, risk reduction, what
production needs): [`docs/business_value.md`](docs/business_value.md).

## Stages

| Stage | What | Run |
|---|---|---|
| A | Investigator: one read-only SQL tool, Python-checked evidence and arithmetic | `python -m app.agent.run`, `python -m app.agent.report` |
| B | Review screen + append-only audit log | `python -m app.review import`, `python -m app.review` |
| C | Skills learned from (simulated) reviewer corrections, approved by a person | `python -m app.skills draft reference-convention` |
| D | Calibration on TRAIN, evaluation on EVAL, rules-only baseline, explanation judge | `python -m app.stage_d calibrate`, then `eval`, `bot`, `judge`, `report` |

## Division of labour

- **The model** investigates: it writes SQL against a read-only snapshot of one item, cites the rows it
  saw, and proposes a verdict and exception type.
- **Python** does everything that must be exact: it checks that cited rows exist and were seen, recomputes
  every money figure (the reason text only contains Python-validated numbers), sets the resolution from a
  policy table learned on TRAIN (D22), runs approved skills itself (D26), and decides escalation from its
  own routing score (D29).
- **A person** makes every final decision on the review screen; each step is kept in an append-only audit log.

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

### Follow-up check after seeing EVAL (D29, not official results)

These were designed after the official numbers above were known, so they are indicative only.
- **Python routing score** replaced the model's confidence: validation, skill agreement, query coverage
  (out of a full 8-query investigation) and an amount check. Threshold 0.8438, calibrated on the saved TRAIN
  runs with no model calls (96% of kept answers right, 26% of cases kept). Applied to the official EVAL
  answers: 82% go to a person as unsure, and the rest are 81% right [57, 100]. The 95% target is not met.
- **Skill v3** rewords the counterparty-reference signal to "reference consistent, other fields still need
  checking". Rerun on 37 EVAL counterparty, field-corruption and duplicate cases: counterparty flagged
  0 -> 9 of 13, field corruption typed right 2 -> 5 of 12, duplicates typed right 8 -> 5 of 12 (the missed
  duplicates were escalated as skill conflicts, none auto-resolved).

### Routing score with field features (D33, no model calls)

Python now compares the matched bank row with the ledger row field by field: date difference, payee
(exact, similar, different), the bank code in the description vs the account, reference (exact copy, the
counterparty's `CP-` convention, other), currency, and amount difference
([`app/agent/fields.py`](app/agent/fields.py)). **Field agreement** = 1 when the answer's type explains
exactly the differences found. The score is `1 / (1 + exp(-(b0 + b1 * field agreement + b2 * process)))`,
where process is the old D29 average; b0, b1, b2 are fitted on the 100 saved TRAIN runs
(`python -m app.stage_d routing`, results in `data/stage_d/routing_d33.json`).

- On TRAIN, all 30 answers that disagree with the fields are wrong; 65 of the 70 that agree are right.
  The 5 others are 4 VALUE_DATE_MISMATCH cases with no visible date difference, and one MATCH with a
  small amount difference.
- Escalated = sent to a person for any reason. Dangerous = COUNTERPARTY or BENEFICIARY mismatch let through wrong.

| | Cut-off | Verified escalated | Escalated (all) | Right of not escalated | Dangerous slipped |
|---|---|---|---|---|---|
| TRAIN, D33 at 95% (deployed) | 0.8741 | 69/69 (100%) | 85/100 | 15/15 | 0 of 20 |
| TRAIN, D33 at 90% | 0.8689 | 30/69 (43%) | 41/100 | 55/59 (93%) | 0 of 20 |
| TRAIN, D29 (fallback) | 0.8438 | 69/69 (100%) | 85/100 | 15/15 | 0 of 20 |
| EVAL follow-up, D33 at 95% | 0.8741 | 98/98 (100%) | 110/141 | 30/31 (97%) | 0 of 28 |
| EVAL follow-up, D33 at 90% | 0.8689 | 44/98 (45%) | 44/141 | 91/97 (94%) | 0 of 28 |
| EVAL follow-up, D29 (fallback) | 0.8438 | 98/98 (100%) | 110/141 | 30/31 (97%) | 0 of 28 |

EVAL rows: skill v2, the 141 paired D28 cases, plain counts on the stratified sample (weighted to the EVAL
mix, the 90% cut-off escalates 14% and is 93% right on the rest). At the 95% cut-off the new score sends
exactly the same items to a person as D29. The 95% is also not robust: in 5-fold cross-validation on TRAIN the
held-out answers kept at that cut-off were 88% right; at 90% they were 93%.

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

## Current settings (D30, D33)

- Escalation routes on the D33 Python score (field agreement + process checks), cut-off 0.8741 for the 95%
  target. **Every 2-query short check (bot status Verified) still goes to a person**, as accepted in D30.
  The 90% cut-off (0.8689) would cut that to about 45%, but it is not deployed without the user's decision.
  The old D29 score is a fallback: `ROUTING_SCORE=d29`.
- Skill `reference-convention` **v3** is active (approved by a person). `approve` requires the held-out
  Python tests and a held-out agent test: with vs without the skill, no flagged case may turn into MATCH.
- The saved demo run (`data/saved_run/agent_results.json`) was recorded with v3 and score routing (D31):
  all 13 items are classified right, and 6 go to a person: the 5 Verified short checks (including L-004
  and L-008) and L-005 (AMOUNT_MISMATCH, by policy). The earlier v2 recording is kept as
  `agent_results.v2.json`. Its scores were recomputed with the D33 score (`python -m app.agent.run --rescore`,
  no model calls). The same 6 items go to a person; the D29-scored file is `agent_results.d29.json`.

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
  counterparty results. Since D33, Python's routing score compares the bank code itself, so such answers go to a
  person; the explanations and the judge still do not.
- **Invisible value-date mismatches.** Some VALUE_DATE_MISMATCH cases have the same date in both rows. No field
  check can see them, and they are the only wrong answers the 90% cut-off lets through.

## Future work

- **Bigger Verified budget, then recalibrate.** Give Verified items more than 2 queries so that a MATCH is
  backed by a full check. Recalibrate the routing score on fresh TRAIN cases, then evaluate once on a new
  EVAL sample. This is the fix for sending every short check to a person. Alternatively, deploy D33's 90%
  cut-off, which already keeps most correct short checks away from a person on TRAIN.
- Have the investigator compare the description's bank code with the account, and give the judge the same
  check, then re-measure judge-human agreement.
- Evaluate v3 on all types, MATCH included (the follow-up reran only 3 types).
- Repeat runs to measure run-to-run noise.

## Where the Stage C corrections come from

Stage C learns from reviewer corrections. **The reviewer is simulated: its answers come from the
ReconEval TRAIN answer key, not from a person.** The pipeline runs the investigator on TRAIN cases
(never the demo items, never the eval split), the simulated reviewer marks each answer right or
wrong using the TRAIN label, and the skill writer (`gpt-6.3-astra`) drafts a skill from those
records. A draft is tested in Python on held-out TRAIN cases (about 20 positives and 20
counterexamples), plus a held-out agent test (D29), and becomes active only when a person approves it
(`python -m app.skills approve <name> <version> --by <name>`).

The investigator itself never sees TRAIN labels; only the skill writer sees the corrections.

## Data

ReconEval: Caio Theodoro, *ReconEval* v0.1.0, CC-BY-4.0,
huggingface.co/datasets/caiotheodoro/recon-eval. The demo (`data/demo/`) is built from TRAIN only;
`answer_key.csv` is for scoring and is never given to the bot or the agent.
