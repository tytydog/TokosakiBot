"""End-to-end audit regression in an isolated store, with no network or real QQ."""

import json
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_DATA=tmp, MYAI_ENV="test")
    for token in ("web", "bridge"):
        Path(tmp, token + ".key").write_text(token)
    import memory as mem
    from app import app
    from database import connect, db, initialize

    client = app.test_client()
    web = {"Authorization": "Bearer web"}
    serial = 0

    def qq(text, uid="me", mid=None):
        global serial
        serial += 1
        response = client.post(
            "/internal/qq",
            headers={"Authorization": "Bearer bridge"},
            json={"id": mid or str(serial), "uid": uid, "text": text},
        )
        assert response.status_code == 200, (text, response.json)
        return response.json["reply"]

    def get(path):
        r = client.get("/api/" + path, headers=web)
        assert r.status_code == 200, (path, r.json)
        return r.json

    def post(path, status=200, **kw):
        r = client.post("/api/" + path, headers=web, json=kw)
        assert r.status_code == status, (path, r.status_code, r.json)
        return r.json

    def stream(text):
        r = client.post(
            "/api/stream",
            headers=web,
            json=dict(session="testing", text=text, job="audit0001"),
        )
        rows = [json.loads(s) for s in r.data.splitlines()]
        assert rows[-1].get("done"), rows
        return "".join(r.get("delta", "") for r in rows)

    def records():
        return get("data")["records"]

    def log(q="记忆"):
        return get("audit?q=" + q)["items"]

    def detail(eid):
        return get("audit/" + str(eid))

    def undo(eid, status=200):
        return post(f"audit/{eid}/undo", status)

    def all_audit():
        with closing(connect()) as conn:
            return str([dict(r) for r in conn.execute("SELECT * FROM audit_log")])

    assert client.get("/api/audit").status_code == 403
    assert client.post("/api/audit/1/undo").status_code == 403
    assert get("audit")["items"] == []
    post("settings", offline=True, auto=True, key="test-sensitive-key")
    qq(post("pair")["reply"])
    assert not qq("/审计", uid="other")
    assert "test-sensitive-key" not in all_audit()
    assert "阿山" in qq("以后叫我阿山")
    a = log()[0]
    assert a["actor"] == "用户" and a["channel"] == "QQ" and a["action"] == "新增"
    assert detail(a["id"])["question"] == "以后叫我阿山"
    assert "阿山" in qq("你今天修改了哪些记忆")
    assert "阿山" in qq("为什么记住这件事")
    assert "阿山" in stream("/审计 今天 QQ")
    assert len(log()) == 1
    qq("以后叫我小北")
    group = log()[:2]
    assert set(t["action"] for t in group) == {"新增", "修改"}
    eid = group[0]["id"]
    assert len(detail(eid)["related"]) == 1
    assert "阿山" in qq("/审计详情 " + str(eid))
    assert "没有找到" in qq("/确认撤销 999")
    assert "请先" in qq(f"/确认撤销 {eid}")
    assert "2 条" in qq("撤销刚才的修改")
    assert "请先" in stream(f"/确认撤销 {eid}")
    assert "已取消" in qq("/取消撤销")
    assert "请先" in qq(f"/确认撤销 {eid}")
    assert "确认撤销" in qq(f"/撤销 {eid}")
    with patch("audit.time.time", return_value=9999999999):
        assert "请先" in qq(f"/确认撤销 {eid}")
    assert "小北" in qq("/偏好")
    assert "已撤销" in qq(f"/确认撤销 {eid}", mid="undo")
    assert "已处理" in qq(f"/确认撤销 {eid}", mid="undo")
    assert "阿山" in qq("/偏好") and "小北" not in qq("/偏好")
    assert detail(eid)["undone_by"] and log()[0]["undo_of"] == eid
    undo(eid, 400)
    undo(a["id"], 400)
    stream("我喜欢蓝莓")
    blueberry = log()[0]
    assert blueberry["actor"] == "系统" and "蓝莓" in detail(blueberry["id"])["quote"]
    assert "蓝莓" in detail(blueberry["id"])["question"]
    row = records()[0]
    post("record/" + str(row["id"]), **(row | {"title": "我喜欢黑莓"}))
    change = log()[0]
    assert "蓝莓 → 我喜欢黑莓" in change["text"], change
    undo(blueberry["id"], 400)
    undo(change["id"])
    assert records()[0]["title"] == "我喜欢蓝莓" and records()[0]["version"] == 3
    row = records()[0]
    post("cognition/priority", id=row["id"], version=3, level=1)
    priority = log()[0]
    assert priority["action"] == "手动调级" and "自动 → 一般" in priority["text"]
    undo(priority["id"])
    assert "一般 → 自动" in log()[0]["text"]
    assert "黑莓" in all_audit()
    post("forget/" + str(row["source"]))
    assert "黑莓" not in all_audit() and "蓝莓" not in all_audit()
    assert detail(change["id"])["erased"] and not detail(change["id"])["reversible"]
    undo(change["id"], 400)
    for _ in range(3):
        qq("记住银杏树")
    assert log()[0]["action"] == "自动调级", log()[:3]
    assert len(log("银杏树")) == 2
    rated = log()[0]["id"]
    tree = records()[0]
    post("record/" + str(tree["id"]), **(tree | {"title": "梧桐树"}))
    assert "银杏树" in detail(rated)["text"] and "梧桐树" not in detail(rated)["text"]
    qq("忘掉梧桐树")
    assert "已删除" in qq("确认删除")
    assert "银杏树" not in all_audit() and "梧桐树" not in all_audit()
    assert log()[0]["action"] == "删除"
    before = all_audit()
    with app.test_request_context("/api/memory", method="POST"):
        with db():
            db().execute("UPDATE records SET title='回滚测试' WHERE state='已确认'")
            assert (
                db()
                .execute("SELECT 1 FROM audit_log WHERE new_value LIKE '%回滚测试%'")
                .fetchone()
            )
            db().rollback()
    assert before == all_audit()
    post("settings", offline=True, auto=True, blocked="禁记例子")
    qq("记住禁记例子")
    qq("记住密码是12345678")
    qq("不要保存 我喜欢私密测试")
    assert not any(x in all_audit() for x in ("禁记例子", "12345678", "私密测试"))
    with (
        patch("assistant_service.has_key", return_value=True),
        patch(
            "assistant_service.model",
            return_value={
                "answer": "知道了。",
                "memories": [dict(title="我喜欢橘子", kind="偏好", quote="我喜欢橘子")],
            },
        ),
    ):
        qq("我喜欢橘子")
    assert log("AI")[0]["actor"] == "AI"
    assert "橘子" in qq("/为什么 橘子")
    assert "确认撤销" in stream("/撤销")
    assert "已撤销" in stream("/确认撤销 " + str(log()[0]["id"]))
    assert not any(
        r["title"] == "我喜欢橘子" and mem.active(r, mem.today()) for r in records()
    )
    post("memory", kind="个人信息", topic="所在城市", title="我住泉州")
    city = records()[0]
    post("record/" + str(city["id"]), **(city | {"topic": "曾经住过的城市"}))
    old = log()[0]["id"]
    post("memory", kind="个人信息", topic="所在城市", title="我住宁波")
    assert "冲突" in undo(old, 400)["error"]
    assert records()[0]["title"] == "我住宁波"
    post("memory", kind="笔记", title="午后书单")
    final = log()[0]["id"]
    with patch("memory.index_records", side_effect=ValueError("模拟写入失败")):
        undo(final, 400)
    assert records()[0]["state"] == "已确认" and detail(final)["reversible"]
    from concurrent.futures import ThreadPoolExecutor

    def race(_):
        return (
            app.test_client()
            .post(f"/api/audit/{final}/undo", headers=web, json={})
            .status_code
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(race, range(2))) == [200, 400]
    initialize()
    assert log() and get("audit")["more"]
    with closing(connect()) as c:
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
    print(
        "PASS audit trace, channels, actors, grouped undo, stale protection, priority, redaction, transaction rollback, restart"
    )
