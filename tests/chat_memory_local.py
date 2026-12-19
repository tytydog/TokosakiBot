"""Exercise real chat routes against an isolated database, without a live model."""

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=tmp)
    Path(tmp, "web.key").write_text("test")
    Path(tmp, "bridge.key").write_text("qq")
    from app import app
    from memory import active, today

    client = app.test_client()
    headers = {"Authorization": "Bearer test"}

    def post(path, **data):
        r = client.post("/api/" + path, headers=headers, json=data)
        assert r.status_code == 200, r.data
        return r

    def rows():
        return client.get("/api/data", headers=headers).json["records"]

    def chat(text, sid="testchat", mode="auto"):
        r = post("stream", session=sid, job="testjob123", text=text, mode=mode)
        packets = [json.loads(line) for line in r.data.splitlines()]
        assert packets[-1].get("done"), packets
        answer = "".join(p.get("delta", "") for p in packets)
        assert all(
            w not in answer for w in ("待确认", "已确认", "来源 #", "记录 ", " · ")
        ), answer
        return answer

    post("settings", offline=True)
    assert "小张" in chat("以后叫我小张")
    assert rows()[0]["state"] == "已确认"
    chat("叫我小张吧")
    assert len(rows()) == 1
    chat("以后改叫我老张")
    assert not active(rows()[1], today())
    chat("以后叫我小张")
    assert [r["title"] for r in rows() if active(r, today())] == ["称呼我为小张"]
    chat("我住杭州")
    assert "杭州" in chat("我住上海")
    assert rows()[0]["state"] == "待确认"
    chat("是的", "different")
    assert rows()[0]["state"] == "待确认"
    chat("保持原来的")
    assert rows()[0]["state"] == "已失效"
    chat("我住上海")
    chat("是的")
    assert rows()[0]["state"] == "已确认"
    chat("我现在住在成都")
    assert [
        r["title"] for r in rows() if r["topic"] == "居住地" and active(r, today())
    ] == ["我现在住在成都"]
    n = len(rows())
    chat("我喜欢吃苹果吗？")
    chat("我喜欢苹果？")
    chat("如果我住广州呢？")
    assert chat("记住我的密码是123456").endswith("这类私密信息不会存入长期记忆。")
    chat("以后叫我小王", mode="temporary")
    chat("你好")
    assert len(rows()) == n
    post("settings", offline=True, auto=False)
    chat("我喜欢爬山")
    assert len(rows()) == n
    assert "记住" in chat("记住我喜欢爬山")
    assert rows()[0]["state"] == "已确认"
    from contextlib import closing

    from database import connect

    receipt = "来源 #2\n记录 10 · 待确认 · 称呼方式"
    with closing(connect()) as c, c:
        c.execute(
            "UPDATE turns SET answer=? WHERE session='testchat' AND id=(SELECT max(id) FROM turns WHERE session='testchat')",
            (receipt,),
        )
    history = client.get("/api/sessions/testchat", headers=headers).json["items"]
    assert not history[-1]["answer"] and history[-1]["question"]
    with closing(connect()) as c:
        assert (
            c.execute(
                "SELECT answer FROM turns WHERE session='testchat' ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
            == receipt
        )
    post("settings", offline=False, auto=True)
    item = {
        "kind": "偏好",
        "title": "喜欢喝茶",
        "quote": "我喜欢喝茶",
        "sensitive": False,
    }

    def combined(payload):
        from flask import g

        g.memory_candidates = [item]
        yield "你平常喝什么茶？"

    with (
        patch("assistant_service.model", side_effect=AssertionError),
        patch("conversations.stream_text", combined),
    ):
        assert chat("我喜欢喝茶") == "你平常喝什么茶？"
        assert rows()[0]["state"] == "已确认"
        n = len(rows())
        for flag in ("sensitive", "inferred"):
            item[flag] = True
            chat("我喜欢喝茶")
            assert len(rows()) == n
            del item[flag]

    def qq(mid, text):
        return client.post(
            "/internal/qq",
            headers={"Authorization": "Bearer qq"},
            json={"id": mid, "uid": "me", "text": text},
        ).json["reply"]

    post("settings", offline=True, auto=True)
    qq("pair", post("pair").json["reply"])
    assert "小李" in qq("nick", "记住以后叫我小李")
    assert "成都" in qq("city", "我住北京")
    assert "按你" in qq("confirm", "是的")
    assert rows()[0]["state"] == "已确认"
    print(
        "PASS automatic memory, corrections, deduplication, conflicts, privacy, web streaming and QQ"
    )
