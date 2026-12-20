#!/usr/bin/env bash
# One-command demo: RPA bot -> AI investigator -> human review screen.
#
#   ./run_demo.sh        (or: make demo)      stop the apps afterwards with: make stop
#
# Steps: check .env -> reset demo data -> start bank + review apps -> wait for /health ->
# run the Robot bot (headed) -> run the agent (AGENT_MODEL from .env) -> import into the review
# screen -> print a summary -> open the review screen.
# Options: HEADLESS=true hides the bot's browser; NO_OPEN=1 skips opening the review screen.
# Warning: the reset deletes earlier bot results, agent results, and review decisions in output/.
set -euo pipefail
cd "$(dirname "$0")"

PY=.venv/bin/python
BANK_URL="http://127.0.0.1:${BANK_PORT:-5001}"
REVIEW_URL="http://127.0.0.1:${REVIEW_PORT:-5002}"
PIDS=output/demo.pids

step() { printf '\n== %s\n' "$1"; }
fail() { printf 'ERROR: %s\n' "$1" >&2; exit 1; }

# Value of KEY from the environment, else from .env (never printed).
env_value() {
  local v="${!1:-}"
  [ -n "$v" ] || v="$(grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true)"
  printf '%s' "$v"
}

wait_for() {  # url, log file
  for _ in $(seq 1 30); do
    curl -sf "$1/health" >/dev/null 2>&1 && return 0
    sleep 1
  done
  tail -20 "$2" >&2
  fail "$1 did not answer /health within 30 s (log above: $2)"
}

step "1/8 Check setup"
[ -x "$PY" ] || fail "no .venv found. Run: make setup"
[ -f .env ] || fail "no .env found. Run: cp .env.example .env, then fill it in"
missing=()
for key in OPENAI_API_KEY BANK_USER BANK_PASSWORD; do
  [ -n "$(env_value "$key")" ] || missing+=("$key")
done
if [ ${#missing[@]} -gt 0 ]; then
  for key in "${missing[@]}"; do
    case "$key" in
      OPENAI_API_KEY) echo "Missing API key: OPENAI_API_KEY (the agent uses the OpenAI API). Add it to .env." >&2 ;;
      *) echo "Missing: $key (the bot logs in to the mock bank with it). Add it to .env." >&2 ;;
    esac
  done
  exit 1
fi
AGENT_MODEL="$(env_value AGENT_MODEL)"
echo "Agent model: ${AGENT_MODEL:-gpt-6.2-sol (default; AGENT_MODEL not set)}"
for url in "$BANK_URL" "$REVIEW_URL"; do
  ! curl -sf "$url/health" >/dev/null 2>&1 || fail "something is already running at $url. Run: make stop"
done

step "2/8 Reset demo data"
"$PY" -m app.bank reset
rm -f output/agent_results.json output/agent_trace.jsonl output/audit.db
rm -rf output/snapshots
mkdir -p output

step "3/8 Start the bank and review apps"
: > "$PIDS"
nohup "$PY" -m app.bank > output/bank.log 2>&1 &
echo $! >> "$PIDS"
nohup "$PY" -m app.review > output/review.log 2>&1 &
echo $! >> "$PIDS"
wait_for "$BANK_URL" output/bank.log
wait_for "$REVIEW_URL" output/review.log
echo "Bank: $BANK_URL   Review: $REVIEW_URL"

[ "${HEADLESS:-false}" = "true" ] && MODE=headless || MODE=headed
step "4/8 Run the RPA bot (Robot Framework, $MODE)"
HEADLESS="${HEADLESS:-false}" BASE_URL="$BANK_URL" .venv/bin/robot --outputdir output bot/reconcile.robot

step "5/8 Run the AI investigator on every item"
"$PY" -m app.agent.run

step "6/8 Load results into the review screen"
"$PY" -m app.review import

step "7/8 Summary"
"$PY" - <<'EOF'
import json
from collections import Counter

bot = json.load(open("output/bot_results.json"))
agent = json.load(open("output/agent_results.json"))
status = Counter(r["status"] for r in bot)
answers = [r["answer"] for r in agent]
escalated = [(r["ledger_id"], r["answer"]["escalation_reason"]) for r in agent
             if r["answer"]["resolution"] == "escalate"]
cost = sum(c["cost_usd"] for r in agent for c in r["calls"])
print(f"Bot:   {status['Verified']} Verified, {status['Unverified']} Unverified (of {len(bot)})")
print(f"Agent: {len(answers)} suggestions: {sum(a['verdict'] == 'MATCH' for a in answers)} MATCH, "
      f"{sum(a['verdict'] == 'EXCEPTION' for a in answers)} EXCEPTION; "
      f"{len(escalated)} escalated {escalated or ''}; est. ${cost:.2f}")
print("Changed by the agent vs. the bot: " + ", ".join(
    f"{r['ledger_id']} ({r['rpa_status']} -> {r['answer']['exception_type'] or 'MATCH'})"
    for r in agent if (r["rpa_status"] == "Verified") != (r["answer"]["verdict"] == "MATCH")))
print("Every suggestion is pending a human decision on the review screen.")
EOF

step "8/8 Open the review screen"
if [ -z "${NO_OPEN:-}" ]; then
  if command -v open >/dev/null; then open "$REVIEW_URL"
  elif command -v xdg-open >/dev/null; then xdg-open "$REVIEW_URL"
  else echo "Open $REVIEW_URL in a browser"; fi
fi
echo "Review screen: $REVIEW_URL   (stop the apps with: make stop)"
