"""Isolated A1-A5: synthetic model, QQ and migration failures, no external I/O."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    os.environ.update(MYAI_ENV="test", MYAI_DATA=temp)
    for k in ("web", "bridge"):
        (root / (k + ".key")).write_text(k)
    from flask import g

    import database
    import diagnostics
    import provider
    from app import app
    from database import connect, initialize
    from integration.local_bot import LocalBot
    from integration.qq_messages import split_reply
    from reply_json import AnswerStream, ReplyError, parse_reply

    for raw, reason in [
        ("", "空响应"),
        ("   \t", "纯空白响应"),
        ("{", "JSON 解析失败"),
        ("{}", "缺少 answer"),
        ('{"answer":42}', "answer 类型错误"),
        ('{"answer":" "}', "正文为空"),
        ("[]", "字段类型错误"),
    ]:
        try:
            parse_reply(raw)
        except ReplyError as e:
            assert e.category == reason
        else:
            raise AssertionError(reason)

    answer = '只显示"这句"🙂\n和反斜线\\'
    nested = [{"answer": "不能泄漏", "title": '嵌套 } ] , "answer":"隐藏"'}]
    for order in range(3):
        fields = [("memories", nested), ("sources", [5])]
        fields.insert(order, ("answer", answer))
        raw = json.dumps(dict(fields))
        complete = AnswerStream()
        assert complete.feed(raw) == answer
        assert complete.finish() == ("", nested)
        decoder = AnswerStream()
        out = "".join(decoder.feed(ch) for ch in raw[:-1])
        assert out == answer and not decoder.feed("}")
        assert decoder.finish() == ("", nested) and not decoder.fallback

    with (
        app.test_request_context("/api/stream"),
        patch.object(provider, "MOCK", False),
        patch.object(provider, "model_key", return_value="fake"),
        patch.object(provider.httpx, "stream") as wire,
        patch.object(provider.httpx, "post") as post,
    ):
        g.trace = diagnostics.Trace("网页")
        payload = {"question": "测试", "recent": [], "records": []}
        for merged in (True, False):
            g.merge_memory = merged
            body = json.dumps(dict(memories=nested, answer=answer, sources=[]))
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": body}}]
            }
            assert (
                provider.model(provider.MEMORY_PROMPT if merged else "正常", payload)[
                    "answer"
                ]
                == answer
            )
            reply = wire.return_value.__enter__.return_value
            frames = [
                "data: " + json.dumps({"choices": [{"delta": {"content": ch}}]})
                for ch in (body if merged else answer)
            ]
            reply.iter_lines.return_value = frames + ["data: [DONE]"]
            assert "".join(provider.stream_text(payload)) == answer
            reply.iter_lines.return_value = frames
            try:
                list(provider.stream_text(payload))
            except ReplyError as e:
                assert e.category == "连接中断"
            else:
                raise AssertionError("missing DONE")
        g.merge_memory = True
        for raw in ["   ", '{"ans\\u0077er":"ok"}']:
            reply.iter_lines.return_value = [
                "data: " + json.dumps({"choices": [{"delta": {"content": raw}}]}),
                "data: [DONE]",
            ]
            try:
                assert "".join(provider.stream_text(payload)) == "ok" and raw.strip()
            except ReplyError as e:
                assert e.category == "纯空白响应" and not raw.strip()
        details = str(g.trace.steps)
        assert (
            "整体解析回退 1" in details
            and "模型正文首字" in details
            and "不能泄漏" not in details
        )

    assert len(split_reply("先核对一下。\n\n原定下午四点。\n\n不过预约已取消。")) == 2
    client = app.test_client()
    web = {"Authorization": "Bearer web"}

    def worker():
        return LocalBot(app, {"appId": "55", "clientSecret": "fake"}, "bridge")

    def event(mid, note="我喜欢青茶"):
        return dict(author={"user_openid": "tester"}, id=mid, content=note)

    def row(sql):
        with closing(connect()) as c:
            return tuple(c.execute(sql).fetchone())

    def state():
        return row(
            "SELECT state,accepted,seq,total FROM qq_delivery ORDER BY rowid DESC LIMIT 1"
        )

    def counts():
        return tuple(
            row("SELECT count(*) FROM " + table)[0]
            for table in ("records", "turns", "audit_log WHERE actor='AI'", "events")
        )

    bot = worker()
    app.config["QQ_APP_ID"] = "55"
    with patch.object(bot, "request"):
        bot.deliver(event("bind", client.post("/api/pair", headers=web).json["reply"]))
    assert (
        client.post("/api/settings", headers=web, json={"retention": 30}).status_code
        == 200
    )
    base = counts()
    parts = ["收到啦。", "今天天气如何？", "你喜欢热饮吗？", "有空再聊。"]
    fake = dict(
        answer="\n\n".join(parts),
        sources=[],
        memories=[dict(kind="偏好", title="喜欢青茶", quote="我喜欢青茶")],
    )

    def other_writer(*args):
        if args:
            # Exercise a real authenticated web write during the simulated sleep.
            with ThreadPoolExecutor(max_workers=1) as pool:
                written = pool.submit(
                    app.test_client().post,
                    "/api/settings",
                    headers=web,
                    json={"retention": 30},
                )
                assert written.result(timeout=3).status_code == 200
        with closing(connect()) as c, c:
            c.execute("PRAGMA busy_timeout=10")
            c.execute("INSERT OR REPLACE INTO settings VALUES('test-concurrent','y')")
        assert counts() == base

    with (
        patch("assistant_service.model", return_value=fake) as generate,
        patch("integration.local_bot.time.sleep", side_effect=other_writer) as wait,
    ):
        for mid, fail_at, expected in [
            ("first", 1, "failed"),
            ("third", 3, "partial"),
            ("timeout", 2, "unknown"),
            ("ok", 5, "accepted"),
        ]:

            def send(*args, fail_at=fail_at, mid=mid, **kw):
                other_writer()
                seq = kw["json"]["msg_seq"]
                assert state() == ("unknown", seq - 1, seq, 4)
                if seq == fail_at:
                    if mid == "timeout":
                        raise httpx.ReadTimeout("uncertain")
                    httpx.Response(
                        400, request=httpx.Request("POST", "https://example.invalid")
                    ).raise_for_status()

            wait.reset_mock()
            with patch.object(bot, "request", side_effect=send) as sender:
                bot.deliver(event(mid))
                assert sender.call_count == min(fail_at, 4), (
                    mid,
                    state(),
                    counts(),
                    base,
                )
            assert state() == (expected, fail_at - 1, min(fail_at, 4), 4), state()
            assert wait.call_count == min(fail_at - 1, 3)
            if mid != "ok":
                assert counts() == base
            else:
                assert counts() == tuple(x + 1 for x in base)
            initialize()
            bot = worker()
            with patch.object(bot, "request") as duplicate:
                bot.deliver(event(mid))
                duplicate.assert_not_called()
        assert generate.call_count == 4
    # A fresh Python process must also suppress duplicate dispatch and sends.
    restart = """
from unittest.mock import patch
from app import app
from integration.local_bot import LocalBot
bot=LocalBot(app, {"appId":"55","clientSecret":"fake"}, "bridge")
with patch.object(bot,"request") as send, patch("app.converse") as chat:
    for mid in ("first","third","timeout","ok"):
        bot.deliver(dict(author={"user_openid":"tester"},id=mid,content="test"))
    send.assert_not_called()
    chat.assert_not_called()
"""
    subprocess.run(
        [sys.executable, "-c", restart],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=30,
    )
    # A setting change after the first part must prevent the stale local commit.
    before = counts()

    def disable_auto(delay):
        with closing(connect()) as c, c:
            c.execute("INSERT OR REPLACE INTO settings VALUES('auto','no')")

    with (
        patch.object(bot, "request"),
        patch("assistant_service.model", return_value=fake),
        patch("integration.local_bot.time.sleep", side_effect=disable_auto),
    ):
        bot.deliver(event("changed"))
    assert counts() == before and state() == ("accepted", 4, 4, 4)
    assert (
        row("SELECT status FROM diagnostics ORDER BY id DESC LIMIT 1")[0]
        == "接口已接受，本地未提交"
    )
    with closing(connect()) as c, c:
        c.execute("DELETE FROM settings WHERE key='auto'")
    # A completed explicit business action is independent of its notification.
    rid = row("SELECT id FROM records")[0]
    cmd = event("action", f"完成 {rid}")
    with patch.object(bot, "request", side_effect=httpx.ReadTimeout("uncertain")):
        try:
            bot.deliver(cmd)
        except httpx.ReadTimeout:
            pass
    record = row("SELECT state,version FROM records")
    assert record[0] == "已完成" and state()[0] == "unknown"
    with patch.object(bot, "request") as send_again:
        bot.deliver(cmd)
        send_again.assert_not_called()
    assert row("SELECT state,version FROM records") == record

    # Force a v9 upgrade, first failing backup, then failing inside the migration.
    with closing(connect()) as c:
        c.executescript("DROP TABLE qq_delivery; PRAGMA user_version=9;")
    with patch.object(database, "verified_snapshot", side_effect=OSError("disk full")):
        try:
            initialize()
        except OSError:
            pass
        else:
            raise AssertionError("migration proceeded after backup failure")
    assert row("PRAGMA user_version") == (9,)
    assert not list((root / "backups").glob("*"))
    real_connect = connect

    def refuse_migration():
        c = real_connect()

        def deny(action, name, *args):
            if action == sqlite3.SQLITE_CREATE_TABLE and name == "qq_delivery":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        c.set_authorizer(deny)
        return c

    with patch.object(database, "connect", side_effect=refuse_migration):
        try:
            initialize()
        except sqlite3.DatabaseError:
            pass
        else:
            raise AssertionError("expected migration failure")
    assert row("PRAGMA user_version") == (9,)
    (snapshot,) = (root / "backups").glob("*.sqlite3")
    tables = (
        "persona_versions",
        "sessions",
        "turns",
        "turn_versions",
        "records",
        "audit_log",
    )
    with (
        closing(sqlite3.connect(snapshot)) as source,
        closing(sqlite3.connect(root / "restored.sqlite3")) as restored,
        closing(connect()) as original,
    ):
        source.backup(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not restored.execute("PRAGMA foreign_key_check").fetchall()
        for table in tables:
            query = "SELECT * FROM " + table
            data = restored.execute(query).fetchall()
            assert data and data == list(map(tuple, original.execute(query))), table
    initialize()
    initialize()
    assert row("PRAGMA user_version") == (10,)
    assert len(list((root / "backups").glob("*.sqlite3"))) == 2
    print(
        "PASS A1-A5 structured replies, paced writes, notification failures, dedup, migration and restore"
    )
