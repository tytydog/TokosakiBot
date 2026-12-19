"""Isolated owner-only QQ flows, no external requests."""

import io
import os
import sys
import tempfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as temp:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=temp)
    for k in ["bridge", "web"]:
        Path(temp, k + ".key").write_text(k)
    import memory as mem
    from app import app
    from database import connect

    client = app.test_client()
    web = {"Authorization": "Bearer web"}
    serial = 0

    def qq(text, uid="me", mid=None, attachments=None):
        global serial
        serial += 1
        res = client.post(
            "/internal/qq",
            headers={"Authorization": "Bearer bridge"},
            json=dict(
                uid=uid, id=mid or str(serial), text=text, attachments=attachments or []
            ),
        )
        assert res.status_code == 200, (text, res.json)
        return res.json["reply"]

    def sql(query, *args):
        with closing(connect()) as c, c:
            return [dict(r) for r in c.execute(query, args)]

    def post(path, **data):
        res = client.post("/api/" + path, headers=web, json=data)
        assert res.status_code == 200, res.json
        return res.json

    def upload(text):
        r = client.post(
            "/api/upload",
            headers=web,
            data={"file": (io.BytesIO(text.encode()), "notice.txt")},
        )
        assert r.status_code == 200, r.json

    def latest():
        return sql("select * from records order by id desc limit 1")[0]

    post("settings", offline=True, auto=True)
    qq(post("pair")["reply"])
    assert "整理记忆" in qq("记忆帮助")
    for title in ["我喜欢看海", "我可能喜欢绘画", "我的密码是保密的"]:
        sql("insert into sources(name,body,channel) values('文字记录',?,'QQ')", title)
        sql(
            "insert into records(source,title,kind,state,day) values((select max(id) from sources),?,'偏好','待确认','')",
            title,
        )
        sql(
            "insert into evidence values((select max(id) from records),0,?,'原文')",
            len(title),
        )
    assert "采用 1 条" in qq("整理记忆")
    assert [r["state"] for r in sql("select * from records order by id")] == [
        "已确认",
        "待确认",
        "待确认",
    ]
    qq("取消")
    sql("insert into sources(name,body,channel) values('文字记录','以后叫我阿风','QQ')")
    sql(
        "insert into records(source,title,kind,state,day) values((select max(id) from sources),'称呼方式','偏好','待确认','')"
    )
    sql("insert into evidence values((select max(id) from records),0,6,'原文')")
    qq("你好")
    assert latest()["title"] == "称呼我为阿风" and latest()["state"] == "已确认"
    upload("校庆报名截止2099年4月1日")
    assert latest()["state"] == "已确认"
    upload("校庆报名截止日期延期至2099年4月8日")
    assert latest()["state"] == "待确认"
    assert "保留" in qq("查看冲突")
    assert "保留" in qq("保留第一条")
    assert latest()["state"] == "已确认"
    upload("以后叫我张老师")
    assert latest()["state"] == "待确认"
    with (
        patch("assistant_service.has_key", return_value=True),
        patch("assistant_service.parse_file", return_value=("", b"image")),
        patch(
            "assistant_service.model",
            return_value=dict(
                transcript="项目会议2099年6月3日",
                records=[
                    dict(
                        title="项目会议",
                        kind="日程",
                        day="2099-06-03",
                        quote="项目会议2099年6月3日",
                    )
                ],
            ),
        ),
    ):
        response = client.post(
            "/api/upload",
            headers=web,
            data={"file": (io.BytesIO(b"screen"), "screen.png")},
        )
        assert response.status_code == 200 and latest()["state"] == "已确认"
    from assistant_service import ingest

    def receive_attachment(a):
        return ingest("通知.txt", a["body"].encode(), "", "QQ")

    with patch("app.qq_file", receive_attachment):
        reply = qq("", attachments=[{"body": "期末会议2099年11月3日"}])
        assert "来源 #" not in reply and latest()["state"] == "已确认"
        reply = qq("", attachments=[{"body": "期末会议改为2099年11月4日"}])
        assert "保留" in reply and latest()["state"] == "待确认"
        assert "保留" in qq("保留第一条")
        assert latest()["state"] == "已确认"
        assert "期末会议" in qq("期末会议是哪天？")
        reply = qq("忘掉这件事")
        if "想忘掉哪一条" in reply:
            assert "1. 期末会议" in reply
            reply = qq("第一条")
        assert "原附件" in reply
        qq("取消")
    for _ in range(3):
        qq("记住紫色风铃")
    note = latest()
    assert (
        sql("select hits from memory_activity where record=?", note["id"])[0]["hits"]
        == 2
    )
    assert (
        next(
            r
            for r in client.get("/api/cognition", headers=web).json["cards"]
            if r["id"] == note["id"]
        )["level"]
        == 2
    )
    post("cognition/priority", id=note["id"], version=1, level=1)
    assert (
        next(
            r
            for r in client.get("/api/cognition", headers=web).json["cards"]
            if r["id"] == note["id"]
        )["level"]
        == 1
    )
    assert "确认删除" in qq("忘掉这件事")
    assert not qq("确认删除", uid="other")
    assert "还没有删除" in qq("是的")
    qq("取消")
    assert latest()["title"] == "紫色风铃"
    assert "确认删除" in qq("忘掉关于紫色风铃的记忆")
    sql("update records set version=version+1 where id=?", note["id"])
    assert "变化" in qq("确认删除")
    qq("忘掉紫色风铃")
    assert "已删除" in qq("确认删除", mid="forget")
    assert "已删除" in qq("确认删除", mid="forget")
    assert not sql("select * from records where title='紫色风铃'")
    assert not sql("select * from turns where question like '%紫色风铃%'")
    yesterday = (date.fromisoformat(mem.today()) - timedelta(days=1)).isoformat()
    post("memory", kind="任务", title="整理资料", day=yesterday)
    assert "整理资料" in qq("你好")
    assert "确认调整" in qq("拆成两段")
    assert "13:00" in qq("换到下午")
    assert latest()["day"] == yesterday
    assert "调整好了" in qq("确认调整")
    assert latest()["day"] > yesterday
    assert "恢复" in qq("撤回调整")
    assert latest()["day"] == yesterday
    assert "整理资料" in qq("复盘")
    assert "确认调整" in qq("顺延到明天")
    tomorrow = (date.fromisoformat(mem.today()) + timedelta(days=1)).isoformat()
    post("memory", kind="日程", title="09:00–10:00 测试占用", day=tomorrow)
    assert "变化" in qq("确认调整")
    assert "整理资料" in qq("复盘一下")
    assert "标为完成" in qq("做完了")
    assert "没有已过期" in qq("复盘")
    for n in range(1, 6):
        day = (date.fromisoformat(mem.today()) - timedelta(days=n)).isoformat()
        post("memory", kind="日程", title="08:00–09:00 晨练", day=day)
        post("memory", kind="日程", title="19:00–20:00 晚练", day=day)
        post(
            "adjustments/apply",
            id=latest()["id"],
            version=1,
            action="完成",
            completed=day + "T19:55",
        )
    for n in range(1, 4):
        day = (date.fromisoformat(mem.today()) - timedelta(days=n)).isoformat()
        sql(
            "insert into turns(stamp,channel,question,answer,session,persona) values(?,'QQ','我喜欢海边散步','好','qq',1)",
            day + "T12:00:00+08:00",
        )
    sql("delete from settings where key like 'patterns:%'")
    qq("你好")
    learned = qq("查看自动偏好")
    assert "晚上" in learned and "海边散步" in learned
    qq("取消")
    qq("记住我喜欢骑车。我喜欢茶点")
    assert "全部 2 条" in qq("忘掉关于骑车的记忆")
    qq("取消")
    assert latest()["title"] == "我喜欢茶点"
    assert "确认删除" in qq("忘掉茶点")
    with patch("qq_actions.time.time", return_value=9999999999):
        assert "没有正在" in qq("确认删除")
    assert latest()["title"] == "我喜欢茶点"
    assert not sql("pragma foreign_key_check")
    print(
        "PASS QQ review, auto-assessment, file evidence, usage, deletion, split, undo, stale conflicts, behavior"
    )
