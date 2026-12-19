"""C4: validate local rotation without contacting a model or a QQ gateway."""

import json
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as root:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=root)
    for key in ("bridge", "web"):
        Path(root, key + ".key").write_text(key)
    from app import app
    from flask import g
    from database import db, set_value
    from personality import current
    import persona_replies as replies

    body = "编号 2，12 月 19 日 09:30，金额 45 元。\n未执行。\n回复「确认调整」"
    voice = ["（点头）记下了。", "你看。", "请审阅。", "请核对。", "好嘞！", "请看。", "请注意。"]
    learned = replies._approved(voice)
    assert len(learned) == 7
    assert "saved" not in replies._approved(["知道了。", *voice[1:]])
    result = replies.result
    with app.app_context():
        p = current()
        config = p["config"]
        db().execute("PRAGMA query_only=ON")
        start = db().total_changes
        for role, tone in (("高冷", "简洁"), ("温柔", "温柔"), ("嘴硬", "活泼")):
            for session in ("qq", "web"):
                g.receipt_session = session
                for mode in ("自动", tone):
                    config.update(custom=role, receipt_tone=mode)
                    for g.receipt_voice in ({}, learned):
                        replies._recent.clear()
                        for kind in replies.SCENES:
                            original = replies.SAVED_RECEIPT if kind == "saved" else body
                            phrases = [result(kind, original) for _ in range(10)]
                            index = replies.style()
                            options = set(filter(None, (
                                replies.SCENES[kind][index], replies.ALTERNATES[kind][index],
                                g.receipt_voice.get(kind) if mode == "自动" else None,
                            )))
                            if not options:
                                assert phrases == [body] * 10
                                continue
                            sep = " " if kind == "draft" else "\n\n" if kind == "check" else "\n"
                            if kind == "saved":
                                assert all("记" in x for x in phrases)
                            else:
                                assert all(x.endswith(sep + body) for x in phrases)
                            suffix = "" if kind == "saved" else sep + body
                            assert set(phrases) == {x + suffix for x in options}
                            if len(options) > 1:
                                assert all(a != b for a, b in zip(phrases, phrases[1:]))
                            if mode == "自动" and g.receipt_voice:
                                assert phrases[0] == learned[kind] + suffix
        assert result("saved", body) == body
        for role in replies.STYLES:
            config.update(custom=role, receipt_tone="自动", role="", style="", character="")
            g.receipt_voice = {}
            for kind in replies.SCENES:
                original = replies.SAVED_RECEIPT if kind == "saved" else body
                a, b = result(kind, original), result(kind, original)
                if replies.SCENES[kind][replies.style()]:
                    assert a != b, (kind, role)
                else:
                    assert a == b == original
        assert db().total_changes == start
        db().execute("PRAGMA query_only=OFF")
        config.update(custom="温柔", receipt_tone="自动")
        replies._recent.clear()
        g.receipt_voice = learned
        for session, pid, rev in (("a", 1, 1), ("b", 1, 1), ("a", 2, 1), ("a", 1, 2), ("a", 1, 3)):
            g.receipt_session = session
            p.update(persona=pid, revision=rev)
            assert result("list", body).startswith("你看。")
        before = replies._recent.copy()
        assert result("list", "长" * 1500) == "长" * 1500
        assert result("done", "好，已完成。") == "好，已完成。"
        set_value("blocked", "看\n你")
        assert result("list", body) == body
        assert replies._recent == before
        set_value("blocked", "一起\n我们")
        assert result("list", body) == result("list", body) == "你看。\n" + body
        set_value("blocked", "")
        assert result("address", "小明").endswith("，小明。")
        assert "小明" not in str(replies._recent)
        replies._recent.clear()
        assert result("list", body).startswith("你看。")
        for i in range(replies._LIMIT + 1):
            g.receipt_session = str(i)
            result("notice", body)
        assert len(replies._recent) == replies._LIMIT

    def parallel(_):
        with app.app_context():
            current()["config"]["receipt_tone"] = "温柔"
            g.receipt_session = "shared"
            return result("saved", "好，我记住了。")

    with ThreadPoolExecutor(6) as pool:
        lines = list(pool.map(parallel, range(60)))
        assert len(set(lines)) == 2 and lines.count(lines[0]) == 30

    client = app.test_client()
    web = {"Authorization": "Bearer web"}

    def qq(text, mid):
        return client.post(
            "/internal/qq", headers={"Authorization": "Bearer bridge"},
            json=dict(uid="me", id=str(mid), text=text),
        ).json["reply"]

    def stream(sid):
        response = client.post(
            "/api/stream", headers=web,
            json=dict(job="receipts01", session=sid, text="/状态"),
        )
        return "".join(json.loads(line).get("delta", "") for line in response.data.splitlines())

    qq(client.post("/api/pair", headers=web).json["reply"], 0)
    with app.app_context():
        p = current()
        with db():
            db().execute("INSERT INTO persona_voice VALUES(?,?,?)",
                         (p["persona"], p["revision"], json.dumps(voice)))
            db().execute("UPDATE persona_versions SET config=? WHERE persona=? AND revision=?",
                         (json.dumps(dict(custom="温柔", receipt_tone="自动")), p["persona"], p["revision"]))
    replies._recent.clear()
    with patch("assistant_service.model") as model, patch("conversations.stream_text") as streaming:
        first = [stream("one"), qq("/状态", 1), stream("two")]
        second = [stream("one"), qq("/状态", 2), stream("two")]
        assert all(x.startswith("你看。\n") for x in first), first
        assert all(x.startswith("来，我们一起看看。\n") for x in second), second
        private = qq("记住我的密码是123456", 3)
        assert private.endswith("这类私密信息不会存入长期记忆。"), private
        assert "123456" not in private
        model.assert_not_called()
        streaming.assert_not_called()

print("PASS C4 rotation, isolation, read-only receipts, concurrency and Web/QQ commands")
