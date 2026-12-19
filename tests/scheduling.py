"""Conversational calendar through the real Web and QQ routes, isolated SQLite."""

from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import os, tempfile, sys, json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=tmp)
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
        c.executescript(
            "DROP TABLE insights; DROP TABLE memory_priority; DROP TABLE scheduling_log; DROP TABLE chat_plans; PRAGMA user_version=7; INSERT INTO settings VALUES('owner','me');"
        )
    from app import app
    from threading import get_ident

    h = {"Authorization": "Bearer test"}

    def get(path="data"):
        return app.test_client().get("/api/" + path, headers=h).get_json()

    def post(path, **kw):
        res = app.test_client().post("/api/" + path, headers=h, json=kw)
        assert res.status_code == 200, res.get_json()
        return res.get_json()

    def send(text, sid="abc", mode="auto", **kwargs):
        res = app.test_client().post(
            "/api/stream",
            headers=h,
            json=dict(
                text=text,
                session=sid,
                job="chat-" + str(get_ident()),
                mode=mode,
                **kwargs,
            ),
        )
        parts = [json.loads(s) for s in res.data.splitlines()]
        if "error" in parts[-1]:
            return "error:" + parts[-1]["error"]
        assert parts[-1]["done"]
        return "".join(s.get("delta", "") for s in parts)

    def last(sid="abc"):
        return get("sessions/" + sid)["items"][-1]

    def qq(mid, text):
        return (
            app.test_client()
            .post(
                "/internal/qq",
                headers={"Authorization": "Bearer qq"},
                json=dict(id=mid, text=text, uid="me"),
            )
            .get_json()["reply"]
        )

    def rows():
        return get()["records"]

    sample = "下周五之前我要完成一份课程论文，大概需要6个小时。"
    with patch("memory.now", return_value="2035-01-07T10:05:00+08:00"):
        assert get()["schedule_mode"] == "semi"
        post("memory", kind="偏好", title="我喜欢晚上学习")
        post("memory", kind="日程", title="14:00–16:00 课程", day="2035-01-10")
        before = rows()
        first = send(sample)
        assert all(
            x in first
            for x in (
                "360 分钟",
                "周一 18:00",
                "周二 18:00",
                "周四 18:00",
                "2035-01-12",
            )
        ), first
        assert before == rows()
        initial = last()
        assert initial["plan_status"] == "draft"
        initialize()
        assert "已加入日历" not in send("可以", "other")
        assert "已加入日历" not in send("可以", mode="temporary")
        assert "error" in send("可以", seen=0)
        second = send("周二晚上没空，换个时间。")
        assert "周三 18:00" in second and "周二 18:00" not in second, second
        assert all(first.splitlines()[i] == second.splitlines()[i] for i in [3, 5])
        assert before == rows()
        assert "error" in send("可以", seen=initial["id"])
        version = last()["id"]
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: send("可以", seen=version), range(2)))
        assert sum("已加入日历" in text for text in replies) == 1, replies
        assert len(rows()) == 6 and sum(r["kind"] == "任务" for r in rows()) == 1
        assert "error" in send("可以", retry=last()["id"])
        assert "已撤回" in send("撤回排程")
        assert rows() == before
        assert "error" in send("撤回排程")
        assert "偏好" in send("查看我的排程偏好")
        assert "课程" in send("下周三有什么安排")
        assert "暂估30" in send("下周五之前要提交报告")
        assert "草稿" in send("大概2个小时")
        assert "已取消" in send("取消草稿")
        assert rows() == before
        post("settings", schedule_mode="manual", auto=True)
        assert "排程建议" in send(sample)
        assert "手动模式" in send("可以")
        assert rows() == before
        send("取消草稿")
        post("settings", schedule_mode="auto", auto=True)
        send("假如我明天要写报告，需要2个小时")
        send("明天要写报告，需要2个小时", mode="temporary")
        assert rows() == before
        assert "已加入日历" in send(sample)
        assert len(rows()) == 6
        send(sample)
        assert len(rows()) == 6
        send("撤回排程")
        assert rows() == before
        post("settings", schedule_mode="semi", auto=True)
        send(sample)
        blocker = post(
            "memory", kind="日程", title="18:30-19:00 临时会", day="2035-01-09"
        )
        assert "冲突" in send("确认加入日历")
        assert len(rows()) == 3
        send("取消草稿")
        assert "排程草稿" in qq("m01", sample)
        assert "已加入" in qq("m02", "可以")
        assert "已加入" in qq("m02", "可以")
        assert len(rows()) == 7
        assert "已撤回" in qq("m03", "撤回排程")
        assert len(rows()) == 3
        exact = send("明晚七点开会，持续一个半小时")
        assert "19:00–20:30" in exact, exact
        assert "19:30–21:00" in send("改到19:30")
        assert "14:00–15:30" in send("改到下午")
        send("取消草稿")
        assert "还需要" in send("帮我安排写总结，预计三十分钟")
        assert "30 分钟" in send("下周五前")
        send("取消草稿")
        assert "草稿" in send(sample)
        assert "周三 19:00–21:00" in send("第2段改到周三晚上七点")
        new = post("personas", action="create", config={"name": "另一个"})["id"]
        post("personas", action="activate", id=new, revision=1)
        assert "已加入" not in send("确认加入日历")
        post("personas", action="activate", id=1, revision=1)
        assert "已加入" in send("确认加入日历")
        edited = rows()[0]
        post("record/" + str(edited["id"]), **(edited | {"state": "已完成"}))
        assert "后续修改" in send("撤回排程")
        assert len(rows()) == 7
        send("明天要整理文档，需要1小时")
        post("sessions/abc", delete=True)
        assert len(rows()) == 7
        with closing(connect()) as c:
            assert not c.execute(
                "SELECT 1 FROM chat_plans WHERE status='draft'"
            ).fetchone()
            assert not c.execute("PRAGMA foreign_key_check").fetchall()
            assert c.execute("PRAGMA user_version").fetchone()[0] == 10
print(
    "PASS three modes, rescheduling, free slots, conflicts, privacy, retention, atomic group writes, undo and QQ"
)
