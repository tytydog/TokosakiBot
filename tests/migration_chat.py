"""Upgrade an unversioned store and verify isolation, rollback and usage."""

from pathlib import Path
import os, sys, tempfile, json
from contextlib import closing
from datetime import datetime
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_DATA=tmp, MYAI_ENV="test")
    Path(tmp, "web.key").write_text("test")
    from database import connect, initialize, SCHEMA, require_test_store

    require_test_store(tmp)
    from memory import now

    with closing(connect()) as c:
        if (
            Path(c.execute("PRAGMA database_list").fetchone()[2]).resolve()
            != Path(tmp, "personal.sqlite3").resolve()
        ):
            raise RuntimeError("Unexpected SQLite database path")
        c.executescript(SCHEMA)
        c.execute(
            "INSERT INTO sources VALUES(1,'example','会议纪要',?,'sha','网页')",
            (b"original",),
        )
        c.execute("INSERT INTO records VALUES(1,1,'笔记','会议纪要','','已确认',4)")
        c.execute(
            "CREATE TABLE turns(id INTEGER PRIMARY KEY,stamp TEXT,channel TEXT,question TEXT,answer TEXT)"
        )
        for channel in ("网页", "QQ"):
            c.execute(
                "INSERT INTO turns(stamp,channel,question,answer) VALUES(?,?,?,?)",
                (now(), channel, "过去的问题", "旧回复"),
            )
        c.commit()
    from app import app

    initialize()
    with closing(connect()) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 10
        assert c.execute("SELECT version FROM records").fetchone()[0] == 4
        assert c.execute("SELECT original FROM sources").fetchone()[0] == b"original"
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    client = app.test_client()
    headers = {"Authorization": "Bearer test"}

    def get(path):
        return client.get("/api/" + path, headers=headers).get_json()

    assert {s["id"] for s in get("sessions")["items"]} == {"legacy", "qq"}

    def send(**kwargs):
        r = client.post(
            "/api/stream",
            headers=headers,
            json=dict(job="test12345", text="问题", mode="ask") | kwargs,
        )
        return [json.loads(line) for line in r.data.splitlines()]

    assert not send(mode="temporary")[-1]["persist"]
    assert len(get("sessions")["items"]) == 2
    sid = send()[0]["session"]
    original = get("sessions/" + sid)["items"][0]
    with patch(
        "conversations.stream_text", side_effect=RuntimeError("sensitive details")
    ):
        problem = send(session=sid, retry=original["id"])
        assert "error" in problem[-1] and "sensitive" not in str(problem)
    assert get("sessions/" + sid)["items"] == [original]
    assert (
        client.post(
            "/api/sessions/" + sid, json={"title": "整理"}, headers=headers
        ).status_code
        == 200
    )
    assert get("sessions")["items"][0]["title"] == "整理"
    client.post("/api/sessions/" + sid, json={"delete": True}, headers=headers)
    assert get("sessions/" + sid)["items"] == []
    from provider import estimate

    assert (
        estimate(
            {"prompt_tokens": 1000000, "completion_tokens": 1000000},
            datetime(2026, 12, 11, 10),
        )
        == 10
    )
    assert len(get("data")["usage"]["features"]) > 0
print(
    "PASS migration, isolation, temporary sessions, failed retry, rename/delete, fee calculation"
)
