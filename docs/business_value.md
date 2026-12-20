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

## 2. Auto-resolved vs sent to a person (current routing: score threshold 0.8438, skill v3)

| Population | Auto-resolved | Sent to a person |
|---|---|---|
| ReconEval EVAL mix (follow-up D29, skill v2 + score routing) | **5.5%** [3.7, 7.2] | **94.5%**: 81.9% unsure + 12.6% by policy (AMOUNT_MISMATCH) |
| Demo, 13 items (D31, skill v3) | 7 of 13 | 6 of 13: 5 short checks + 1 policy |

Why so few: 76% of EVAL items are bot-Verified and get a 2-query short check, and every short check goes to
a person (accepted for now, D30). The auto-resolved slice was right **81% [57, 100]** of the time
(follow-up), below the 95% target. **Today the agent prepares each case for a person; it does not yet take
items off their desk.**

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
- Under current routing, every bot-Verified item also goes to a person, so none of these is auto-cleared.
  But the person sees the agent's suggestion, and a wrong "MATCH" suggestion can mislead them.

## 5. What production would need

- **Data:** live bank-statement and ERP feeds instead of CSV files; the same read-only snapshot per item.
- **People:** reviewer login and roles (the reviewer name is typed today, D18), and real corrections in place
  of the simulated TRAIN reviewer used to learn skills.
- **Routing:** a bigger Verified query budget, then recalibration on fresh labelled cases (future work, D30),
  and a check that compares the description's bank code with the account (the D32 blind spot).
- **Quality control:** sampled human QA, since the explanation judge agrees with a person only 50% of the
  time (D32); repeated runs to measure run-to-run noise; monitoring of the score distribution, escalation
  rate, and cost per item.
- **Operations:** secrets in a vault, provider data terms (requests already use `store=False`), retries and
  rate limits, an exportable audit log, and a policy table owned by finance (thresholds, approval limits).
