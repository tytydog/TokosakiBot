"""Keep seven verified daily snapshots, including SQLite WAL changes."""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile


def verified_snapshot(src, target):
    """Publish only a completed, verified SQLite backup (including WAL pages)."""
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, suffix=".partial", delete=False) as f:
        temp = Path(f.name)
    try:
        with closing(sqlite3.connect(temp)) as dst:
            src.backup(dst, pages=256)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("Backup verification failed")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def daily():
    folder = Path("/var/backups/myai")
    target = folder / f"myai-{date.today()}.sqlite3"
    with closing(
        sqlite3.connect("file:/var/lib/myai/personal.sqlite3?mode=ro", uri=True)
    ) as src:
        verified_snapshot(src, target)
    for old in sorted(folder.glob("myai-????-??-??.sqlite3"))[:-7]:
        old.unlink()


if __name__ == "__main__":
    daily()
