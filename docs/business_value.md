# Business value (one page)

All figures come from this repo's runs: the official results in D28 (commit `b18c2b1`), the demo
recording in D31, and, where marked, the D29 **follow-up check after seeing EVAL** (indicative only).
Volumes and per-action times are **assumptions** and are labelled as such. Costs are estimated from
token counts at list prices.

## 1. Hours saved per month (bot actions x time per action)

The bot does **8 browser actions per item** (3 reads of the row, 4 to search the amount and read the
count, 1 to set the status) plus 7 per run (login, navigation): 111 actions for the 13 demo items, in 3 seconds.

| Assumption: seconds per manual action | 1,000 items/month | 5,000 items/month | 20,000 items/month |
|---|---|---|---|
| 3 s | 6.7 h | 33 h | 133 h |
| **5 s** | **11 h** | **56 h** | **222 h** |
| 10 s | 22 h | 111 h | 444 h |

Hours = items x 8 actions x seconds / 3,600. These hours come from the RPA step, which the original bot
already automated. The agent's own saving is the investigation a person would otherwise do on each item:
the queries, the arithmetic, and the written reason with cited rows. That time was **not measured**, so no
figure is claimed for it.

## 2. Escalated vs not escalated (current routing: D34 field-feature score, cut-off 0.8689, skill v3)

Every item still waits for a person's approval. "Escalated" means Python flags it as needing a person's
judgement; "not escalated" means a person can usually approve the suggestion quickly.

| Population | Not escalated | Escalated |
|---|---|---|
| ReconEval EVAL mix (follow-up D34, skill v2 + D34 score) | **73.7%**, of which 96.8% right | **26.3%**: 12.6% by policy (AMOUNT_MISMATCH), 11.6% below the score cut-off, 2.1% skill conflict or no valid answer |
| Same, under the earlier D29 routing (cut-off 0.8438) | 5.5% | 94.5% |
| Demo, 13 items (D31 recording, re-routed with D34) | 12 of 13 | 1 of 13: L-005 by policy |

What changed: under D29 every 2-query short check (76% of EVAL items are bot-Verified) went to a person.
The D34 score instead checks the answer against the fields (date, payee, bank code, reference, currency,
amount); a short check that agrees with them is let through. The 90% target was chosen because 95% did not
hold in TRAIN cross-validation (D34). These EVAL numbers are a follow-up check after EVAL was seen, not
official results. **Known gap:** value-date mismatches with the same date in both rows look clean to every
check; they are the wrong answers that get through.

## 3. Cost per 1,000 items

| Configuration | Model cost per 1,000 items |
|---|---|
| Agent + skill (official D28, EVAL mix) | **$12.19** [11.90, 12.57] |
| Agent, no skill (official D28) | $15.28 |
| Agent + skill v3 (demo recording, 13 items with decoy rows) | $15.58 |
| Rules-only bot | $0 model cost |

With the skill, cost per item was about 20% lower. Not included: the reviewer's time, hosting, and the bot's infrastructure.

## 4. Risk reduction: high-severity misses the agent catches and the bot does not

"High-severity" = ReconEval types with weight >= 0.9 (amount, FX, beneficiary, counterparty mismatch).
Rates per 1,000 items at the EVAL mix (official D28 unless marked):

- The bot **misses 99 per 1,000**: every beneficiary and counterparty mismatch, because their amounts match
  and the bot only compares amounts. It catches all amount and FX mismatches, and so does the agent (14/14 each).
- The agent with skill **catches 53 of those 99**, all beneficiary mismatches (14/14). It still misses the
  counterparty mismatches (0/14 with skill v2; 5/14 with no skill).
- Skill v3 (follow-up, indicative): counterparty flagged **9 of 13**. If that held, about **85 of the 99**
  would be caught.
- Under current routing (D34), a counterparty or beneficiary mismatch the agent calls MATCH disagrees with the
  fields (payee or bank code), so it goes to a person: 0 of 28 such EVAL cases were wrongly left unescalated
  (follow-up). The person still sees the agent's suggestion, and a wrong "MATCH" suggestion can mislead them.

## 5. What production would need

- **Data:** live bank-statement and ERP feeds instead of CSV files; the same read-only snapshot per item.
- **People:** reviewer login and roles (the reviewer name is typed today, D18), and real corrections in place
  of the simulated TRAIN reviewer used to learn skills.
- **Routing:** a bigger Verified query budget, then recalibration on fresh labelled cases (future work, D30).
  The routing score already compares the description's bank code with the account (D34); the investigator's
  explanations and the judge do not yet (the D32 blind spot, README roadmap item 3).
- **Quality control:** sampled human QA, since the explanation judge agrees with a person only 50% of the
  time (D32); repeated runs to measure run-to-run noise; monitoring of the score distribution, escalation
  rate, and cost per item.
- **Operations:** secrets in a vault, provider data terms (requests already use `store=False`), retries and
  rate limits, an exportable audit log, and a policy table owned by finance (thresholds, approval limits).
