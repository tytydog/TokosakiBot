"""Local cognition tests using only synthetic records and conversation text."""

import tempfile, sys, os, json
from pathlib import Path
from contextlib import closing
from datetime import date, timedelta
from unittest.mock import patch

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
            "DROP TABLE insights; DROP TABLE memory_priority; PRAGMA user_version=8;"
        )
    from app import app
    import memory as mem

    client = app.test_client()
    h = {"Authorization": "Bearer test"}

    def get(path="cognition"):
        r = client.get("/api/" + path, headers=h)
        assert r.status_code == 200, r.get_json()
        return r.get_json()

    def post(path, status=200, **data):
        res = client.post("/api/" + path, headers=h, json=data)
        assert res.status_code == status, (res.status_code, res.get_json())
        return res.get_json()

    def add(kind, title, **fields):
        post("memory", kind=kind, title=title, **fields)
        return get("data")["records"][0]

    def search(q):
        with closing(connect()) as c:
            return mem.search(c, q)

    def send(text, sid="one", mode="ask"):
        r = client.post(
            "/api/stream",
            headers=h,
            json=dict(session=sid, text=text, mode=mode, job="memory-900"),
        )
        assert json.loads(r.data.splitlines()[-1]).get("done"), r.data

    assert client.get("/api/cognition").status_code == 403
    a = add("笔记", "春游方案甲")
    b = add("笔记", "春游方案乙")
    post("cognition/priority", id=a["id"], version=1, level=3)
    assert search("春游方案")[0]["id"] == a["id"]
    post("cognition/priority", 409, id=a["id"], version=2, level=1)
    with closing(connect()) as c, c:
        assert c.execute("pragma user_version").fetchone()[0] == 10
        c.execute(
            "INSERT INTO records(source,kind,title,day,state,created,updated) VALUES(?,'笔记','春游方案甲','','已确认',?,?)",
            (b["source"], mem.now(), mem.now()),
        )
    assert len([r for r in search("春游方案甲") if r["title"] == "春游方案甲"]) == 1
    assert len(search("春游方案甲")[0]["sources"]) == 2
    assert any(len(c["members"]) == 2 for c in get()["cards"])
    person = add("人物", "林同学", tags="科普小组")
    project = add("项目", "海洋研究", tags="科普小组")
    event = add("经历", "和林同学野外采样")
    assert set(get()["links"]["科普小组"]) == {person["id"], project["id"]}
    assert event["id"] in get()["links"]["林同学"]
    assert any(
        r["id"] == project["id"] and "关联" in r["reason"] for r in search("林同学")
    )
    city = add("个人信息", "我住苏州", topic="城市")
    new = add("个人信息", "我住宁波", topic="城市")
    post("record/" + str(new["id"]), **(new | dict(state="已确认", replace=True)))
    assert get()["timeline"]["城市"] == [city["id"], new["id"]]
    assert not any(x["id"] == city["id"] for x in search("城市"))
    seen = []

    def collect(payload):
        seen.append(payload)
        yield "模拟回答"

    with patch("conversations.stream_text", collect):
        send("我给研究项目取名叫蓝风铃")
        for i in range(7):
            send("后续讨论第" + str(i) + "轮")
        send("研究项目叫什么")
        assert len(seen[-1]["recent"]) == 6 and "蓝风铃" in str(seen[-1]["earlier"])
        send("研究项目叫什么", "other")
        assert not seen[-1]["earlier"]
        send("研究项目叫什么", mode="temporary")
        assert not seen[-1]["earlier"]
        second = post("personas", action="create", config={"name": "第二角色"})["id"]
        post("personas", action="activate", id=second, revision=1)
        send("研究项目叫什么")
        assert not seen[-1]["earlier"] and "蓝风铃" not in str(get()["summaries"])
        post("personas", action="activate", id=1, revision=1)
        assert "蓝风铃" in str(get()["summaries"])
        post("settings", blocked="蓝风铃", retention=30)
        send("研究项目叫什么")
        assert "蓝风铃" not in str(seen[-1]["earlier"]) and "蓝风铃" not in str(get())
        post("settings", blocked="", retention=30)
        post("sessions/one", delete=True)
        assert "蓝风铃" not in str(get())
        for sid in ("apple", "pear"):
            send("我喜欢散步看日落", sid)
        obs = get()["suggestions"][0]
        assert len(obs["evidence"]) == 2
        post("cognition/decision", key=obs["key"], action="dismiss")
        assert not get()["suggestions"]
    day = date.fromisoformat(mem.today())
    for n in range(3):
        d = (day - timedelta(days=n + 1)).isoformat()
        add("日程", "09:00–10:00 练习", day=d)
        evening = add("日程", "19:00–20:00 练习", day=d)
        post(
            "adjustments/apply",
            action="完成",
            id=evening["id"],
            version=1,
            completed=d + "T19:55",
        )
        if n < 2:
            assert not get()["suggestions"]
    obs = get()["suggestions"][0]
    assert "晚上" in obs["title"] and "3/3" in obs["reason"]
    assert not [r for r in get("data")["records"] if r["kind"] == "偏好"]
    extra = add("日程", "09:00–10:00 练习", day=(day - timedelta(days=5)).isoformat())
    post("cognition/decision", 409, key=obs["key"], action="accept")
    add("任务", "复习数学")

    def plan():
        return post(
            "plans/draft",
            day=(day + timedelta(days=1)).isoformat(),
            windows=[dict(start="09:00", end="21:00")],
        )["items"][0]["start"]

    assert plan() == "09:00"
    obs = get()["suggestions"][0]
    rid = post(
        "cognition/decision", key=obs["key"], action="accept", title="喜欢晚上安排任务"
    )["id"]
    assert plan() == "18:00"
    assert any(r["id"] == rid and r["trust"] == "已确认的观察" for r in get()["cards"])
    post("cognition/decision", 409, key=obs["key"], action="accept")
    post("forget/" + str(a["source"]))
    with closing(connect()) as c:
        assert not c.execute("select * from memory_priority").fetchall()
        assert not c.execute("pragma foreign_key_check").fetchall()
print(
    "PASS v8 upgrade, source grouping, ranking, associations, changes, grounded summaries, deletion, thresholds, confirmation and scheduling"
)
