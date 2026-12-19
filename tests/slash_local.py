"""Slash command routing without credentials or network calls."""

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as temp:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=temp)
    for k in ("web", "bridge"):
        Path(temp, k + ".key").write_text(k)
    import memory as mem
    from app import app
    from slash_commands import COMMANDS, INDEX, natural

    with patch("slash_commands.has_key", return_value=False):
        for name in ("Tokosaki", "tokosaki", "常咲", "MyAI"):
            assert natural(name + "有什么功能？") == "/能力"

    client = app.test_client()
    web = {"Authorization": "Bearer web"}

    def post(path, **data):
        r = client.post("/api/" + path, headers=web, json=data)
        assert r.status_code == 200, (path, r.json)
        return r.json

    def chat(text, mode="auto"):
        return post("chat", text=text, mode=mode)["reply"]

    def stream(text, mode="auto"):
        r = client.post(
            "/api/stream",
            headers=web,
            json=dict(text=text, session="test", mode=mode, job="testcmd01"),
        )
        packets = [json.loads(s) for s in r.data.splitlines()]
        assert packets[-1].get("done"), packets
        return "".join(p.get("delta", "") for p in packets)

    def data():
        return client.get("/api/data", headers=web).json

    count = 0

    def qq(text, uid="me", mid=None, attachments=None):
        global count
        count += 1
        r = client.post(
            "/internal/qq",
            headers={"Authorization": "Bearer bridge"},
            json=dict(
                text=text, uid=uid, id=mid or str(count), attachments=attachments
            ),
        )
        assert r.status_code == 200, (text, r.json)
        return r.json["reply"]

    assert len(INDEX) == sum(len(c.aliases.split()) + 1 for c in COMMANDS)
    assert client.post("/api/chat", json=dict(text="/任务")).status_code == 403
    assert not qq("/帮助")
    qq(post("pair")["reply"])
    assert not qq("/记住 我喜欢西瓜", uid="other")
    assert "分开发送" in qq("/记住 我喜欢西瓜", attachments=[{"url": "invalid"}])
    with (
        patch("assistant_service.model", side_effect=AssertionError),
        patch("conversations.stream_text", side_effect=AssertionError),
    ):
        assert "可用指令" in stream("/")
        assert "/日程 明天" in chat("／HELP  /日程")
        assert "没有这条指令" in qq("/not-a-command")
        assert "没有这条指令" in stream("/记住我喜欢西瓜")
        assert "临时对话" in chat("/记住 我喜欢西瓜", "temporary")
        assert "临时对话" in stream("/save 我喜欢西瓜", "temporary")
        assert "私密" in qq("/save 密码是123456")
        assert "例如" in chat("/记住")
        assert "日期" in qq("/日程 2026-02-31")
        assert "本地" not in qq("/status")
        assert "12.30" in chat("/余额")
        assert "QQ" in stream("/忘掉 书")
        assert "没有" in qq("/确认删除")
        menu = qq("/指令")
        assert len(menu) < 1500 and all("/" + c.name in menu for c in COMMANDS)
        assert all(c["usage"] in stream("/help") for c in data()["commands"])
        assert not data()["records"] and not data()["turns"]

    post("settings", offline=True, auto=True)
    assert "小风" in stream("／记住 以后叫我小风")
    assert "小风" in qq("/查找 小风") and "小风" in stream("/prefs")
    assert "记住" in qq("/remember 我喜欢竹笛", mid="save")
    assert "已处理" in qq("/remember 我喜欢竹笛", mid="save")
    assert "竹笛" in chat("/search 竹笛")
    assert "确认删除" in qq("/forget 竹笛")
    assert "保持原样" in qq("/取消")
    assert "没有" in qq("/确认删除")
    assert "确认删除" in qq("/忘掉 竹笛")
    assert "已删除" in qq("/确认删除")
    assert "没有匹配" in chat("/查找 竹笛")
    assert "小风" in chat("/偏好")
    qq("/记住 我住杭州")
    assert "杭州" in qq("/记住 我住苏州")
    assert "已取消" in qq("/取消")
    assert "杭州" in qq("/查找 我住")
    assert "保留" in qq("/冲突")
    assert "杭州" in qq("/选择 2")
    assert "没有" in qq("/冲突")
    assert all(not r["question"].startswith(("/", "／")) for r in data()["turns"])
    post("memory", title="春游计划", kind="任务", day=mem.today())
    assert "春游计划" in qq("/日程 今天") and "春游计划" in stream("/TODO")
    assert "春游计划" not in qq("/agenda 明天")
    assert "没有已过期" in qq("/复盘")
    assert "记住" in chat("记住我喜欢冰淇淋")
    assert "冰淇淋" in qq("/查找 冰淇淋")
    print(
        "PASS QQ and web slash commands, aliases, help, privacy, deduplication, confirmation and ordinary chat"
    )
