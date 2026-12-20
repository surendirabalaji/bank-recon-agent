# The quarter-close bot (`bot/reconcile.robot`)

A port of [`tasks.robot`](https://github.com/robocorp/example-quarter-close-challenge/blob/master/tasks.robot)
from robocorp/example-quarter-close-challenge to our local mock site (`app/bank`). It is the
**rule-based "before" picture**: it checks only whether each amount appears exactly once in the bank.

## Run it

```bash
python -m app.bank                                   # terminal 1: the mock site (port 5001)
robot --outputdir output bot/reconcile.robot         # terminal 2: headless
HEADLESS=false robot --outputdir output bot/reconcile.robot   # watch it in a browser window
BASE_URL=http://127.0.0.1:5003 robot --outputdir output bot/reconcile.robot   # another server (5002 is the review screen)
```

Needs `BANK_USER` and `BANK_PASSWORD` in `.env`. Outputs in `output/`:

| File | Written by | Contents |
|---|---|---|
| `bot_results.json` | the site, when the bot submits | `[{n, ledger_id, account, amount, status}]` |
| `bot_metrics.json` | the bot | `{actions, runtime_seconds}` |
| `quarter_close_result.png` | the bot | screenshot of the summary modal |
| `log.html`, `report.html`, `output.xml` | Robot Framework | step-by-step run log |

## What each keyword does (plain English)

- **Complete the Quarter Close challenge** (the task): runs the steps below in order, then logs the totals.
- **Load credentials from .env**: reads `.env` into the environment and stops early if the bank login
  is missing. It logs only True/False, never the values.
- **Open the transaction review website**: starts Chromium (headless unless `HEADLESS=false`) and
  opens the company's transaction list.
- **Get transactions**: finds every `transaction{N}` block and reads its id, account and amount
  into a list.
- **Open the bank web application**: clicks the bank link, which opens a new tab, and switches to it.
- **Log in to the bank web application**: types the username and password with `Fill Secret`, which
  keeps them out of the logs, then clicks "Login".
- **Match transactions**: for each transaction, opens its account and searches for it, then stores
  the status.
- **Open the account page**: clicks the link whose text is the account name.
- **Search transaction and return status**: types the amount into the search box and reads the count
  line. Exactly `Showing 1 to 1 of 1 entries` means **Verified**. Anything else (0 hits, or 2 or more)
  means **Unverified**.
- **Save transaction statuses**: goes back to the first tab, picks Verified or Unverified in each
  row's dropdown, and clicks Submit.
- **Take a screenshot of the result**: waits for the summary popup and saves a picture of it.
- **Count action**: adds 1 to the action counter.
- **Log the run summary**: logs total actions and runtime, and writes `bot_metrics.json`.

**Action counter rule:** +1 for every Browser keyword that clicks, types, selects, or reads the page
(waits count as reads). Opening pages, switching tabs and the screenshot are not counted.
For N transactions: `1 + 3N` (read list) `+ 1` (bank link) `+ 3` (login) `+ 4N` (search) `+ N` (select)
`+ 1` (submit) `+ 1` (wait for modal) = **8N + 7**. With the 13 demo rows that's 111.

## Original -> ours

| Original keyword | Our keyword | What changed and why |
|---|---|---|
| Settings: `RPA.Browser.Playwright`, `RPA.Robocorp.Vault` | `Browser`, `OperatingSystem`, `.env` | Uses plain robotframework-browser, not Robocorp's RPA.* libraries. Robocorp Vault isn't available locally; secrets come from `.env`. |
| *(none)* | Load credentials from .env | New. Fails fast with a clear message if credentials are missing. |
| Open the transaction review website | same name | The original opened the real Automation Anywhere page with a spoofed `userAgent`. Ours opens `${BASE_URL}/review-transactions`, and `HEADLESS` is configurable. |
| Accept cookies | *(removed)* | The mock site has no cookie banner. |
| Get transactions | same name | Same selectors (`div[id^="transaction"]`, `PaymentAccount`, `PaymentAmount`). Adds action counting. |
| Open the bank web application | same name | Unchanged: clicks `a.btn-peters`, switches to the new tab. |
| Log in to the bank web application | same name | `Get Secret arcadiaBank` (vault) is replaced by `Fill Secret` with `%BANK_USER` / `%BANK_PASSWORD` (env vars), so values are never logged. |
| Match transactions | same name | Unchanged. |
| Open the account page | same name | Unchanged. The mock site shows account links on every bank page, as the real app does, so this click works from any account. |
| Search transaction and return status | same name | Same rule. The original waited up to 1.5 s for "1 of 1" and treated a timeout as Unverified. Ours reads the count line once and compares exactly: the mock's filter updates as soon as typing ends, so this avoids a 1.5 s wait and a failure screenshot for every Unverified row. |
| Save transaction statuses | same name | `Click ... force=True` became a plain `Click`. Browser 21 moved `force` to `Click With Options`, and our button isn't covered by anything, so we keep Playwright's "is it clickable" checks. |
| Take a screenshot of the result | same name | `Sleep 1 second` became "wait until the modal is visible", which is faster and not timing-dependent. The file goes to `output/`. |
| *(none)* | Count action, Log the run summary | New: action counter and runtime, written to `output/bot_metrics.json`. |

## What this bot can't see

It only checks amounts. On the demo data it marks **L-004 (DUPLICATE)** and **L-006
(VALUE_DATE_MISMATCH)** as Verified even though both are exceptions ("confidently wrong"; see
DECISIONS.md D8), and it can't tell a fee, split, or FX difference from a real mismatch. That gap is
what the AI agent is for.
