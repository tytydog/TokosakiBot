"""Exercise traces without contacting either provider."""

import json
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

with tempfile.TemporaryDirectory() as root:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=root)
    for k in ("web", "bridge"):
        Path(root, k + ".key").write_text(k)
    from app import app
    import provider
    from database import connect
    import integration.official_gateway as gateway
    from integration.local_bot import LocalBot

    client = app.test_client()
    web = {"Authorization": "Bearer web"}
    bot = LocalBot(app, {"appId": "123", "clientSecret": "fake"}, "bridge")
    app.config.update(QQ_APP_ID="123")

    def qq(mid, text):
        bot.enqueue(
            dict(
                t="C2C_MESSAGE_CREATE",
                d=dict(author={"user_openid": "uid-private"}, id=mid, content=text),
            )
        )
        bot.deliver(bot.jobs.get_nowait())

    def recent():
        r = client.get("/api/diagnostics", headers=web)
        assert r.status_code == 200
        assert not any(
            k in r.text
            for k in ("uid-private", "secret-private", "红茶", "fake", "不应出现")
        )
        return r.json["items"]

    def counts():
        with closing(connect()) as c:
            return tuple(
                c.execute("select count(*) from " + t).fetchone()[0]
                for t in (
                    "records",
                    "turns",
                    "audit_log",
                    "sources",
                    "events",
                    "persona_voice",
                )
            )

    assert client.get("/api/diagnostics").status_code == 403
    with patch.object(bot, "request") as send:
        qq("pair", client.post("/api/pair", headers=web).json["reply"])
        reply = MagicMock()
        choice = {"message": {"content": "secret-private"}}
        reply.json.return_value = {"choices": [choice]}
        with (
            patch.object(provider, "MOCK", False),
            patch.object(provider, "model_key", return_value="fake"),
            patch.object(provider.httpx, "post", return_value=reply) as generate,
            patch("integration.local_bot.time.sleep") as wait,
        ):
            base = counts()
            qq("bad", "我喜欢红茶")
            assert counts() == base
            assert "JSON 解析失败" in str(recent()[0]), recent()[0]
            choice["message"]["content"] = json.dumps({"answer": "", "memories": []})
            qq("empty", "我喜欢红茶")
            assert "模型未返回回答" in str(recent()[0]) and counts() == base
            choice["message"]["content"] = json.dumps(
                {
                    "answer": "收到。红茶很香！\n\n你一般什么时候喝？",
                    "voice": [
                        "记住了。",
                        "请看。",
                        "先看看。",
                        "请核对。",
                        "好。",
                        "请看。",
                        "请留意。",
                    ],
                    "memories": [
                        dict(kind="偏好", title="喜欢红茶", quote="我喜欢红茶")
                    ],
                }
            )
            choice["finish_reason"] = "length"
            qq("short", "我喜欢红茶")
            assert "length" in str(recent()[0]) and counts() == base
            choice["finish_reason"] = "stop"
            send.reset_mock()
            send.side_effect = httpx.ReadTimeout("secret-private")
            qq("fail", "我喜欢红茶")
            row = recent()[0]
            assert send.call_count == 1 and counts() == base, (row, counts(), base)
            assert (
                row["status"] == "发送结果未知"
                and "回滚" in str(row)
                and not row["audit"]
            )
            send.side_effect = None
            send.reset_mock()
            generate.reset_mock()
            wait.reset_mock()
            qq("fail", "我喜欢红茶")
            # A timeout is ambiguous: only a new user message may retry.
            generate.assert_not_called()
            send.assert_not_called()
            assert "结果未知" in str(recent()[0])
            qq("retry", "我喜欢红茶")
            assert generate.call_count == 1
            assert (
                "按语义决定消息分组"
                in generate.call_args.kwargs["json"]["messages"][0]["content"]
            )
            assert [c.kwargs["json"]["content"] for c in send.call_args_list] == [
                "收到。红茶很香！",
                "你一般什么时候喝？",
            ]
            assert wait.call_count == 1
            with closing(connect()) as c:
                stored = c.execute(
                    "SELECT answer FROM turns WHERE session='qq'"
                ).fetchall()
                assert (
                    len(stored) == 1
                    and stored[0][0] == "收到。红茶很香！\n\n你一般什么时候喝？"
                )
            assert counts()[-1] == 1
            row = recent()[0]
            assert row["status"] == "成功" and len(row["audit"]) == 1
            assert {"排队", "QQ 路由", "记忆检索", "模型·对话", "QQ 发送"} <= {
                s["name"] for s in row["stages"]
            }
            detail = client.post(
                "/api/chat", headers=web, json=dict(text="/诊断 " + row["trace"][:10])
            ).json["reply"]
            assert "相关审计" in detail and "QQ 发送" in detail and "用量记录" in detail
            success = counts()
            assert success[0] == base[0] + 1 and success[1] == base[1] + 1
            qq("retry", "我喜欢红茶")
            assert counts() == success and "重复消息" in str(recent()[0])
            send.side_effect = httpx.ReadTimeout("secret-private")
            qq("nick", "以后叫我小林")
            assert counts() == success and recent()[0]["status"] == "发送结果未知"
            send.side_effect = None
        bot.disconnected = 0
        bot.session.last_ready = "恢复会话"
        bot.ready()
        assert "恢复会话" in str(recent()[0]) and "中断" in str(recent()[0])

    r = client.post(
        "/api/stream",
        headers=web,
        json=dict(text="你好", session="abc", job="trace-test"),
    )
    assert "done" in r.text
    assert r.headers["X-Trace-ID"] == recent()[0]["trace"]
    assert "首段回复" in str(recent()[0])
    assert (
        "网关"
        in client.post("/api/chat", headers=web, json=dict(text="/诊断")).json["reply"]
    )

    def disconnect(frames, reason, clock=None):
        ws = MagicMock()
        ws.request.headers = {"Host": "api.bot.qq.com"}
        ws.recv.side_effect = [json.dumps(p) for p in frames]
        with (
            patch.object(gateway, "connect") as opened,
            patch.object(gateway, "time") as tm,
        ):
            tm.monotonic.side_effect = clock or [0] * 15
            opened.return_value.__enter__.return_value = ws
            try:
                gateway.run_gateway(
                    "wss://api.bot.qq.com/websocket", "fake", lambda p: None, Event()
                )
            except gateway.GatewayReconnect as exc:
                assert exc.reason == reason, exc.reason
            else:
                raise AssertionError("expected gateway disconnect")

    disconnect([{"op": 7}], "平台请求重连")
    disconnect([{"op": 9}], "会话失效")
    disconnect([], "握手超时", [0, 16])
    disconnect(
        [{"op": 10, "d": {"heartbeat_interval": 1000}}, {"op": 11}, {"op": 1}],
        "心跳未确认",
        [0, 0, 0, 0, 1, 1, 2, 2, 2, 4],
    )
    print(
        "PASS diagnostic access, redaction, gateway causes, streaming, atomic delivery rollback and retry"
    )
