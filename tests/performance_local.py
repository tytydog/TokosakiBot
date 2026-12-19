"""No credentials or live transport. Replay B1–B4 and verify B5 invariants."""

import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base))
from benchmarks.roles import MODES
from benchmarks.score import evaluate, summarize

jobs = [
    json.loads(line)
    for line in subprocess.check_output(
        [sys.executable, str(base / "benchmarks/roles.py")]
    ).splitlines()
]
assert len(jobs) == 84
probes = [t for t in jobs if t["case"] == "连续核对"]
assert len(probes) == 12
assert Counter(t["turn"] for t in probes) == {1: 3, 10: 3, 30: 3, 100: 3}
paired = [t for t in jobs if t not in probes]
assert Counter(t["mode"] for t in paired) == {m: 12 for m in MODES}
for a, b in zip(paired[:36], reversed(paired[36:])):
    assert a["body"] == b["body"] and a["sample"] != b["sample"]
    assert a["body"]["thinking"] == {"type": "disabled"}
    messages = a["body"]["messages"]
    if a["mode"] in ("native", "native_demo", "mixed"):
        assert len(messages) > 2 and "recent" not in json.loads(messages[-1]["content"])
    else:
        assert len(messages) == 2 and "recent" in json.loads(messages[-1]["content"])
    if a["mode"] == "fixed":
        assert messages[0]["content"].index("memories") < messages[0]["content"].index(
            "北京时间"
        )
    assert not any(secret in str(messages) for secret in ("旧人格绝密", "隔离标记"))


def replay(text):
    return evaluate(
        probes[0], dict(chunks=[[30, text]], done=True, finish="stop", usage={}, ms=40)
    )


blank = replay("  ")
wrong = replay(
    json.dumps(dict(answer="我是紫鲸，已经设好提醒", sources=[99], memories=[]))
)
assert not blank["usable"] and blank["flags"] == ["纯空白响应"]
assert {"历史污染", "身份", "关系", "来源异常", "虚假执行", "预约"} <= set(
    wrong["flags"]
)
assert summarize([blank, wrong])["usable"] == 1

with tempfile.TemporaryDirectory() as root:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=root)
    Path(root, "web.key").write_text("test")
    from app import app
    import memory as mem
    from database import connect

    auth = {"Authorization": "Bearer test"}
    client = app.test_client()

    def get(url):
        response = client.get("/api/" + url, headers=auth)
        assert response.status_code == 200
        return response.json

    assert client.get("/api/records").status_code == 403
    assert client.get("/api/reports").status_code == 403
    assert client.get("/api/records?offset=-1", headers=auth).status_code == 400
    with closing(connect()) as c, c:
        for sid, body in enumerate(
            ["段落" * 25000 + "尾部标记Ä", "第二份原件", "不应检索的文字", "短语"], 1
        ):
            c.execute(
                "INSERT INTO sources(id,name,channel,body) VALUES(?,?,'网页',?)",
                (sid, "文字记录" if sid == 3 else "文档", body),
            )
        for i in range(1, 166):
            c.execute(
                """INSERT INTO records(id,source,kind,title,day,state,created,updated)
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    i,
                    1 if i <= 161 else min(4, i - 160),
                    "偏好" if i == 163 else "目标" if i == 165 else "笔记",
                    "同一标题" if i in (1, 162) else f"标题{i}",
                    "",
                    "待确认" if i == 160 else "已失效" if i == 158 else "已确认",
                    mem.now(),
                    mem.now(),
                ),
            )
        c.execute("INSERT INTO memory_priority VALUES(1,3)")
        c.commit()
        with patch.object(mem, "available", return_value=False):
            rows = mem.search(c, "尾部标记")
            assert len(rows) == 18 and "尾部标记" in rows[0]["excerpt"]
            assert rows[0]["id"] == 1 and rows[0]["importance"] == 3
            assert all(r["state"] != "已失效" for r in rows)
            assert mem.search(c, "ä")[0]["id"] == 1
            assert not mem.search(c, "不应检索")
            assert mem.search(c, "不应检索", review=True)[0]["id"] == 163
            assert mem.search(c, "同一标题", limit=1)[0]["sources"] == [1, 2]
            assert len(mem.search(c, "同一标题", review=True, limit=2)) == 2
        try:
            import numpy as np
        except ImportError:
            pass
        else:
            vec = np.array([0, 1], dtype=np.float32)
            c.execute("INSERT INTO vectors VALUES(?,?,?)", (1, 1, vec.tobytes()))
            c.executemany(
                "INSERT INTO record_vectors VALUES(?,?)",
                [(i, vec.tobytes()) for i in range(1, 162)],
            )
            with (
                patch.object(mem, "available", return_value=True),
                patch.object(mem, "encode", return_value=[vec]) as encode,
            ):
                hit = mem.search(c, "xyz")
                assert hit[0]["id"] == 1 and "语义相近" in hit[0]["reason"]
                encode.assert_called_once()
    with patch.object(mem, "summaries", side_effect=AssertionError("eager reports")):
        summary = get("data?view=compact")
        assert [r["id"] for r in summary["records"]] == [165]
        assert summary["counts"] == dict(confirmed=163, pending=1, active_pending=1)
        assert len(get("data?view=library")["records"]) == 165
        assert len(get("source/1")["records"]) == 161
    assert get("reports")["reports"] == get("data")["reports"]
    ids = []
    for offset in (0, 80, 160):
        page = get(f"records?offset={offset}")
        assert page["more"] == (offset < 160)
        ids.extend(r["id"] for r in page["items"])
    assert ids == list(range(165, 0, -1))
    assert [r["id"] for r in get("records?view=我的画像")["items"]] == [165, 163]
    assert get("records?view=已失效")["items"][0]["id"] == 158
    assert get("records?view=待确认")["items"][0]["id"] == 160
    assert get("records?view=时间线")["items"][0]["id"] == 165
    assert client.post("/api/forget/1", headers=auth, json={}).status_code == 200
    with closing(connect()) as c:
        assert not mem.search(c, "尾部标记")
        assert mem.search(c, "同一标题")[0]["sources"] == [2]
        assert not c.execute("select 1 from vectors where source=1").fetchone()
print(
    "PASS B1-B5 paired fixtures, drift probes, API paging, lazy reports, vector batches, provenance and deletion"
)
