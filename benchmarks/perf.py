"""Measure query and initial API work on deterministic synthetic SQLite fixtures."""

import argparse
import gc
import hashlib
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


def measure(fn):
    fn()
    times = []
    for _ in range(5):
        start = time.perf_counter()
        value = fn()
        times.append(1000 * (time.perf_counter() - start))
    gc.collect()
    tracemalloc.start()
    fn()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return dict(
        ms=round(statistics.median(times), 2),
        kib=round(peak / 1024),
        bytes=len(value),
        digest=hashlib.sha256(value).hexdigest()[:16],
    )


def fixture(c, n):
    import numpy as np

    rng = np.random.default_rng(731)

    def vector():
        v = rng.random(512, dtype=np.float32) - 0.5
        return (v / np.linalg.norm(v)).tobytes()

    for start in range(0, n, 25):
        sid = start // 25 + 1
        body = "一段测试。" * (10000 if sid % 10 == 1 else 40) + f"资料原文{sid}号"
        c.execute(
            "INSERT INTO sources(id,name,body,channel) VALUES(?,?,?,?)",
            (sid, f"文档{sid}", body, "网页"),
        )
        for part in range((len(body) + 299) // 300):
            c.execute("INSERT INTO vectors VALUES(?,?,?)", (sid, part, vector()))
        for i in range(start + 1, start + 26):
            c.execute(
                """INSERT INTO records(id,source,kind,title,state,day,created,updated)
            VALUES(?,?,'笔记',?,'已确认','','2026-01-01','2026-01-01')""",
                (i, sid, f"项目资料 {i}"),
            )
            c.execute("INSERT INTO record_vectors VALUES(?,?)", (i, vector()))
    c.commit()


def run(n, source):
    sys.path.insert(0, str(source))
    from app import app
    import memory as mem
    from database import connect
    import numpy as np

    with closing(connect()) as c:
        fixture(c, n)
        client = app.test_client()

        def load(path):
            r = client.get(path, headers={"Authorization": "Bearer test"})
            assert r.status_code == 200
            return r.data

        def search():
            return json.dumps(mem.search(c, "资料原文1号"), ensure_ascii=False).encode()

        def score():
            query = np.zeros(512, dtype=np.float32)
            query[0] = 1
            with (
                patch.object(mem, "available", return_value=True),
                patch.object(mem, "encode", return_value=[query]),
            ):
                return search()

        with patch.object(mem, "available", return_value=False):
            print(
                json.dumps(
                    dict(
                        n=n,
                        keyword=measure(search),
                        semantic=measure(score),
                        legacy=measure(lambda: load("/api/data")),
                        compact=measure(lambda: load("/api/data?view=compact")),
                    )
                ),
                flush=True,
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("n", type=int, choices=[500, 2500, 5000, 10000])
    p.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(MYAI_ENV="test", MYAI_DATA=tmp)
        Path(tmp, "web.key").write_text("test")
        run(args.n, args.source.resolve())
