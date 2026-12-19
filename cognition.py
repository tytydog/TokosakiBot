"""Local cognition view. Derive observations on demand, promote repeated, consistent patterns."""

import hashlib, json, re
from collections import defaultdict
from datetime import date, timedelta
from flask import Blueprint, request, jsonify
from database import db, setting, set_value
from personality import allowed, current, bonds
from planner import event_range, clock
from assistant_service import prune
from chat_memory import SECRET, UNCERTAIN
from recall import grouped, connections, importance, LAYERS, trust, summary, phrases
import memory as mem
from audit_store import operation

cognition_api = Blueprint("cognition", __name__, url_prefix="/api/cognition")


def visible_rows():
    return [
        dict(r)
        for r in db().execute("""SELECT r.*,s.name,p.level priority,coalesce(a.hits,0) hits FROM records r JOIN sources s ON s.id=r.source
        LEFT JOIN memory_activity a ON a.record=r.id LEFT JOIN memory_priority p ON p.record=r.id ORDER BY r.id DESC""")
        if allowed(r["title"] + " " + r["topic"] + " " + r["tags"])
    ]


def chats(pid):
    groups = defaultdict(list)
    for r in db().execute(
        """SELECT t.id,t.question,t.stamp,t.session,t.channel FROM turns t
        LEFT JOIN scheduling_log l ON l.turn=t.id WHERE t.persona=? AND l.turn IS NULL ORDER BY t.id DESC""",
        (pid,),
    ):
        if allowed(r["question"]) and not SECRET.search(r["question"]):
            groups[r["session"]].append(r)
    return groups


def behavior(rows):
    groups = {name: [] for name in ("上午", "下午", "晚上")}
    first = (date.fromisoformat(mem.today()) - timedelta(days=29)).isoformat()
    for r in rows:
        if r["kind"] not in ("日程", "任务") or not first <= r["day"] <= mem.today():
            continue
        span = event_range(r["title"])
        if not span:
            continue
        start, end = span
        planned = r["day"] + "T" + clock(end)
        if planned >= mem.now()[:16]:
            continue
        ok = (
            r["state"] == "已完成"
            and bool(r["completed"])
            and r["completed"][:16] <= planned
        )
        name = "上午" if start < 720 else "下午" if start < 1080 else "晚上"
        groups[name].append(
            dict(id=r["id"], version=r["version"], day=r["day"], on_time=ok)
        )
    return [
        dict(period=k, total=len(v), done=sum(s["on_time"] for s in v), samples=v)
        for k, v in groups.items()
    ]


def observations(active, groups, pid, automatic=False):
    result = []
    existing = {r["title"] for r in active if r["kind"] == "偏好"}

    def propose(text, why, refs, scope):
        if text in existing or not allowed(text + why):
            return
        raw = json.dumps([scope, text, refs], sort_keys=True)
        key = hashlib.sha256(raw.encode()).hexdigest()
        if (
            db()
            .execute("SELECT 1 FROM insights WHERE fingerprint=?", (key,))
            .fetchone()
        ):
            return
        result.append(dict(key=key, title=text, reason=why, evidence=refs))

    stats = behavior(active)
    eligible = sorted(
        [s for s in stats if s["total"] >= 3], key=lambda s: s["done"] / s["total"]
    )
    if len(eligible) >= 2:
        best, worst = eligible[-1], eligible[0]
        if best["done"] / best["total"] - worst["done"] / worst["total"] >= 0.25:
            title = f"优先在{best['period']}安排任务"
            reason = f"近 30 天，{best['period']}按时完成 {best['done']}/{best['total']} 项，{worst['period']}为 {worst['done']}/{worst['total']} 项。记录可能不完整，这不能证明效率差异。"
            propose(title, reason, best["samples"] + worst["samples"], "calendar")
    repeated = defaultdict(dict)
    for sid, turns in groups.items():
        for t in turns:
            if re.search(
                r"[?？]|如果|假如|比如|举例|不再|假设|翻译|模拟", t["question"]
            ):
                continue
            for p in phrases(t["question"]):
                if len(p) > 90 or not re.match(
                    "我(?:平时|一直|比较|更|通常)?(?:喜欢|习惯|偏好|不喜欢)", p
                ):
                    continue
                key = re.sub(r"^我(?:平时|一直|比较|更|通常)", "我", p)
                bucket = (sid, t["stamp"][:10]) if sid == "qq" and automatic else sid
                repeated[key].setdefault(
                    bucket, dict(session=sid, turn=t["id"], day=t["stamp"][:10], text=p)
                )
    for text, refs in repeated.items():
        if len(refs) >= 2:
            propose(
                text,
                f"你在 {len(refs)} 个不同会话中提过相近的偏好。请核对是否仍然适用。",
                list(refs.values()),
                pid,
            )
    return stats, result


def active_set(rows):
    return [
        g[0]
        for g in grouped(
            [
                r
                for r in rows
                if mem.active(r, mem.today()) and r["state"] in ("已确认", "已完成")
            ]
        )
    ]


@cognition_api.get("")
def overview():
    prune()
    pid = current()["persona"]
    rows = visible_rows()
    active = active_set(rows)
    groups = chats(pid)
    stats, suggestions = observations(active, groups, pid)
    timeline = defaultdict(list)
    cards = []
    for group in grouped(rows):
        r = group[0]
        cards.append(
            dict(
                id=r["id"],
                layer=LAYERS.get(r["kind"], "资料"),
                level=importance(r),
                custom=bool(r["priority"]),
                trust=trust(r, mem.today()),
                members=[x["id"] for x in group],
            )
        )
        if r["topic"]:
            timeline[r["topic"]].append(r)
    history = {
        topic: [
            r["id"]
            for r in sorted(
                items, key=lambda t: (t["since"] or t["created"][:10], t["id"])
            )
        ]
        for topic, items in timeline.items()
        if len(items) > 1
    }
    summaries = [
        dict(
            session=sid,
            day=ts[0]["stamp"][:10],
            channel=ts[0]["channel"],
            count=len(ts),
            items=summary(ts),
        )
        for sid, ts in groups.items()
    ]
    references = {}
    if request.args.get("references") == "1":
        keys = (
            "id",
            "source",
            "title",
            "version",
            "created",
            "state",
            "since",
            "expires",
        )
        references["references"] = [{k: r[k] for k in keys} for r in rows]
    return jsonify(
        **references,
        cards=cards,
        links=connections(active),
        timeline=history,
        stats=stats,
        suggestions=suggestions,
        summaries=summaries,
        bonds=[b for b in bonds(pid) if allowed(b["body"])],
    )


@cognition_api.post("/priority")
def priority():
    data = request.get_json()
    if (
        not isinstance(data, dict)
        or type(data.get("level")) != int
        or data["level"] not in range(4)
    ):
        raise ValueError("重要性无效")
    with db():
        db().execute("BEGIN IMMEDIATE")
        if (
            not db()
            .execute(
                "SELECT 1 FROM records WHERE id=? AND version=?",
                (data.get("id"), data.get("version")),
            )
            .fetchone()
        ):
            return jsonify(error="记录已变更，请刷新"), 409
        keys = next(
            (
                [r["id"] for r in group]
                for group in grouped(visible_rows())
                if any(r["id"] == data["id"] for r in group)
            ),
            [],
        )
        if not keys:
            raise ValueError("记录不可用")
        if data["level"]:
            db().executemany(
                "INSERT INTO memory_priority VALUES(?,?) ON CONFLICT(record) DO UPDATE SET level=excluded.level",
                [(k, data["level"]) for k in keys],
            )
        else:
            db().executemany(
                "DELETE FROM memory_priority WHERE record=?", [(k,) for k in keys]
            )
    return jsonify(ok=True)


@cognition_api.post("/decision")
def decision():
    data = request.get_json()
    if not isinstance(data, dict) or data.get("action") not in ("accept", "dismiss"):
        raise ValueError("请选择确认或忽略")
    prune()
    with db():
        db().execute("BEGIN IMMEDIATE")
        pid = current()["persona"]
        active = active_set(visible_rows())
        _, proposals = observations(active, chats(pid), pid)
        obs = next((s for s in proposals if s["key"] == data.get("key")), None)
        if not obs:
            return jsonify(error="依据已更新或已处理，请刷新核对"), 409
        rid = None
        if data["action"] == "dismiss":
            db().execute(
                "INSERT OR IGNORE INTO insights VALUES(?,'dismiss',NULL)",
                ("skip:" + hashlib.sha256(obs["title"].encode()).hexdigest(),),
            )
        if data["action"] == "accept":
            title = str(data.get("title", obs["title"])).strip()
            if not 1 <= len(title) <= 300 or not allowed(title):
                raise ValueError("请核对内容长度和禁记词")
            if any(t["title"] == title and t["kind"] == "偏好" for t in active):
                raise ValueError("已有相同偏好")
            body = title + "\n用户确认 · " + obs["reason"]
            sid = (
                db()
                .execute(
                    "INSERT INTO sources(name,body,channel,digest) VALUES('观察确认',?,'网页',?)",
                    (body, "insight:" + obs["key"]),
                )
                .lastrowid
            )
            stamp = mem.now()
            rid = (
                db()
                .execute(
                    "INSERT INTO records(source,kind,title,day,state,created,updated) VALUES(?,'偏好',?,'','已确认',?,?)",
                    (sid, title, stamp, stamp),
                )
                .lastrowid
            )
            db().execute(
                "INSERT INTO evidence VALUES(?,?,?,'用户确认')", (rid, 0, len(title))
            )
            mem.index(db(), sid)
            mem.index_records(db())
        db().execute(
            "INSERT INTO insights VALUES(?,?,?)", (obs["key"], data["action"], rid)
        )
    return jsonify(id=rid)


@operation("系统", "根据多个日期的观察结果形成偏好", "background")
def learn_patterns():
    """At most once a day. Respect explicit preferences, dismissals and manual overrides."""
    if setting("auto") == "no" or setting("retention") == "0":
        return 0
    pid = current()["persona"]
    key = f"patterns:{pid}"
    if setting(key) == mem.today():
        return 0
    with db():
        db().execute("BEGIN IMMEDIATE")
        if setting(key) == mem.today():
            return 0
        set_value(key, mem.today())
        active = active_set(visible_rows())
        stats, proposals = observations(active, chats(pid), pid, automatic=True)
        prefs = [r["title"] for r in active if r["kind"] == "偏好"]
        count = 0
        for obs in proposals:
            title = obs["title"]
            refs = obs["evidence"]
            if "turn" in refs[0]:
                if (
                    len({r["day"] for r in refs}) < 3
                    or UNCERTAIN.search(title)
                    or SECRET.search(title)
                ):
                    continue
                subject = re.sub("^我(?:不喜欢|喜欢|习惯|偏好)", "", title)
                if len(subject) < 2 or any(subject in p for p in prefs):
                    continue
                reason = "在至少三个不同日期重复表达了相同偏好。"
            else:
                if any(re.search("早上|上午|下午|晚间|晚上|夜间", p) for p in prefs):
                    continue
                rates = [
                    s["done"] / s["total"]
                    for s in stats
                    if len({r["day"] for r in s["samples"]}) >= 5
                ]
                if len(rates) < 2 or max(rates) < 0.8 or max(rates) - min(rates) < 0.4:
                    continue
                if not any(
                    s["period"] in title
                    and s["total"]
                    and s["done"] / s["total"] == max(rates)
                    and len({r["day"] for r in s["samples"]}) >= 5
                    for s in stats
                ):
                    continue
                reason = obs["reason"]
            if (
                db()
                .execute(
                    "SELECT 1 FROM insights WHERE status='dismiss' AND fingerprint=?",
                    ("skip:" + hashlib.sha256(title.encode()).hexdigest(),),
                )
                .fetchone()
            ):
                continue
            stamp = mem.now()
            sid = (
                db()
                .execute(
                    "INSERT INTO sources(name,body,channel,digest) VALUES('自动观察',?,'本地',?)",
                    (title + "\n" + reason, "pattern:" + obs["key"]),
                )
                .lastrowid
            )
            rid = (
                db()
                .execute(
                    "INSERT INTO records(source,kind,title,day,state,created,updated) VALUES(?,'偏好',?,'','已确认',?,?)",
                    (sid, title, stamp, stamp),
                )
                .lastrowid
            )
            db().execute(
                "INSERT INTO evidence VALUES(?,?,?,'自动观察')", (rid, 0, len(title))
            )
            db().execute("INSERT INTO insights VALUES(?,'auto',?)", (obs["key"], rid))
            mem.index(db(), sid)
            prefs.append(title)
            count += 1
        if count:
            mem.index_records(db())
        return count
