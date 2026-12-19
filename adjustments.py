"""Local retrospective, proposals and transactional rescheduling."""

import json
import re
from datetime import date, datetime, timedelta
from flask import Blueprint, request, jsonify
from werkzeug.exceptions import Conflict
import memory as mem
from audit_store import operation
from database import db
from personality import allowed
from planner import (
    calendar,
    clock,
    earliest,
    event_range,
    fit,
    interval,
    preferred_slots,
    preference,
    subtract,
    windows,
    SPAN,
)

adjustments_api = Blueprint("adjustments", __name__, url_prefix="/api/adjustments")


@adjustments_api.errorhandler(Conflict)
def conflict(error):
    return jsonify(error=error.description), 409


def eligible(r):
    return (
        r["kind"] in ("任务", "日程")
        and r["state"] in ("已确认", "已完成")
        and mem.active(r, mem.today())
        and allowed(r["title"])
    )


def due_time(r):
    span = event_range(r["title"])
    return r["day"] + "T" + (clock(span[1]) if span else "23:59")


def snapshot(r):
    return {k: r[k] for k in ("title", "day", "state", "completed", "version")}


def retrospective():
    stamp = mem.now()[:16]
    rows = {
        r["id"]: r
        for r in db().execute("SELECT * FROM records WHERE kind IN ('任务','日程')")
        if eligible(r)
    }
    history = []
    for h in db().execute("SELECT * FROM adjustments WHERE undone='' ORDER BY id DESC"):
        r = rows.get(h["record"])
        if not r:
            continue
        before = json.loads(h["before_json"])
        if not allowed(before["title"]):
            continue
        child = rows.get(h["child"])
        available = r["version"] == h["version"] and (
            h["action"] != "拆分"
            or bool(child and child["version"] == h["child_version"])
        )
        history.append(
            dict(
                id=h["id"],
                record=h["record"],
                action=h["action"],
                stamp=h["stamp"],
                before=before,
                available=available,
                child=h["child"],
            )
        )
    items = []
    links = {}
    for link in db().execute("SELECT * FROM plan_links WHERE origin IS NOT NULL"):
        event = rows.get(link["event"])
        if event and event["state"] == "已确认":
            links.setdefault(link["origin"], []).append(event["id"])
    for r in rows.values():
        if not r["day"] and not r["completed"]:
            continue
        done = r["state"] == "已完成"
        due = due_time(r) if r["day"] else ""
        if done:
            status = (
                ("逾期完成" if r["completed"][:16] > due else "按时完成")
                if due and r["completed"]
                else "已完成"
            )
        else:
            status = "已错过" if due and due < stamp else "待完成"
        length = duration(r)
        hint = ""
        if status == "已错过":
            if links.get(r["id"]):
                hint = "已有相关日程，请先核对进度，再决定是否顺延。"
            elif length >= 60:
                hint = f"预计 {length} 分钟。可拆成 {length // 2} 和 {length - length // 2} 分钟两段。"
            else:
                hint = f"建议找一段连续的 {length} 分钟空档顺延。"
        items.append(
            dict(
                id=r["id"],
                status=status,
                duration=length,
                suggestion=hint,
                linked=links.get(r["id"], []),
            )
        )
    today = date.fromisoformat(mem.today())
    return dict(
        stamp=stamp,
        items=items,
        history=history,
        week=(today - timedelta(days=today.weekday())).isoformat(),
    )


def payload():
    obj = request.get_json()
    if not isinstance(obj, dict) or type(obj.get("id")) != int:
        raise ValueError("请选择记录")
    return obj


def record(obj):
    row = db().execute("SELECT * FROM records WHERE id=?", (obj["id"],)).fetchone()
    if (
        not row
        or type(obj.get("version")) != int
        or row["version"] != obj["version"]
        or not eligible(row)
    ):
        raise Conflict("记录已变化或已失效，请刷新复盘")
    return row


def duration(r):
    span = event_range(r["title"])
    if span:
        return span[1] - span[0]
    match = re.search(r"(?<!\d)(\d{1,3})\s*(分钟|小时)", r["title"])
    if match:
        return int(match[1]) * (60 if match[2] == "小时" else 1)
    return 30


def lengths(obj):
    n = obj.get("duration")
    if type(n) != int or not 1 <= n <= 1439:
        raise ValueError("请填写 1 至 1439 分钟")
    if obj.get("action") == "顺延":
        return [n]
    if obj.get("action") != "拆分" or n < 2:
        raise ValueError("拆分至少需要 2 分钟")
    return [n // 2, n - n // 2]


def day_value(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("请选择日期")
    return date.fromisoformat(value)


def available(r, day, base):
    if not mem.active(r, day):
        return [], ["超出记录有效期"], ""
    slots = subtract(base, 0, ((earliest(day) + 4) // 5) * 5)
    if r["day"] == day and (span := event_range(r["title"])):
        slots = subtract(slots, 0, span[1])
    busy, warnings = calendar(day, exclude=(r["id"],))
    for a, b, *_ in busy:
        slots = subtract(slots, a, b)
    prefs = [
        p
        for p in db().execute(
            "SELECT title,source,since,expires,state FROM records WHERE kind='偏好' AND state='已确认' ORDER BY updated DESC,id DESC"
        )
        if mem.active(p, day) and allowed(p["title"])
    ]
    slots = preferred_slots(slots, prefs, warnings)
    return slots, warnings, preference(prefs)[0]


def options(obj, r):
    if r["state"] != "已确认" or not r["day"]:
        raise ValueError("只可调整已确认且有日期的未完成安排")
    start = day_value(obj.get("day"))
    if start.isoformat() < max(r["day"], mem.today()):
        raise ValueError("不能顺延到今天或原安排之前")
    if start > date.max - timedelta(days=6):
        raise ValueError("日期超出范围")
    return start, windows(obj), lengths(obj)


@adjustments_api.post("/preview")
def preview():
    return jsonify(**suggest_adjustment(payload()))


def suggest_adjustment(obj):
    r = record(obj)
    start, base, parts = options(obj, r)
    proposals = []
    messages = []
    for offset in range(7):
        day = (start + timedelta(days=offset)).isoformat()
        slots, warnings, part = available(r, day, base)
        messages.extend(day + " · " + w for w in warnings)
        while len(proposals) < len(parts):
            size = parts[len(proposals)]
            x = fit(slots, size, part) if part else None
            if x is None:
                x = fit(slots, size, "")
            if x is None:
                break
            proposals.append(dict(day=day, start=clock(x), end=clock(x + size)))
            slots = subtract(slots, 0, x + size + 10)
        if len(proposals) == len(parts):
            break
    if len(proposals) != len(parts):
        raise ValueError("未来七天内没有足够空闲时间，请修改时段、时长或尝试拆分")
    return dict(slots=proposals, warnings=messages)


def checked_slots(obj, r):
    start, base, parts = options(obj, r)
    slots = obj.get("slots")
    if not isinstance(slots, list) or len(slots) != len(parts):
        raise ValueError("请先生成建议")
    previous = None
    for size, s in zip(parts, slots):
        if not isinstance(s, dict):
            raise ValueError("时段无效")
        day = day_value(s.get("day"))
        a, b = interval(s.get("start"), s.get("end"))
        if not start <= day <= start + timedelta(days=6) or b - a != size:
            raise ValueError("请在建议的七天内选择匹配时长的时段")
        if previous and (day, a) < previous:
            raise ValueError("第二段必须排在第一段之后")
        free, _, _ = available(r, s["day"], base)
        if not any(l <= a < b <= u for l, u in free):
            raise Conflict("时段已占用、已过去或不满足空闲条件，请重新生成")
        previous = (day, b)
    return slots


def replace_record(r, title, day, state, completed):
    db().execute(
        """UPDATE records SET title=?,day=?,state=?,completed=?,updated=?,version=version+1 WHERE id=?""",
        (title, day, state, completed, mem.now(), r["id"]),
    )


def schedule(r, slots):
    plain = SPAN.sub("", r["title"]).strip() or r["kind"]

    def label(i):
        s = slots[i]
        prefix = f"{s['start']}–{s['end']} "
        text = prefix + (f"（{i + 1}/2）" if len(slots) > 1 else "") + plain
        if len(text) > 2000 or not allowed(text):
            raise ValueError("调整后标题超长或包含禁记词")
        return text

    replace_record(r, label(0), slots[0]["day"], "已确认", "")
    if len(slots) == 1:
        return None
    stamp = mem.now()
    child = (
        db()
        .execute(
            """INSERT INTO records(source,kind,title,day,state,tags,since,expires,created,updated)
       VALUES(?,?,?,?,'已确认',?,?,?,?,?)""",
            (
                r["source"],
                r["kind"],
                label(1),
                slots[1]["day"],
                r["tags"],
                r["since"],
                r["expires"],
                stamp,
                stamp,
            ),
        )
        .lastrowid
    )
    db().execute(
        """INSERT INTO plan_links(token,event,origin)
       SELECT 'split:'||lower(hex(randomblob(16))),?,origin FROM plan_links WHERE event=?""",
        (child, r["id"]),
    )
    return child


@adjustments_api.post("/apply")
def apply():
    with db():
        db().execute("BEGIN IMMEDIATE")
        return jsonify(**apply_adjustment(payload()))


@operation("用户", "确认复盘调整", "locked")
def apply_adjustment(obj):
    r = record(obj)
    op = obj.get("action")
    child = None
    if op == "完成":
        value = obj.get("completed")
        if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d", value
        ):
            raise ValueError("请填写实际完成时间")
        if value > mem.now()[:16]:
            raise ValueError("实际完成时间不能在未来")
        completed = (
            datetime.fromisoformat(value).isoformat(timespec="seconds") + "+08:00"
        )
        replace_record(r, r["title"], r["day"], "已完成", completed)
    elif op == "重开":
        if r["state"] != "已完成":
            raise ValueError("任务尚未完成")
        replace_record(r, r["title"], r["day"], "已确认", "")
    else:
        child = schedule(r, checked_slots(obj, r))
    key = (
        db()
        .execute(
            """INSERT INTO adjustments(record,action,stamp,before_json,version,child,child_version)
      VALUES(?,?,?,?,?,?,?)""",
            (
                r["id"],
                op,
                mem.now(),
                json.dumps(snapshot(r), ensure_ascii=False),
                r["version"] + 1,
                child,
                1 if child else None,
            ),
        )
        .lastrowid
    )
    mem.index_records(db())
    return dict(id=key, child=child)


@adjustments_api.post("/undo")
def undo():
    with db():
        db().execute("BEGIN IMMEDIATE")
        return jsonify(**undo_adjustment(payload()))


@operation("用户", "撤回复盘调整", "locked")
def undo_adjustment(obj):
    h = (
        db()
        .execute("SELECT * FROM adjustments WHERE id=? AND undone=''", (obj["id"],))
        .fetchone()
    )
    if not h:
        raise Conflict("调整不存在或已撤回")
    r = record(dict(id=h["record"], version=h["version"]))
    prev = json.loads(h["before_json"])
    if not allowed(prev["title"]):
        raise ValueError("原始内容包含禁记词")
    if h["action"] == "拆分":
        child = record(dict(id=h["child"], version=h["child_version"]))
        db().execute("DELETE FROM records WHERE id=?", (child["id"],))
    if (
        prev["state"] == "已确认"
        and prev["day"] >= mem.today()
        and (span := event_range(prev["title"]))
    ):
        if any(
            a < span[1] and span[0] < b
            for a, b, *_ in calendar(prev["day"], exclude=(r["id"],))[0]
        ):
            raise Conflict("原时段已被其他安排占用，请先处理冲突")
    replace_record(r, prev["title"], prev["day"], prev["state"], prev["completed"])
    db().execute("UPDATE adjustments SET undone=? WHERE id=?", (mem.now(), h["id"]))
    # Unlock the preceding change only if no unrelated edit intervened.
    db().execute(
        "UPDATE adjustments SET version=? WHERE record=? AND version=? AND undone=''",
        (r["version"] + 1, r["id"], prev["version"]),
    )
    db().execute(
        "UPDATE adjustments SET child_version=? WHERE child=? AND child_version=? AND undone=''",
        (r["version"] + 1, r["id"], prev["version"]),
    )
    mem.index_records(db())
    return dict(restored=r["id"])
