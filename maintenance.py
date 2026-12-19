"""Coalesce old-record review and preference learning outside the reply path."""

import threading
from flask import current_app, g
from config import MOCK
from database import setting
from auto_review import reassess
from personality import current

_idle = threading.Event()
_idle.set()
_lock = threading.Lock()


def after_chat(error):
    pid = g.pop("maintenance_persona", None)
    if error or not pid:
        return
    with _lock:
        if not _idle.is_set():
            return
        _idle.clear()
        app = current_app._get_current_object()
        # Isolated test stores can be removed as soon as the response returns.
        if not app.config.get("BACKGROUND_REVIEW", not MOCK):
            _run(app, pid)
            return
        try:
            threading.Thread(
                target=_run, args=(app, pid), daemon=True, name="memory-review"
            ).start()
        except RuntimeError:
            _idle.set()
            app.logger.warning("Could not start memory review")


def _run(app, pid):
    try:
        with app.app_context():
            from cognition import learn_patterns

            if setting("auto") == "no" or setting("retention") == "0":
                return
            reassess()
            if current()["persona"] == pid:
                learn_patterns()
    except Exception as exc:
        app.logger.warning("Background review failed: %s", type(exc).__name__)
    finally:
        _idle.set()
