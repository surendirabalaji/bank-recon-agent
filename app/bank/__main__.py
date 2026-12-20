"""Run the mock site, or reset it.

  python -m app.bank          start on http://127.0.0.1:5001 (BANK_PORT to change)
  python -m app.bank reset    delete output/bot_results.json (clean state)
"""

import os
import sys

from app.bank import create_app, reset_state

app = create_app()

if sys.argv[1:] == ["reset"]:
    print(reset_state(app))
else:
    app.run(host="127.0.0.1", port=int(os.environ.get("BANK_PORT", "5001")))
