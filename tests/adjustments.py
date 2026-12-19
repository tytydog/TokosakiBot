"""Run a disposable local store through retrospective and undo workflows."""

import os, sys, tempfile
from pathlib import Path
from contextlib import closing, ExitStack
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
    os.environ.update(MYAI_DATA=tmp, MYAI_ENV="test")
    stack.enter_context(patch("memory.now", return_value="2030-03-15T10:01:30+08:00"))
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
            "DROP TABLE insights; DROP TABLE memory_priority; DROP TABLE scheduling_log; DROP TABLE chat_plans; DROP TABLE adjustments; PRAGMA user_version=6;"
        )
    from app import app
    from memory import archive_reports

    h = {"Authorization": "Bearer test"}

    def post(action, body, expected=200):
        url = (
            "/api/"
            + ("adjustments/" if action in ("apply", "preview", "undo") else "")
            + action
        )
        res = app.test_client().post(url, headers=h, json=body)
        assert res.status_code == expected, (res.status_code, res.get_json())
        return res.get_json()

    def state():
        return app.test_client().get("/api/data", headers=h).get_json()

    def row(i):
        return next(r for r in state()["records"] if r["id"] == i)

    def status(i):
        return next(
            t["status"] for t in state()["retrospective"]["items"] if t["id"] == i
        )

    def add(kind, title, day="", **extra):
        post("memory", dict(kind=kind, title=title, day=day, **extra))
        return state()["records"][0]

    def key(r):
        return dict(id=r["id"], version=r["version"])

    def undo(change, expected=200):
        return post("undo", dict(id=change["id"]), expected)

    assert app.test_client().post("/api/adjustments/apply", json={}).status_code == 403
    today = "2030-03-15"
    original = add("任务", "整理笔记 60分钟", "2030-03-14", tags="读书")
    i = original["id"]
    event = add("日程", "10:00–11:00 讨论", today)
    add("偏好", "11:00-11:30 休息")
    assert status(i) == "已错过" and status(event["id"]) == "待完成"
    opts = key(original) | dict(
        day=today,
        action="顺延",
        duration=60,
        windows=[dict(start="09:00", end="18:00")],
    )
    before = state()["records"]
    draft = post("preview", opts)
    assert draft["slots"] == [dict(day=today, start="11:30", end="12:30")]
    assert before == state()["records"] and not state()["retrospective"]["history"]
    add("日程", "12:00–13:00 临时会议", today)
    post("apply", opts | draft, 409)
    assert row(i) == original
    proposal = opts | post("preview", opts)
    assert proposal["slots"][0]["start"] == "13:00"

    def send(_):
        return app.test_client().post(
            "/api/adjustments/apply", headers=h, json=proposal
        )

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(send, [1, 2]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    change = next(r.get_json() for r in responses if r.status_code == 200)
    assert row(i)["day"] == today and row(i)["title"].startswith("13:00–14:00")
    assert row(i)["source"] == original["source"]
    assert "原计划 2030-03-14" in state()["reports"][0]
    initialize()
    assert state()["retrospective"]["history"][0]["available"]
    undo(change)
    undo(change, 409)
    assert all(
        original[k] == row(i)[k] for k in ("day", "title", "source", "tags", "state")
    )
    split = (
        opts
        | key(row(i))
        | dict(action="拆分", windows=[dict(start="13:00", end="13:35")])
    )
    parts = post("preview", split)["slots"]
    assert [p["day"] for p in parts] == [today, "2030-03-16"]
    post("apply", split | dict(slots=[parts[0], parts[0]]), 400)
    change = post("apply", split | dict(slots=parts))
    child = row(change["child"])
    assert (
        "（1/2）" in row(i)["title"]
        and "（2/2）" in child["title"]
        and child["source"] == original["source"]
    )
    done = post("apply", key(child) | dict(action="完成", completed="2030-03-15T10:00"))
    undo(change, 409)
    assert row(i)["day"] == today
    undo(done)
    undo(change)
    assert (
        child["id"] not in [r["id"] for r in state()["records"]]
        and row(i)["day"] == original["day"]
    )
    post("apply", key(row(i)) | dict(action="完成", completed="2030-03-15T10:30"), 400)
    complete = post(
        "apply", key(row(i)) | dict(action="完成", completed="2030-03-15T10:00")
    )
    assert (
        status(i) == "逾期完成" and "实际完成 2030-03-15 10:00" in state()["reports"][2]
    )
    fix = post("apply", key(row(i)) | dict(action="完成", completed="2030-03-14T09:30"))
    assert status(i) == "按时完成"
    reopen = post("apply", key(row(i)) | dict(action="重开"))
    assert status(i) == "已错过"
    for hst in [reopen, fix, complete]:
        undo(hst)
    assert row(i)["state"] == "已确认" and not state()["retrospective"]["history"]
    action = opts | key(row(i))
    change = post("apply", action | post("preview", action))
    post("record/" + str(i), row(i) | dict(title="13:00–14:00 修正后的内容"))
    undo(change, 409)
    assert "修正" in row(i)["title"]
    post("forget/" + str(original["source"]), {})
    timed = add("日程", "14:00–15:00 线上讨论", today)
    reschedule = opts | key(timed)
    proposed = post("preview", reschedule)
    assert proposed["slots"][0]["start"] == "15:00"
    change = post("apply", reschedule | proposed)
    other = add("日程", "14:00–14:15 新安排", today)
    undo(change, 409)
    assert row(timed["id"])["title"].startswith("15:00")
    post("forget/" + str(other["source"]), {})
    undo(change)
    assert row(timed["id"])["title"] == timed["title"]
    post("forget/" + str(timed["source"]), {})
    with closing(connect()) as c:
        assert not c.execute("select * from adjustments").fetchall()
        archive_reports(c)
        assert c.execute("SELECT count(*) FROM reports").fetchone()[0] == 3
        assert c.execute("PRAGMA user_version").fetchone()[0] == 10
        assert not c.execute("pragma foreign_key_check").fetchall()
print(
    "PASS v6 upgrade, reports, read-only preview, conflicts, atomic reschedule, split, corrections, chained undo, deletion"
)
