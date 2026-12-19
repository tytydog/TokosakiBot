"""Single Gunicorn worker. No QQ connection unless explicitly enabled."""

import os
import threading
import time

from app import app, db, mem, prune
from config import ROOT


def maintain():
    while True:
        try:
            with app.app_context():
                prune()
                mem.archive_reports(db())
        except Exception as exc:
            app.logger.error("Maintenance failed: %s", type(exc).__name__)
        time.sleep(3600)


app.config["QQ_DISABLED"] = os.getenv("MYAI_QQ") != "1"
if not app.config["QQ_DISABLED"]:
    from integration.local_bot import start_bot

    start_bot(app, ROOT)

threading.Thread(target=maintain, daemon=True).start()
