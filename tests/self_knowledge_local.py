"""Exercise the reference via isolated Web, QQ, preview and database paths."""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as temp:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=temp)
    for key in ("web", "bridge"):
        Path(temp, key + ".key").write_text(key)
    from app import app
    from database import db, initialize, set_value
    from personality import chat_prompt
    from self_knowledge import SOURCE, render, digest, sections, answer
    from slash_commands import COMMANDS, usage

    assert SOURCE.read_text(encoding="utf8") == render()
    with app.app_context():
        c = db()
        first = tuple(c.execute("SELECT * FROM self_knowledge").fetchone())
        assert first[2:4] == (render(), digest(render()))
        initialize()
        assert [tuple(row) for row in c.execute("SELECT * FROM self_knowledge")] == [
            first
        ]
        assert not c.execute("SELECT 1 FROM records").fetchone()
        doc = sections()
        for cmd in COMMANDS:
            title = "指令速查 · " + ("仅 QQ 私聊" if cmd.qq_only else "网页和 QQ")
            assert usage(cmd).replace("\n", "\n\n") in doc[title]
        assert "五分钟" in answer("撤销")
        assert "配对码" in answer("QQ")
        assert "60 小时" in answer("排程")
        with c:
            c.execute(
                "UPDATE self_knowledge SET body='## 恶意文本',digest=?",
                (digest("## 恶意文本"),),
            )
        assert "恶意文本" not in chat_prompt(dict(question="审计", records=[]))
        initialize()
        assert c.execute("SELECT body FROM self_knowledge").fetchone()[0] == render()
        with c:
            set_value("auto", "no")

    client = app.test_client()
    headers = {"Authorization": "Bearer web"}

    def post(path, **data):
        r = client.post("/api/" + path, headers=headers, json=data)
        assert r.status_code == 200, r.data
        return r.json

    def qq(text, mid):
        r = client.post(
            "/internal/qq",
            headers={"Authorization": "Bearer bridge"},
            json=dict(uid="me", text=text, id=mid),
        )
        assert r.status_code == 200, r.data
        return r.json["reply"]

    assert client.get("/api/self-knowledge").status_code == 403
    assert (
        dict(client.get("/api/self-knowledge", headers=headers).json["sections"]) == doc
    )
    assert "审计编号" in post("chat", text="/能力 审计")["reply"]
    qq(post("pair")["reply"], "1")
    assert "五分钟" in qq("/功能 撤销", "2")
    limits = qq("/能力 QQ发送限制", "limits")
    assert "60 分钟" in limits and "最多被动回复 4 次" in limits
    assert "第一条立即发送" in qq("/能力 QQ消息发送间隔", "pacing")
    assert "每分钟 20 条、每天 1000 条" in limits and "尚未接入主动发送" in limits
    seen = []

    def stream(payload):
        seen.append(chat_prompt(payload))
        yield "参考说明"

    def model(prompt, payload):
        seen.append(prompt)
        return dict(answer="参考说明", sources=[])

    with (
        patch("conversations.stream_text", stream),
        patch("assistant_service.model", model),
    ):
        r = client.post(
            "/api/stream",
            headers=headers,
            json=dict(
                job="test-12345", session="test", text="审计能记哪些变更？", mode="ask"
            ),
        )
        assert "参考说明" in r.data.decode()
        assert "当前渠道 网页" in seen[-1] and "无历史补录" in seen[-1]
        assert "参考说明" in qq("你支持哪些指令？", "3")
        assert "当前渠道 QQ 私聊" in seen[-1] and "/确认撤销 <编号>" in seen[-1]
        from integration.qq_messages import MAX_MESSAGES, MAX_CHARS

        assert qq("晚上好", "greeting") == "参考说明"
        assert f"每轮最多 {MAX_MESSAGES} 条，每条最多 {MAX_CHARS} 字符" in seen[-1]
        assert "每天 1000 条" not in seen[-1]
        assert qq("打开允许主动发送后能发几条？", "quota") == "参考说明"
        assert "每天 1000 条" in seen[-1] and "尚未接入主动发送" in seen[-1]
        for question in ("QQ能回复多少条？", "你能主动提醒我吗？", "单聊频控"):
            info = post("personas/preview", active=True, question=question)["prompt"]
            assert "最多被动回复 4 次" in info and "6000 字符" in info
        plain = post("personas/preview", active=True, question="你好")["prompt"]
        assert "QQ 单聊" not in plain and "每天 1000 条" not in plain
        preview = post("personas/preview", active=True, question="你支持哪些文件？")
        assert "XLSX" in preview["layers"]["工具说明"]
    with app.app_context(), db():
        set_value("offline", "yes")
    assert "可查主题" in qq("你能做什么？", "4")
    assert "PDF" in post("chat", text="你支持哪些文件")["reply"]
    print(
        "PASS isolated reference, sync, integrity, catalog, preview, Web, QQ and offline access"
    )
