# Bank Recon Agent: "RPA bot to AI agent"

Interview take-home. Based on
[robocorp/example-quarter-close-challenge](https://github.com/robocorp/example-quarter-close-challenge),
where a rule-based Robot Framework bot logs in to a bank website, searches each company
transaction by exact amount, and marks it **Verified** or **Unverified**.

This version adds an AI agent that investigates each **Unverified** item and suggests a fix
with a reason and a confidence score. A human approves or rejects every suggestion.

Flow: `bot (exact match) -> Unverified items -> agent (suggestion) -> human review -> final status`

## Layout

```
app/
  bank/       mock of the 2 pages the bot drives: /review-transactions + "Arcadia Bank (mock)" (Flask)
  review/     human review screen for agent suggestions (Flask), not the /review-transactions page
              pages: /review (queue), /item/<id> (approve/reject), /audit (log)
  demo/       guided 5-step home page at / (replay a saved run or run live)
  agent/      investigator agent (OpenAI Responses API, SQL snapshot per item)
  stage_d/    Stage D evaluation: calibration (TRAIN), EVAL scoring, bot baseline, judge
  skills/     Stage C: learn skills from simulated-reviewer corrections (TRAIN)
  db.py       append-only SQLite audit log (stdlib sqlite3)
bot/          Robot Framework bot (reconcile.robot + README)
data/         seed data; data/saved_run/ = a real run replayed by the home page; data/raw/ is git-ignored
tests/        pytest tests
skills/       versioned skills (<name>/v<N>.json: draft|tested|active|rejected)
output/       bot logs/screenshots (git-ignored)
```

## How to run

One command (after `make setup` and filling in `.env`):

```bash
make setup   # .venv + packages + the bot's browser; creates .env from .env.example if missing
make demo    # guided: reset -> bank + review apps -> opens the 5-step home page (Replay saved run by default)
make demo-auto  # same, plus runs the bot (headed) and the agent here and prints a summary
make stop    # stop the apps started by make demo
make test    # pytest
```
`make demo` resets output/ (bot results, agent results, review decisions). `HEADLESS=true` hides the
bot's browser, `NO_OPEN=1` skips opening the review screen. `AGENT_MODEL` in `.env` picks the model.

Step by step:

```bash
/opt/homebrew/bin/python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
rfbrowser init            # one-time, needs Node.js
cp .env.example .env      # then fill in values

pytest                    # run tests

python data/build_demo.py # rebuild data/demo/ from ReconEval train (needs data/raw/, see below)
python data/check_rule.py # old bot's amount-only rule vs the answer key
python data/learn_policy.py # resolution policy table from TRAIN -> app/agent/resolution_policy.json (D22)

python -m app.bank        # mock site on http://127.0.0.1:5001 (needs BANK_USER/BANK_PASSWORD in .env)
python -m app.bank reset  # clean state: deletes output/bot_results.json
robot --outputdir output bot/reconcile.robot   # the rule-based bot (site must be running);
                                               # HEADLESS=false to watch, BASE_URL=... for another server

python -m app.agent.run [--model gpt-6.2-sol] [--limit N] [--only L-004] [--no-skills] [--cap USD]
                          # investigator on every item (needs OPENAI_API_KEY in .env and
                          # output/bot_results.json); writes output/agent_results.json + agent_trace.jsonl
python -m app.agent.report [--scratchpad L-004] [--compare A.json B.json ...]
                          # scoring step: the only agent step that reads answer_key.csv

python -m app.skills draft reference-convention [--reuse-corrections]   # Stage C: TRAIN cases ->
                          # investigator -> simulated reviewer -> skill writer -> held-out tests
python -m app.skills show reference-convention     # newest version, SQL, and test results
python -m app.skills retest reference-convention N        # held-out Python tests, no model calls
python -m app.skills agent-test reference-convention N [--cap 0.25]  # D29: skill must not suppress flags
python -m app.skills approve|reject reference-convention N --by NAME [--reason ...]   # user only
python -m app.stage_d calibrate|eval|bot|judge|report|calibrate-score|rerun|routing [--cap 6]   # Stage D (D28): TRAIN calibration,
                          # EVAL with/without skills, rules-only bot, blinded judge; results in data/stage_d/
                          # routing (D34): fit the field-feature routing score on saved TRAIN runs, no model calls
                          # citations (D35): re-check saved runs' cited rows with the strict table-row rule
python -m app.agent.run --rescore data/saved_run/agent_results.json   # redo Python routing only (D34)
ROUTING_SCORE=d29 ...     # fallback to the old D29 routing score (default d34, app/agent/routing_score.json)
python -m app.review import  # bot results + agent suggestions -> output/audit.db (safe to rerun)
python -m app.review         # home page (/), review queue (/review), audit log (/audit) on :5002
```

Mock site pages: `/review-transactions` (company ledger, statuses), `/login`, `/accounts`,
`/accounts/<name>`, `/health`. Data paths can be changed with env vars `LEDGER_CSV`, `BANK_CSV`,
`RESULTS_PATH`, and the port with `BANK_PORT`.

`data/raw/` (git-ignored) holds the ReconEval download:
`load_dataset("caiotheodoro/recon-eval", cache_dir="data/raw/hf_cache").save_to_disk("data/raw/recon-eval")`.

## Rules

- Never hardcode secrets. Read them from `.env` / environment variables.
- Keep code small and readable. It must be explainable line by line.
- Do arithmetic in Python, never in the LLM.
- Agent output is only a suggestion; nothing is final without a human.
- The bot and the agent read only `ledger.csv` and `bank.csv`. Never give them `answer_key.csv`
  or anything under `data/raw/`; those are for evaluation only.

See `DECISIONS.md` for why each tool was chosen.
