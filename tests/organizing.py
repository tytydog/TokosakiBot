"""v0.6 review scenarios in disposable stores, without network calls."""

import os, sys, tempfile, io
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from openpyxl import Workbook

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
        c.executescript(
            "DROP TABLE insights; DROP TABLE memory_priority; DROP TABLE scheduling_log; DROP TABLE chat_plans; DROP TABLE adjustments; DROP TABLE evidence; PRAGMA user_version=5; INSERT INTO settings VALUES('owner','me'); INSERT INTO settings VALUES('offline','yes');"
        )
    from app import app
    from organizer import locate, local_items
    from memory import active, today

    client = app.test_client()
    headers = {"Authorization": "Bearer test"}

    def get(url):
        r = client.get("/api/" + url, headers=headers)
        assert r.status_code == 200, r.get_json()
        return r.get_json()

    def post(url, status=200, **kwargs):
        r = client.post("/api/" + url, headers=headers, json=kwargs)
        assert r.status_code == status, (r.status_code, r.get_json())
        return r.get_json()

    def upload(name, body):
        r = client.post(
            "/api/upload", headers=headers, data={"file": (io.BytesIO(body), name)}
        )
        assert r.status_code == 200, r.get_json()
        return r.get_json()["reply"]

    def rows():
        return get("data")["records"]

    def edit(r, status=200, **kwargs):
        return post(
            "record/" + str(r["id"]), status, **(r | dict(state="已确认") | kwargs)
        )

    def review(r):
        return get("source/" + str(r["source"]))["review"][str(r["id"])]

    text = "我住杭州。\n我喜欢晚饭后散步。\n校庆报名截止日期为2099年4月1日。"
    post("chat", text=text, mode="save")
    old, pref, fact = rows()
    assert (old["kind"], old["day"], pref["kind"], fact["kind"]) == (
        "任务",
        "2099-04-01",
        "偏好",
        "个人信息",
    )
    assert all(r["state"] == "已确认" for r in rows())
    assert review(old)["evidence"]["location"].startswith("第 3 行")
    assert review(fact)["evidence"]["quote"] == "我住杭州"
    raw = "校庆报名截止日期由2099年4月1日调整至2099年4月8日。".encode()
    assert "日期冲突" in upload("变更.txt", raw)
    assert "之前已保存" in upload("重复.txt", raw)
    new, old = rows()[:2]
    m = review(new)["matches"][0]
    assert m["id"] == old["id"] and "4月1日" in m["evidence"]["quote"]
    assert new["day"] == "2099-04-08" and "4月8日" in review(new)["evidence"]["quote"]
    assert edit(new, 409)["matches"] == [m]
    for command in ("确认", "改期"):
        r = client.post(
            "/internal/qq",
            headers={"Authorization": "Bearer qq"},
            json=dict(
                uid="me",
                id=command,
                text=command
                + " "
                + str(new["id"])
                + (" 2099-04-09" if command == "改期" else ""),
            ),
        )
        if command == "确认":
            assert r.status_code == 200 and "保留" in r.json["reply"]
        else:
            assert r.status_code == 400, r.get_json()
            with closing(connect()) as c:
                assert c.execute(
                    "SELECT status FROM diagnostics WHERE trace=?",
                    (r.headers["X-Trace-ID"],),
                ).fetchone()[0] == "请求失败"
    resolution = dict(reviewed=[[old["id"], old["version"]]], supersede=[old["id"]])
    with closing(connect()) as c, c:
        c.execute("UPDATE records SET version=version+1 WHERE id=?", (old["id"],))
    latest = edit(new, 409, **resolution)["matches"][0]
    assert active(rows()[1], today())
    resolution["reviewed"][0][1] = latest["version"]
    edit(new, **resolution)
    edit(new, 409, **resolution)
    assert [r["day"] for r in rows() if r["kind"] == "任务" and active(r, today())] == [
        "2099-04-08"
    ]
    assert get("source/1")["body"] == text
    d = post(
        "plans/draft", day="2099-03-29", windows=[dict(start="10:00", end="15:00")]
    )
    assert [t["origin"]["deadline"] for t in d["items"]] == ["2099-04-08"]
    assert "重复" in upload("另一个文件.txt", "我住杭州。".encode())
    duplicate = rows()[0]
    edit(duplicate, state="已失效")
    post("chat", text="我搬到成都", mode="save")
    assert rows()[0]["state"] == "已确认" and not review(rows()[0])["matches"]
    assert not active(next(r for r in rows() if r["id"] == fact["id"]), today())
    book = Workbook()
    book.active.title = "日程"
    book.active["A8"] = "开会时间为2099-05-09"
    xlsx = io.BytesIO()
    book.save(xlsx)
    upload("月历.xlsx", xlsx.getvalue())
    source = rows()[0]
    assert "日程 · 第8行" in review(source)["evidence"]["location"]
    post("forget/" + str(source["source"]))
    with closing(connect()) as c:
        assert not c.execute(
            "SELECT * FROM evidence WHERE record=?", (source["id"],)
        ).fetchone()
        assert not c.execute("pragma foreign_key_check").fetchall()
        assert c.execute("pragma user_version").fetchone()[0] == 10
    upload("一.txt", "摄影赛报名截止日期为2099年6月1日".encode())
    upload("二.txt", "摄影赛报名截止日期延期至2099年6月8日".encode())
    newer, prior = rows()[:2]
    match = review(newer)["matches"][0]
    assert match["state"] == "已确认" and match["id"] == prior["id"]
    edit(newer, reviewed=[[prior["id"], 1]], supersede=[prior["id"]])
    assert not active(rows()[1], today()) and rows()[0]["state"] == "已确认"
    edit(prior, 409)
    import zipfile

    doc = io.BytesIO()
    with zipfile.ZipFile(doc, "w") as z:
        z.writestr(
            "word/document.xml",
            "<document><p>注意事项</p><p>面试时间2099年12月21日</p></document>",
        )
    upload("面试.docx", doc.getvalue())
    assert review(rows()[0])["evidence"]["location"].startswith("第 2 段")
    from unittest.mock import Mock

    with patch(
        "documents.PdfReader",
        return_value=Mock(
            pages=[
                Mock(extract_text=lambda: "page one"),
                Mock(extract_text=lambda: "资料领取截止2099年5月30日"),
            ]
        ),
    ):
        upload("领取.pdf", b"mock text pdf")
        assert review(rows()[0])["evidence"]["location"].startswith("第 2 页")
    assert locate("原始资料", {"quote": "模型改写", "title": "摘要"})[1] == 0
    assert local_items("报名截止2099年2月30日")[0]["day"] == ""
    with (
        patch("assistant_service.has_key", return_value=True),
        patch(
            "assistant_service.model",
            return_value={
                "records": [
                    dict(
                        title="偏好跑步",
                        kind="偏好",
                        sensitive=False,
                        quote="不存在的证据",
                    )
                ]
            },
        ),
    ):
        post("chat", text="我每周去体育场锻炼", mode="save")
        assert (
            rows()[0]["state"] == "待确认"
            and not review(rows()[0])["evidence"]["quote"]
        )
print(
    "PASS migration, offline messages and files, citation positions, duplicates, conflicting deadlines, QQ and stale review, planning, deletion"
)
