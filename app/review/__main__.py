"""Run the review screen, or import results into the audit log.

  python -m app.review           start on http://127.0.0.1:5002 (REVIEW_PORT to change)
  python -m app.review import    add output/bot_results.json + output/agent_results.json
                                 to the audit log (output/audit.db); safe to run twice
"""

import os
import sys

from app import db
from app.review import create_app, import_results

app = create_app()

if sys.argv[1:] == ["import"]:
    conn = db.connect(app.config["REVIEW_DB"])
    added = import_results(conn, app.config["BOT_RESULTS"], app.config["AGENT_RESULTS"])
    print(f"Added {added} events to {app.config['REVIEW_DB']}")
else:
    app.run(host="127.0.0.1", port=int(os.environ.get("REVIEW_PORT", "5002")))
