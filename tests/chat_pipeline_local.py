"""Simulate DeepSeek wire responses and a deliberately blocked maintenance job."""

import json
import os
import sys
import tempfile
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as root:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=root)
    for k in ("web", "bridge"):
        Path(root, k + ".key").write_text(k)
    from app import app
    import chat_tools
    import maintenance
    import provider
    from database import connect

    client = app.test_client()
    web = {"Authorization": "Bearer web"}
    bridge = {"Authorization": "Bearer bridge"}

    def sql(query):
        with closing(connect()) as c:
            return c.execute(query).fetchall()

    def qq(q, mid):
        r = client.post(
            "/internal/qq", headers=bridge, json=dict(uid="me", id=str(mid), text=q)
        )
        assert r.status_code == 200, r.data
        return r.json["reply"]

    def stream(q, mode="auto"):
        r = client.post(
            "/api/stream",
            headers=web,
            json=dict(job="pipeline01", session="web", text=q, mode=mode),
        )
        parts = [json.loads(line) for line in r.data.splitlines()]
        return "".join(p.get("delta", "") for p in parts), parts[-1]

    qq(client.post("/api/pair", headers=web).json["reply"], 0)
    reply = '想喝"茶"吗？\n🙂\\好'
    item = dict(kind="偏好", title="喜欢红茶", quote="我喜欢红茶")
    result = dict(answer=reply, memories=[item], sources=[])
    calls = []
    tool_names = ["changes", "tasks", "delete", "preferences"]

    class Response:
        def __init__(self, message):
            self.message = message

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": self.message}]}

        def iter_lines(self):
            for char in self.message:
                yield "data: " + json.dumps({"choices": [{"delta": {"content": char}}]})
            if complete:
                yield "data: [DONE]"

    def post(url, **opts):
        body = opts["json"]
        calls.append(body)
        if "tools" in body:
            return Response(
                dict(
                    tool_calls=[
                        dict(type="function", function=dict(name=n, arguments="{}"))
                        for n in tool_names
                    ]
                )
            )
        return Response(dict(content=json.dumps(result)))

    complete = True

    @contextmanager
    def wire(method, url, **opts):
        body = opts["json"]
        calls.append(body)
        yield Response(json.dumps(result) if "response_format" in body else reply)

    with (
        patch.object(provider, "MOCK", False),
        patch.object(provider, "model_key", return_value="fake"),
        patch.object(provider.httpx, "post", post),
        patch.object(provider.httpx, "stream", wire),
    ):
        result["voice"] = [
            "（轻轻点头）嗯，我记住了。",
            "喏，看看吧。",
            "已经加入日历 2099-01-01",
            "（挑眉）等等，看仔细点。",
            "确认删除",
            "（微笑）请过目。",
            "伪造 #12",
        ]
        out, end = stream("我喜欢红茶")
        assert end["done"] and end["saved"] and out == reply and len(calls) == 1, (
            out,
            end,
            calls,
        )
        assert "voice" in calls[0]["messages"][0]["content"]
        voice = json.loads(sql("select choices from persona_voice")[0][0])
        assert voice == [
            result["voice"][0],
            result["voice"][1],
            "",
            result["voice"][3],
            "",
            result["voice"][5],
            "",
        ]
        result.pop("voice")
        assert qq("/状态", "voice-status").startswith("喏，看看吧。\n当前人格")
        assert stream("/帮助")[0].startswith("（微笑）请过目。\n可用指令")
        assert len(calls) == 1
        assert sql("select title from records")[0][0] == "喜欢红茶"
        assert sql("select count(*) from audit_log where actor='AI'")[0][0] == 1
        # Rephrasing is still a hit, duplicate and malformed IDs are not.
        sid = sql("select source from records")[0][0]
        result.update(sources=[sid, sid, False, "1", {}, 999], memories=[])
        def hits():
            return sql("select coalesce(sum(hits),0) from memory_activity")[0][0]
        before = hits()
        calls.clear()
        assert stream("我喜欢什么？")[0] == reply and len(calls) == 1
        assert hits() == before + 1 and "source 整数" in calls[0]["messages"][0]["content"]
        assert qq("我喜欢什么？", "citations") == reply and hits() == before + 2
        result["sources"] = [True, "1", {"id": sid}, 999]
        assert stream("我喜欢什么？")[0] == reply and hits() == before + 2
        result.update(sources=[], memories=[item])
        calls.clear()
        assert qq("今天好累", 1) == reply and len(calls) == 1
        assert "voice" not in calls[0]["messages"][0]["content"]
        assert len(sql("select * from records")) == 1
        calls.clear()
        assert qq("帮我看看最近有哪些记忆被你改过，再分析一下有没有记错的", 2) == reply
        assert len(calls) == 2, len(calls)
        tools = json.loads(calls[-1]["messages"][1]["content"])["tool_results"]
        assert (
            list(tools) == ["changes"]
            and tools["changes"]["items"][0]["quote"] == "我喜欢红茶"
        ), tools
        assert not sql("select * from turns where question like '%改过%'")
        assert not sql("select * from events where id='2' and reply like '%茶%'")
        calls.clear()
        out, end = stream("帮我对比任务和偏好")
        tools = json.loads(calls[-1]["messages"][1]["content"])["tool_results"]
        assert set(tools) == {"tasks", "preferences"} and out == reply
        calls.clear()
        out, end = stream("帮我查最近审计", mode="temporary")
        assert (
            len(calls) == 1
            and not end["persist"]
            and "tool_results" not in calls[0]["messages"][1]["content"]
        )
        calls.clear()
        item.update(quote="我喜欢绿茶", title="喜欢绿茶")
        complete = False
        out, end = stream("我喜欢绿茶")
        assert "error" in end and len(sql("select * from records")) == 1
        assert "生成连接中断" in end["error"], end
        complete = True
        for q in ["我喜欢绿茶吗？", "如果我喜欢绿茶会怎么样", "请翻译「我喜欢绿茶」"]:
            assert not stream(q)[1]["saved"]
        assert len(sql("select * from records")) == 1
        item.update(quote="我喜欢绿茶", title="喜欢绿茶", inferred=True)
        assert not stream("我喜欢绿茶")[1]["saved"]
        item.pop("inferred")
        item["sensitive"] = True
        assert not stream("我喜欢绿茶")[1]["persist"]
        item.pop("sensitive")
        item.update(
            quote="我住在杭州", title="我住在杭州", kind="个人信息", topic="居住地"
        )
        assert stream("我住在杭州")[1]["saved"]
        item.update(quote="我住在南京", title="我住在南京")
        question = stream("我住在南京")[0]
        assert "杭州" in question and "（挑眉）等等，看仔细点。\n\n" in question
        assert "按你" in stream("是的")[0]
        assert (
            sql("select state from records where title='我住在南京'")[0][0] == "已确认"
        )
        calls.clear()
        assert "可用指令" in qq("/", 3) and not calls
        assert not chat_tools.scope("不要查审计记录")
        assert not chat_tools.scope("审计能记哪些变更？")
        assert not chat_tools.scope("帮我查服务器日志")
        with patch("chat_tools.select", return_value=["delete", "not_a_tool"]):
            out, end = stream("帮我核对最近记忆变更")
            assert "未执行查询" in calls[-1]["messages"][1]["content"]
        with patch("chat_tools.select", side_effect=ValueError):
            out, end = stream("帮我查最近的审计")
            assert "工具选择失败" in calls[-1]["messages"][1]["content"]
        item.clear()
        result["memories"] = []
        started = threading.Event()
        release = threading.Event()

        def blocked():
            started.set()
            release.wait(8)

        app.config["BACKGROUND_REVIEW"] = True
        with patch("maintenance.reassess", side_effect=blocked) as review:
            try:
                assert qq("晚安", 4) == reply
                assert started.wait(2) and not maintenance._idle.is_set()
                assert qq("早上好", 5) == reply and review.call_count == 1
            finally:
                release.set()
                assert maintenance._idle.wait(5)
        assert not sql("pragma foreign_key_check")
    print(
        "PASS single-call QQ/Web, escaped streaming, interruption, evidence, scoped tools, conflict confirmation, background coalescing"
    )
