"""Versioned profiles, multi-channel isolation and migration with synthetic data."""

import os, sys, tempfile, json, re
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_DATA=tmp, MYAI_ENV="test")
    Path(tmp, "web.key").write_text("test")
    Path(tmp, "bridge.key").write_text("qq")
    from database import initialize, connect, require_test_store

    require_test_store(tmp)

    initialize()
    with closing(connect()) as c:
        if (
            Path(c.execute("PRAGMA database_list").fetchone()[2]).resolve()
            != Path(tmp, "personal.sqlite3").resolve()
        ):
            raise RuntimeError("Unexpected SQLite database path")
        c.executescript("""DROP TABLE insights; DROP TABLE memory_priority; DROP TABLE scheduling_log; DROP TABLE chat_plans; DROP TABLE adjustments; DROP TABLE evidence; DROP TABLE plan_links; DROP TABLE bonds; DROP TABLE persona_versions; DROP TABLE personas;
        ALTER TABLE turns DROP COLUMN persona;
        INSERT INTO settings VALUES('persona','原有风格');
        INSERT INTO turns(stamp,channel,question,answer,session) VALUES('2099-01-01','网页','旧问题','旧回答','old');
        PRAGMA user_version=3;""")
    from app import app
    from personality import chat_prompt
    from provider import options

    app.testing = True
    client = app.test_client()
    headers = {"Authorization": "Bearer test"}

    def get():
        return client.get("/api/personas", headers=headers).get_json()

    def post(endpoint="personas", **data):
        res = client.post("/api/" + endpoint, json=data, headers=headers)
        assert res.status_code == 200, res.get_json()
        return res.get_json()

    def change(action, **data):
        p = get()["selected"]
        return post(action=action, id=p["persona"], revision=p["revision"], **data)

    def send(sid):
        resp = client.post(
            "/api/stream",
            headers=headers,
            json={
                "job": "test-12345",
                "session": sid,
                "text": "怎么安排？",
                "mode": "ask",
            },
        )
        assert json.loads(resp.data.splitlines()[-1])["done"], resp.data

    original = get()["selected"]["config"]
    assert original["custom"] == "原有风格"
    post("memory", kind="偏好", title="每晚读书")
    change("remember", kind="约定", body="周日一起复盘")
    change(
        "save", config={**original, "name": "星河", "address": "小明", "initiative": 5}
    )
    assert (
        client.post(
            "/api/personas",
            headers=headers,
            json={"action": "save", "id": 1, "revision": 1, "config": original},
        ).status_code
        == 409
    )
    seen = []

    def capture(payload, trial_prompt=None):
        prompt = trial_prompt or chat_prompt(payload)
        seen.append((prompt, payload))
        assert (
            options(prompt, payload, stream=True)["json"]["messages"][0]["content"]
            == prompt
        )
        yield "测试回答"

    with (
        patch("conversations.stream_text", capture),
        patch("persona_api.stream_text", capture),
    ):
        send("old")
        assert seen[-1][1]["recent"] == [["旧问题", ""]]
        send("fresh")
        prompt, payload = seen[-1]
        assert not payload["recent"]
        assert all(
            x in prompt for x in ("周日一起复盘", "每晚读书", "小明", "星河", "主动 5")
        )
        preview = post("personas/preview", active=True, question="怎么安排？")

        def normalized(value):
            return re.sub(r"北京时间 [^ ]+", "北京时间", value)

        assert len(preview["layers"]) == 7 and normalized(
            preview["prompt"]
        ) == normalized(prompt)
        post(
            "personas/preview",
            test=True,
            id=1,
            config={**original, "name": "试用角色"},
            question="试聊内容",
        )
        assert (
            "试用角色" in seen[-1][0]
            and "周日一起复盘" not in seen[-1][0]
            and "每晚读书" not in seen[-1][0]
        )
        with closing(connect()) as c:
            assert c.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 3
        for q in ("你好", "你是谁", "你可以陪我聊聊吗", "我今天心情不好"):
            text = post("personas/preview", active=True, question=q)["prompt"]
            assert "名字：星河" in text and "Tokosaki" not in text and "/帮助" not in text
        manual = post("personas/preview", active=True, question="你有什么功能")[
            "prompt"
        ]
        assert "Tokosaki 支持" in manual and "我是 Tokosaki" not in manual

        def history():
            return client.get("/api/sessions/fresh", headers=headers).json["items"]

        def retry(turn):
            response = client.post(
                "/api/stream",
                headers=headers,
                json={"job": "retry-test", "session": "fresh", "retry": turn},
            )
            return json.loads(response.data.splitlines()[-1])

        first = history()[-1]
        new = post(action="create", config={"name": "第二角色"})["id"]
        post(action="activate", id=new, revision=1)
        before = len(seen)
        assert "原人格" in retry(first["id"])["error"]
        assert len(seen) == before and history() == [first]
        send("fresh")
        assert (
            not seen[-1][1]["recent"]
            and "周日一起复盘" not in seen[-1][0]
            and "每晚读书" in seen[-1][0]
        )
        send("fresh")
        assert seen[-1][1]["recent"] == [["怎么安排？", "测试回答"]]
        change("save", config={"name": "新风格", "humor": 5})
        assert retry(history()[-1]["id"])["done"]
        assert seen[-1][1]["recent"] == [["怎么安排？", ""]]
        send("fresh")
        assert seen[-1][1]["recent"] == [["怎么安排？", ""], ["怎么安排？", "测试回答"]]
        assert history()[1]["answer"] == "测试回答"
        assert post("chat", text="以后叫我小夏")["reply"] == "收到啦，小夏！"
        post(action="activate", id=1, revision=2)
        change("restore", target=1)
        initialize()
        assert get()["selected"]["config"] == original and len(get()["versions"]) == 3
        assert get()["bonds"][0]["body"] == "周日一起复盘"

    def direct(prompt, payload):
        if "records:[" in prompt:
            return {"records": []}
        assert "原有风格" in prompt
        assert ("周日一起复盘" in prompt) == ("约定" in payload["question"])
        return {"answer": "已收到"}

    with patch("assistant_service.model", direct):
        assert post("chat", text="测试", mode="ask")["reply"] == "已收到"
        assert post("chat", text="我们有什么约定？", mode="ask")["reply"] == "已收到"
        pair = post("pair")["reply"]

        def qq(text):
            return client.post(
                "/internal/qq",
                headers={"Authorization": "Bearer qq"},
                json={"id": text, "uid": "owner", "text": text},
            ).get_json()["reply"]

        qq(pair)
        assert qq("测试") == "已收到"
        change("save", config={**original, "receipt_tone": "简洁"})
        with patch(
            "assistant_service.model", return_value={"answer": "新版回复"}
        ) as call:
            assert qq("接着说") == "新版回复"
            assert call.call_args.args[1]["recent"] == [["测试", ""]]
            assert qq("换个话题") == "新版回复"
            assert call.call_args.args[1]["recent"] == []
        assert qq("以后叫我小月") == "好，小月。"
        change("save", config={"name": "云朵", "character": "温柔"})
        with patch(
            "assistant_service.model",
            return_value={
                "answer": "今天也好。",
                "voice": [
                    "（眨眼）记住了哦。",
                    "你看。",
                    "先看看。",
                    "请确认。",
                    "好嘞！",
                    "请看。",
                    "请留意。",
                ],
            },
        ):
            assert qq("云朵你好") == "今天也好。"
        post("settings", offline=True, auto=True)
        assert post("chat", text="记住我喜欢向日葵")["reply"] == "（眨眼）记住了哦。"
        assert qq("/状态").startswith("你看。")
        change("save", config={"name": "青松", "character": "高冷"})
        assert not post("chat", text="/状态")["reply"].startswith("你看。")
    change("forget", bond=get()["bonds"][0]["id"])
    assert not get()["bonds"]
print(
    "PASS migration, versions, rollback, prompt fidelity, trial isolation, shared memory, separate relationships and QQ"
)
