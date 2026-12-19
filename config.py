"""Shared application configuration. Test runs must use a separate store."""

import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
ENV = os.getenv("MYAI_ENV", "local" if os.getenv("MYAI_LOCAL") else "production")
if ENV not in {"local", "production", "test"}:
    raise RuntimeError("Unknown MYAI_ENV")
ROOT = Path(os.getenv("MYAI_DATA", BASE / "private")).resolve()
MOCK = ENV == "test"
if sys.argv and Path(sys.argv[0]).resolve().parent == BASE / "tests" and not MOCK:
    raise RuntimeError(
        "Test entry points must select an isolated data directory before importing config"
    )
if MOCK and (
    not os.getenv("MYAI_DATA") or ROOT in (BASE / "private", Path("/var/lib/myai"))
):
    raise RuntimeError("Test mode requires an isolated MYAI_DATA directory")
ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
TZ = ZoneInfo("Asia/Shanghai")
ENDPOINT = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"
PORT = 8799
VERSION = "0.9.0"
TIMEOUT = 75
MAX_TOKENS = 3500


def secret(name):
    return (ROOT / name).read_text().strip()
