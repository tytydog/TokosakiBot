"""Exercise the planner against an isolated SQLite database."""

import os, sys, tempfile
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_DATA=tmp, MYAI_ENV="test")
    Path(tmp, "web.key").write_text("test")
    from database import initialize, connect, require_test_store

    require_test_store(tmp)

    initialize()
    with closing(connect()) as c:
        if (
            Path(c.execute("PRAGMA database_list").fetchone()[2]).resolve()
            != Path(tmp, "personal.sqlite3").resolve()
        ):
            raise RuntimeError("Unexpected SQLite database path")
        c.executescript(
            "DROP TABLE insights; DROP TABLE memory_priority; DROP TABLE scheduling_log; DROP TABLE chat_plans; DROP TABLE adjustments; DROP TABLE evidence; DROP TABLE plan_links; PRAGMA user_version=4;"
        )
    from app import app
    from planner import earliest

    headers = {"Authorization": "Bearer test"}
    day = "2099-06-01"
    args = dict(
        day=day,
        windows=[dict(start="09:00", end="12:00"), dict(start="14:00", end="15:00")],
    )

    def post(endpoint, body, status=200):
        r = app.test_client().post("/api/" + endpoint, headers=headers, json=body)
        assert r.status_code == status, (r.status_code, r.get_json())
        return r.get_json()

    def remember(kind, title, day="", **kw):
        return post("memory", dict(kind=kind, title=title, day=day, **kw))

    def draft(**kw):
        return post("plans/draft", args | kw)

    def confirm(item, status=200):
        return post("plans/confirm", args | item, status)

    def counts():
        with closing(connect()) as c:
            return tuple(
                c.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
                for t in ("records", "sources", "plan_links")
            )

    assert app.test_client().post("/api/plans/draft", json=args).status_code == 403
    with patch("memory.now", return_value="2099-06-01T09:05:20+08:00"):
        assert earliest(day) == 546
        assert draft()["free"][0][0] == "09:10"
    remember("目标", "阅读")
    remember("任务", "撰写 30 分钟", day)
    remember("任务", "过期任务", "2099-05-01")
    remember("偏好", "喜欢下午学习")
    remember("偏好", "已失效", expires="2098-01-01")
    remember("任务", "不要安排", day, review=True)
    remember("日程", "会议 09:30-10:30", day)
    remember("日程", "14:30 至 15:00 同步", day)
    before = counts()
    d = draft()
    assert counts() == before
    assert d["free"] == [["09:00", "09:30"], ["10:30", "12:00"], ["14:00", "14:30"]]
    a, b, c = d["items"]
    assert (
        len(d["preferences"]) == 1
        and a["origin"]["title"] == "过期任务"
        and a["start"] == "14:00"
    )
    assert b["start"] == "09:00" and b["end"] == "09:30" and c["start"] == "10:30"
    assert "未填截止日" in c["notes"] and "已过截止日，请核对" in a["notes"]
    confirm(b | dict(end="09:31"), 409)
    confirm(b | dict(start="12:00", end="12:30"), 400)
    confirm(b | dict(start="09:30"), 400)
    assert counts() == before
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(confirm, [b, b]))
    assert sorted(x["repeated"] for x in results) == [False, True]
    assert results[0]["id"] == results[1]["id"] and counts() == (
        before[0] + 1,
        before[1] + 1,
        1,
    )
    assert len(draft()["items"]) == 2
    confirm(b | dict(token="a" * 32, start="11:00", end="11:50"), 409)
    remember("日程", "临时会 14:00–14:20", day)
    confirm(a, 409)
    with closing(connect()) as conn, conn:
        conn.execute(
            "UPDATE records SET version=version+1 WHERE id=?", (c["origin"]["id"],)
        )
    confirm(c, 409)
    result = draft()
    with patch(
        "planner.model",
        return_value={
            "items": [
                dict(
                    id=a["origin"]["id"],
                    step="写提纲",
                    duration=15,
                    period="上午",
                    why="先做紧急事项",
                )
            ]
        },
    ) as ai:
        assisted = draft(ai=True)
        assert (
            assisted["items"][0]["title"] == "写提纲"
            and assisted["items"][0]["start"] == "10:30"
        )
        assert "临时会" not in str(ai.call_args) and "不要安排" not in str(ai.call_args)
    with patch("planner.model", side_effect=ValueError()):
        assert draft(ai=True)["items"] and not draft(ai=True)["ai"]
    remember("偏好", "晚上不安排任务")
    remember("偏好", "11:00-11:30 休息")
    remember("日程", "下午3:00-4:00 会议", day)
    free = draft(windows=[dict(start="11:00", end="21:00")])["free"]
    assert free == [["11:30", "14:00"], ["14:20", "14:30"], ["16:00", "18:00"]], free
    remember("日程", "全天待定", day)
    assert not draft()["free"] and all(not t["start"] for t in draft()["items"])
    confirm(result["items"][0], 409)
    with closing(connect()) as conn:
        assert conn.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("pragma foreign_key_check").fetchall()
print(
    "PASS v4 upgrade, calendar, deadlines, preferences, no draft writes, races, retries, stale changes, AI and fallback"
)
