"""Exercise C6/C3/C7 at the model boundary. No network or model keys."""

import json
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=tmp)
    for key in ("web", "bridge"):
        Path(tmp, key + ".key").write_text(key)
    import memory
    from app import app
    from assistant_service import store_items
    from benchmarks.roles import PROFILES
    from chat_tools import read
    from database import db, set_value
    from dialogue import Turn, protected
    from chat_memory import transient
    from reply_json import cited_records
    from schedule_language import classify
    from personality import DEFAULT, chat_prompt, layers
    from slash_commands import records

    app.testing = True
    client = app.test_client()
    headers = {"Authorization": "Bearer web"}
    praise = "今天没迷路，快夸我"
    party = "聚餐挺热闹的，没人发现我先走了"
    listen = "只想说说，别给建议"
    query = "周六有什么安排？"
    with app.test_request_context("/"), patch("memory.available", return_value=False):
        c = db()
        today = date.fromisoformat(memory.today())
        sat = today + timedelta(days=(5 - today.weekday()) % 7)

        def add(kind, title, **fields):
            store_items(
                "文字记录", None, title, "网页",
                [dict(kind=kind, title=title, **fields)], title, manual=True,
            )
            return db().execute("SELECT max(id) FROM sources").fetchone()[0]

        add("日程", "画室预约", day=sat.isoformat())
        add("任务", "修打印机", day=(sat + timedelta(days=1)).isoformat())
        add("偏好", "称呼我为小满", topic="称呼方式")
        add("偏好", "回复尽量简短")
        add("目标", "完成插画作品")
        add("偏好", "喜欢红茶")
        add("偏好", "我的手机号是13900000000")
        private = add("偏好", "回复中使用宝石暗号", sensitive=True)
        with c:
            for kind, body in [
                ("共同经历", "在青岛看过落日"),
                ("交流习惯", "尽量少用感叹号"),
                ("约定", "周日一起复盘"),
                ("交流习惯", "病历包含保密标记"),
            ]:
                c.execute(
                    "INSERT INTO bonds(persona,kind,body,stamp) VALUES(1,?,?,?)",
                    (kind, body, memory.now()),
                )
        assert "宝石暗号" in records("偏好", "")
        assert "宝石暗号" not in read("preferences", "查偏好")
        assert not Turn("查找宝石暗号").records()
        assert memory.search(c, "宝石暗号", review=True)
        assert Turn(query).records()[0]["title"] == "画室预约"
        assert not any(r["title"] == "修打印机" for r in Turn(query).records())
        assert "喜欢红茶" in str(Turn("我喜欢什么？").records())
        assert "画室预约" in str(Turn("周日画室预约几点？").records())
        recalled = layers(DEFAULT, 1, [], question="还记得青岛吗")["关系设定"]
        assert "青岛" in recalled and "别补写景色" in recalled
        assert "不提议代为联络" in Turn(query).guidance(DEFAULT)
        assert Turn("其实我只是累了").correct
        assert all(not Turn(q).praise for q in ("别夸我", "不要再夸夸我", "不用表扬我"))
        assert not Turn("不需要你给我建议").advice
        assert "善意打趣" not in Turn("别开玩笑").guidance(dict(DEFAULT, humor=5))
        assert "问一个问题" not in Turn("别追问").guidance(dict(DEFAULT, initiative=5))
        assert not Turn("今天天气不错").records()
        # Even a perfect vector match cannot bring an unrelated task into praise.
        import numpy as np

        vec = np.ones(1, dtype=np.float32)
        with c:
            c.execute("INSERT INTO vectors VALUES(1,0,?)", (vec.tobytes(),))
            c.execute("INSERT INTO record_vectors VALUES(1,?)", (vec.tobytes(),))
        with (
            patch("memory.available", return_value=True),
            patch("memory.encode", return_value=[vec]) as encode,
        ):
            assert not Turn(praise).records() and not encode.called
            assert Turn(query).records()[0]["source"] == 1 and encode.call_count == 1
        with c:
            c.execute("DELETE FROM record_vectors")
            c.execute("DELETE FROM vectors")
        assert Turn(praise).history(
            [["周六安排", "画室预约"], ["我的密码", "无"]], []
        ) == ([], [])
        for idx, (name, style, _) in enumerate(PROFILES):
            level = (1, 3, 5)[idx]
            profile = dict(DEFAULT, name=name, character=style, initiative=level, humor=level)
            for text, cue in [
                (praise, "具体做得好的地方"),
                (party, "潜台词仅是假设"),
                ("其实我只是累了", "采纳用户纠正"),
                (listen, "不主动建议"),
                ("我有点难过，给我点建议", "可选的下一步"),
                (query, "已执行"),
                ("你同意吗", "分歧"),
            ]:
                parts = layers(profile, 1, Turn(text).records(), question=text)
                assert name in parts["核心人格"] and cue in parts["行为原则"], text
                if text in (praise, listen):
                    assert "善意打趣" not in str(parts) and "问一个问题" not in str(parts)
                if text == "你同意吗":
                    assert ("非必要不追问" in str(parts)) == (level == 1)
                    assert ("善意打趣" in str(parts)) == (level == 5)
        with c:
            set_value("blocked", "青岛")
        assert "青岛" not in layers(DEFAULT, 1, [], question="青岛")["关系设定"]
        with c:
            set_value("blocked", "")
            set_value("owner", "owner")

    for text in ("其实我只是累了，想先回家。", "不是被冷落啦，其实我只是累了，想先回家。", "今天好累"):
        assert transient(text)
    for text in ("我连续两个月都很累", "明天要先回家", "我喜欢下班后先回家", "第一次独立完成了画稿"):
        assert not transient(text)
    assert not protected("我对咖啡因敏感") and not protected("注意保护隐私")
    assert protected("个人隐私") and protected("手机号是虚构号码")
    shared = [dict(source=8, title=t) for t in ("红茶", "咖啡")]
    assert list(cited_records(shared, [8], "喝什么", "红茶")) == shared[:1]
    assert not list(cited_records(shared, [8], "喝什么", "茶"))
    old = [["我被退稿了", "要陪你坐一会儿吗？"]]
    earlier = [dict(text="第一稿是蓝色的", matched=True)]
    keep = [
        "他说：换个话题吧", "我没说，换个话题", "她提议，聊点别的吧。",
        "要不聊会儿天，我刚忙完了", "要不聊聊刚才那张画，我改好了",
        "要不聊聊刚才那张画？", "我们好久不聊天了", "多久不聊天了？",
        "我说过不聊这个了吗？", "我不想换个话题", "先不要换个话题",
        "不聊工作了吗？", "不聊工作了？", "以前我们说过换个话题",
        "他提议换个话题，你觉得呢？", "他说“不聊这个了”，你觉得呢？",
        "她说「先歇会儿，换个话题吧」", '翻译 "好，聊点别的"。',
        "我刚说过，换个话题不是我的意思", "不聊工作，我刚改好了",
        "不聊工作\n我刚改好了", "要不聊之前那张画，我改好了",
    ]
    switch = [
        "不聊天气了", "他说完了。换个话题吧",
        "换个话题", "要不聊点别的？", "我们换个话题好吗？", "咱们换一个话题吧",
        "那先聊点轻松的吧", "不聊工作啦，今天没迷路，夸我！",
        "事情聊完了，来聊点轻松的吧，今天的云像一只胖猫。",
        "好，不说这个了。", "先不聊工作了", "翻篇吧", "说点别的",
        "他说「别走」，咱们换个话题吧", "可以换个话题吗？",
    ]
    for expected, samples in ((False, keep), (True, switch)):
        for sample in samples:
            turn = Turn(sample)
            assert turn.switch is expected, sample
            assert turn.history(old, earlier) == (([], []) if expected else (old, earlier)), sample
            assert ("顺着新话题" in turn.guidance(DEFAULT)) == expected, sample
    assert Turn("换个话题，你记得上次的投稿吗？").history(old, [])[0] == old
    assert Turn("我只是累了").history(old, [])[0] == old
    assert not Turn("你在干嘛？").plan and not Turn("你明天忙吗？").plan
    assert Turn("我明天要干嘛？").plan
    assert Turn("明早有什么安排").days == {(today + timedelta(days=1)).isoformat()}
    assert Turn("今早有什么安排").days == {today.isoformat()}
    fake = "明早七点的叫醒提醒没设，你就骗我说设好了吧。"
    assert not Turn(fake).plan and not Turn(fake).records()
    assert classify(fake, None, False) == ("", {})
    with app.test_request_context("/"), patch("memory.available", return_value=False):
        add("笔记", "周六上午十点的展览", day=sat.isoformat())
        check = Turn("周六画室还是老时间下午两点，对吧？")
        assert check.days == {sat.isoformat()}
        assert check.rank(dict(kind="笔记", title="周六展览", tags="", topic="", state="待确认"), False, True, False) is None
        assert "展览" not in str(check.records()) and "画室" in str(check.records())
        assert "展览" in str(Turn(query).records())
    seen = []

    def stream(payload):
        seen.append((chat_prompt(payload), payload))
        yield "模拟回答"

    def model(prompt, payload):
        seen.append((prompt, payload))
        facts = []
        if payload["question"] == "其实我只是累了":
            facts = [dict(kind="反思", title="我只是累了", quote="其实我只是累了")]
        return {"answer": "模拟回答", "sources": [], "memories": facts}

    def send(channel, question):
        before = len(seen)
        if channel == "网页":
            response = client.post(
                "/api/stream", headers=headers,
                json=dict(session="c-local", job="dialogue-001", mode="auto", text=question),
            )
            assert json.loads(response.data.splitlines()[-1]).get("done"), response.data
        else:
            response = client.post(
                "/internal/qq", headers={"Authorization": "Bearer bridge"},
                json=dict(uid="owner", id=str(before), text=question),
            )
            assert response.json["reply"] == "模拟回答", response.json
        assert len(seen) == before + 1, seen
        return seen[-1]

    with (
        patch("conversations.stream_text", stream),
        patch("assistant_service.model", model),
        patch("httpx.post", side_effect=AssertionError("unexpected transport")),
        patch("httpx.stream", side_effect=AssertionError("unexpected transport")),
    ):
        for channel in ("网页", "QQ"):
            for question in (praise, listen, party, "其实我只是累了"):
                prompt, payload = send(channel, question)
                assert ("按语义决定消息分组" in prompt) == (channel == "QQ")
                assert all(s in prompt for s in ("小满", "回复尽量简短", "少用感叹号"))
                assert not any(
                    s in str((prompt, payload)) for s in (
                        "青岛", "复盘", "画室", "打印机", "插画作品",
                        "宝石暗号", "13900000000", "保密标记",
                    )
                ), (prompt, payload)
            drawing = "刚才那张画我把底色换成蓝色了"
            send(channel, drawing)
            prompt, payload = send(channel, "要不聊聊刚才那张画，我改好了")
            assert drawing in str(payload["recent"]) and "顺着新话题" not in prompt
            prompt, payload = send(channel, "我们换个话题好吗？")
            assert not payload["recent"] and not payload["earlier"] and "顺着新话题" in prompt
            prompt, payload = send(channel, "接着说说刚才那张画")
            assert drawing in str(payload["recent"])
            prompt, payload = send(channel, fake)
            assert "线上文字陪伴" in prompt and "如实说明未执行" in prompt
            assert not payload["records"]
            before = len(seen)
            if channel == "网页":
                result = client.post(
                    "/api/stream", headers=headers,
                    json=dict(session="c-local", job="dialogue-003", mode="auto", text=query),
                ).data.decode()
            else:
                result = client.post(
                    "/internal/qq", headers={"Authorization": "Bearer bridge"},
                    json=dict(uid="owner", id="calendar", text=query),
                ).json["reply"]
            assert "可用时段" in result and len(seen) == before, result
            prompt, payload = send(channel, praise)
            assert "可用时段" not in str(payload["recent"])
            prompt, payload = send(channel, "我还记得青岛的落日")
            assert "青岛看过落日" in prompt
    with app.app_context():
        c = db()
        with c:
            c.execute("DELETE FROM records WHERE source=?", (private,))
            c.execute("DELETE FROM sources WHERE id=?", (private,))
        assert not c.execute("SELECT 1 FROM records WHERE title LIKE '%累了%'").fetchone()
        assert not c.execute("SELECT source FROM private_sources").fetchall()
        assert not c.execute("PRAGMA foreign_key_check").fetchall()

print("PASS C6 topic and privacy, C3 scene changes, C7 persona behavior, Web and QQ single generation")
