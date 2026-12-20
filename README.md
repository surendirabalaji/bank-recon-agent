# Bank Recon Agent: from RPA bot to AI agent

A rule-based Robot Framework bot (from
[robocorp/example-quarter-close-challenge](https://github.com/robocorp/example-quarter-close-challenge))
marks each company transaction **Verified** or **Unverified** by searching its exact amount in the
bank. An AI investigator then reviews **every** item, and a human approves or rejects each suggestion.

```
bot (exact amount) -> investigator (SQL over a per-item snapshot) -> Python validation + policy -> human review
```

## Quick start

```bash
make setup        # Python 3.12 + Node.js needed; creates .venv and .env
# fill in OPENAI_API_KEY, BANK_USER, BANK_PASSWORD (and optionally AGENT_MODEL) in .env
make demo         # opens the guided home page at http://127.0.0.1:5002 (no API key needed to replay)
make stop
```

All commands are in `CLAUDE.md`; the reasons behind each choice are in `DECISIONS.md`.

## Stages

| Stage | What | Run |
|---|---|---|
| A | Investigator: one read-only SQL tool, Python-checked evidence and arithmetic | `python -m app.agent.run`, `python -m app.agent.report` |
| B | Review screen + append-only audit log | `python -m app.review import`, `python -m app.review` |
| C | Skills learned from reviewer corrections | `python -m app.skills draft reference-convention` |
| D | Calibration (TRAIN) and evaluation (EVAL), see D28 | `python -m app.stage_d calibrate`, then `eval`, `bot`, `judge`, `report` |

## Where the Stage C corrections come from

Stage C learns from reviewer corrections. **The reviewer is simulated: its answers come from the
ReconEval TRAIN answer key, not from a person.** The pipeline runs the investigator on TRAIN cases
(never the demo items, never the eval split), the simulated reviewer marks each answer right or
wrong using the TRAIN label, and the skill writer (`gpt-6.3-astra`) drafts a skill from those
records. A draft is tested in Python on held-out TRAIN cases (about 20 positives and 20
counterexamples) and becomes active only when a person approves it
(`python -m app.skills approve <name> <version> --by <name>`).

The investigator itself never sees TRAIN labels; only the skill writer sees the corrections.

## Data

ReconEval: Caio Theodoro, *ReconEval* v0.1.0, CC-BY-4.0,
huggingface.co/datasets/caiotheodoro/recon-eval. The demo (`data/demo/`) is built from TRAIN only;
`answer_key.csv` is for scoring and is never given to the bot or the agent.
