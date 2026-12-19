"""Exercise the local C2C adapter without sending any real messages."""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=tmp)
    from app import app
    from integration.local_bot import LocalBot, qq_text
    from integration.qq_messages import send_delay, split_reply

    with patch("integration.qq_messages.random.uniform", return_value=0.75) as jitter:
        assert send_delay({"msg_seq": 1, "content": "长" * 1500}) == 0
        jitter.assert_not_called()
        for sizes, bounds in [
            ((1, 10), (0.5, 1)),
            ((11, 30), (1, 2)),
            ((31, 80), (2, 3)),
            ((81, 1500), (3, 5)),
        ]:
            for size in sizes:
                send_delay({"msg_seq": 2, "content": "字" * size})
                jitter.assert_called_with(*bounds)

    for text in (
        "嗯。好呀！我知道啦。放心吧！",
        "用 v1.2.3 打开 https://example.org/a?q=3.14。好了！",
        "安排如下\n1. 10:30 读书。\n2. 11:00 散步。\n回复「确认调整」。",
        "她说：“嗯。明天见！”\n然后挥手告别。",
    ):
        assert split_reply(text) == [text]
    assert split_reply("你好呀！今天过得怎么样？\n\n要不要聊聊？") == [
        "你好呀！今天过得怎么样？",
        "要不要聊聊？",
    ]
    assert split_reply("好呀！！\r\n \r\n晚安……\n明天见。") == [
        "好呀！！",
        "晚安……\n明天见。",
    ]
    code = "```py\nprint('hello!')\n\nprint('bye')\n```"
    assert split_reply(code + "\n试试吧！") == [code + "\n试试吧！"]
    assert split_reply("看这里。\n\n" + code + "\n\n试试吧！") == [
        "看这里。",
        code,
        "试试吧！",
    ]
    assert split_reply("   \n  ") == []
    text = "\n\n".join(["甲。", "乙。", "丙。", "丁。", "戊。"])
    grouped = split_reply(text)
    assert len(grouped) == 4 and "\n\n".join(grouped) == text
    for text in ("你好。" * 600, "字" * 5000, "嗨！" + "长" * 5600):
        pieces = split_reply(text)
        assert 1 < len(pieces) <= 4 and "".join(pieces) == text
        assert all(0 < len(piece) <= 1500 for piece in pieces)
    assert split_reply("长" * 8000)[-1].endswith("内容已截断）")

    assert qq_text(r"完成\*\*任务\*\*了") == "完成任务了"
    assert qq_text("2 * 3，2**3 + 4**2") == "2 * 3，2**3 + 4**2"

    for key in ("web", "bridge"):
        Path(tmp, key + ".key").write_text(key)
    bot = LocalBot(app, {"appId": "123", "clientSecret": "fake"}, "bridge")
    app.config.update(QQ_APP_ID="123", QQ_STATUS="已连接")
    client = app.test_client()
    auth = {"Authorization": "Bearer web"}
    assert client.get("/api/pair").status_code == 403
    assert client.get("/api/balance").status_code == 403
    assert (
        client.get(
            "/api/balance", headers={"Authorization": "Bearer bridge"}
        ).status_code
        == 403
    )
    assert "12.30 元" in client.get("/api/balance", headers=auth).json["reply"]
    command = client.post("/api/pair", headers=auth).json["reply"]

    def message(uid, mid, text):
        return {"author": {"user_openid": uid}, "id": mid, "content": text}

    with (
        patch.object(bot, "request") as send,
        patch("integration.local_bot.time.sleep") as wait,
    ):
        event = message("owner", "1", command)
        bot.enqueue({"t": "GROUP_AT_MESSAGE_CREATE", "d": event})
        assert bot.jobs.empty()
        bot.enqueue({"t": "C2C_MESSAGE_CREATE", "d": event})
        bot.deliver(bot.jobs.get_nowait())
        assert client.get("/api/pair", headers=auth).json["paired"]
        assert send.call_args.args == ("POST", "/v2/users/owner/messages")
        payload = send.call_args_list[0].kwargs["json"]
        assert payload["msg_id"] == "1" and "已绑定" in payload["content"]
        send.reset_mock()
        bot.deliver(message("stranger", "2", command))
        bot.deliver(message("stranger", "3", "我的计划"))
        bot.deliver(message("../invalid", "4", command))
        send.assert_not_called()
        with patch("app.converse", side_effect=AssertionError):
            bot.deliver(message("stranger", "b", "API余额"))
            send.assert_not_called()
            for i, query in enumerate(
                (
                    "API 余额",
                    "你还剩多少钱？",
                    "查一下DeepSeek的余额",
                    "你的API余额还有多少？",
                )
            ):
                bot.deliver(message("owner", f"balance{i}", query))
                assert send.call_args.kwargs["json"]["msg_id"] == f"balance{i}"
                assert "12.30 元" in send.call_args.kwargs["json"]["content"]
        client.post("/api/settings", headers=auth, json={"offline": True})
        with patch("provider._fetch_balance") as fetch:
            assert "未联网" in client.get("/api/balance", headers=auth).json["reply"]
            fetch.assert_not_called()
        bot.deliver(message("owner", "5", ""))
        assert "请发送" in send.call_args.kwargs["json"]["content"]
        send.reset_mock()
        with patch("app.converse", return_value="**今天**去**图书馆**\n\n带上书。"):
            bot.deliver(message("owner", "6", "去哪儿？"))
        sent = [call.kwargs["json"] for call in send.call_args_list]
        assert [m["content"] for m in sent] == ["今天去图书馆", "带上书。"]
        assert [m["msg_seq"] for m in sent] == [1, 2]
        assert all(m["msg_id"] == "6" for m in sent)
        order = []
        send.side_effect = lambda *args, **kw: order.append(kw["json"]["msg_seq"])
        wait.side_effect = lambda delay: order.append(delay)
        lines = ["长" * 90, "短", "中" * 30, "长" * 81]
        with (
            patch("app.converse", return_value="\n\n".join(lines)),
            patch(
                "integration.qq_messages.random.uniform", side_effect=[0.6, 1.4, 4.2]
            ) as jitter,
        ):
            bot.deliver(message("owner", "paced", "继续"))
            assert jitter.call_args_list == [call(0.5, 1), call(1, 2), call(3, 5)]
        assert order == [1, 0.6, 2, 1.4, 3, 4.2, 4]
        send.reset_mock()
        wait.reset_mock()
        send.side_effect = [None, RuntimeError("second send failed")]
        with patch(
            "app.converse", return_value="第一组。还有一句。\n\n第二组。\n\n第三组。"
        ):
            try:
                bot.deliver(message("owner", "7", "继续"))
            except RuntimeError:
                pass
            else:
                raise AssertionError("expected second send failure")
        assert send.call_count == 2
        assert wait.call_count == 1
        app.config["QQ_APP_ID"] = "456"
        assert not client.get("/api/pair", headers=auth).json["paired"]
    print("PASS local QQ binding, isolation, routing and reply")
