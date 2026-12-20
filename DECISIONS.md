# Decisions

Each entry: what was decided, and why. Add new ones at the bottom.

## D1: Layout: one `app/` package

`app/bank`, `app/review`, `app/agent`, `app/db.py`, plus `robot/`, `data/`, `tests/`.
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

<!-- D6 and later go below -->
