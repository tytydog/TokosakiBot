"""Regression coverage for local memory using disposable data."""

import os
import sys
import tempfile
from pathlib import Path
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

with tempfile.TemporaryDirectory() as tmp:
    os.environ["MYAI_DATA"] = tmp
    os.environ.pop("DEEPSEEK_API_KEY", None)
    Path(tmp, "web.key").write_text("test")
    from app import app, connect, mem

    app.testing = True
    client = app.test_client()
    headers = {"Authorization": "Bearer test"}

    def post(path, **obj):
        return client.post("/api/" + path, json=obj, headers=headers)

    def snapshot():
        return client.get("/api/data", headers=headers).get_json()

    def add(title, **extra):
        assert post("memory", title=title, kind="个人信息", **extra).status_code == 200
        return snapshot()["records"][0]

    first = add("我住杭州", topic="居住城市")
    second = add("我搬到上海", topic="居住城市")
    assert second["state"] == "待确认"
    second["state"] = "已确认"
    assert post("record/2", **second).status_code == 409
    assert post("record/2", **second, replace=True).status_code == 200
    assert post("record/2", **second).status_code == 409
    assert not post("search", query="我住杭州").get_json()["items"] or all(
        r["id"] != 1 for r in post("search", query="我住杭州").get_json()["items"]
    )
    assert (
        post("search", query="我住杭州", history=True).get_json()["items"][0]["id"] == 1
    )
    post("chat", text="上海", mode="temporary")
    assert not snapshot()["turns"]
    post("chat", text="上海", mode="ask")
    assert len(snapshot()["turns"]) == 1
    post("settings", blocked="禁记测试", auto=True, retention=30)
    assert post("memory", kind="笔记", title="禁记测试").status_code == 400
    post("forget/1")
    with closing(connect()) as c:
        assert not c.execute("SELECT 1 FROM fulltext WHERE rowid=1").fetchone()
        assert not c.execute("SELECT 1 FROM vectors WHERE source=1").fetchone()
        assert not c.execute("SELECT 1 FROM turns").fetchone()
    post("memory", kind="目标", title="学会基础日语", tags="日语")
    post("memory", kind="任务", title="学习五十音", tags="日语", day=mem.today())
    task = snapshot()["records"][0]
    task["state"] = "已完成"
    assert post("record/" + str(task["id"]), **task).status_code == 200
    assert "1/1" in snapshot()["reports"][0]
    if mem.available():
        add("我不吃辣椒，饮食清淡")
        assert any(
            "辣椒" in r["title"]
            for r in post("search", query="晚饭吃什么好").get_json()["items"]
        )
    print("PASS temporal replacement, privacy, deletion, reports, semantic retrieval")
