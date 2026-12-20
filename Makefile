# Shortcuts. See CLAUDE.md for every command and DECISIONS.md for why.
PYTHON ?= python3.12
PIDS := output/demo.pids

.PHONY: setup demo stop test

setup:  ## create .venv, install packages, install the bot's browser, create .env if missing
	$(PYTHON) -m venv .venv
	.venv/bin/pip install -q -r requirements.txt
	.venv/bin/rfbrowser init
	@[ -f .env ] || { cp .env.example .env; echo "Created .env: fill in OPENAI_API_KEY, BANK_USER, BANK_PASSWORD"; }

demo:  ## reset -> apps -> bot -> agent -> summary -> review screen
	./run_demo.sh

stop:  ## stop the apps started by make demo
	@if [ -f $(PIDS) ]; then \
	  while read -r pid; do kill "$$pid" 2>/dev/null && echo "stopped $$pid" || true; done < $(PIDS); \
	  rm -f $(PIDS); \
	else echo "nothing to stop ($(PIDS) not found)"; fi

test:  ## run the test suite
	.venv/bin/python -m pytest -q
