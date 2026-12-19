"""Owner-visible change history. Restores create fresh, audited revisions."""

import json
import re
import time
from datetime import date, timedelta

from flask import Blueprint, jsonify, request

import memory as mem
from audit_store import FIELDS, operation
from chat_memory import SECRET
from database import db, set_value, setting
from organizer import comparisons
from personality import allowed, current

audit_api = Blueprint("audit", __name__, url_prefix="/api/audit")
LABELS = {
    "title": "内容",
    "kind": "类别",
    "day": "日期",
    "state": "状态",
    "topic": "属性",
    "tags": "标签",
    "since": "生效日",
    "expires": "截止有效日",
    "completed": "完成时间",
    "level": "重要性",
}
LEVELS = {None: "自动", 1: "一般", 2: "关注", 3: "重要"}
RESTORABLE = {"memory", "background", "priority"}
PAGE = 6


def safe(text):
    return bool(text and allowed(text) and not SECRET.search(text))


def number(value):
    if not re.fullmatch(r"#?[1-9][0-9]{0,15}", str(value)):
        raise ValueError("请填写有效的审计编号，例如 /审计详情 12。")
    return int(str(value).lstrip("#"))


def find_event(eid):
    r = db().execute("SELECT * FROM audit_log WHERE id=?", (eid,)).fetchone()
    if not r:
        raise ValueError("没有找到这条审计记录。")
    return r


def group(row):
    return (
        db()
        .execute("SELECT * FROM audit_log WHERE batch=? ORDER BY id", (row["batch"],))
        .fetchall()
    )


def masked(r):
    if r["erased"]:
        return True
    if r["source"] is None:
        return False
    if r["action"] in ("手动调级", "自动调级"):
        snapshot = rating_subject(r)
        if snapshot is not None and not safe(snapshot["new_value"]):
            return True
    return (
        not safe(r["new_value"])
        or (r["action"] == "修改" and not r["old_value"])
        or (r["old_value"] is not None and not safe(r["old_value"]))
    )


def rating_subject(r):
    # A subsequent rename must not rewrite the subject of a historical rating.
    return (
        db()
        .execute(
            """SELECT new_value FROM audit_log WHERE target=? AND source=? AND id<?
           AND action IN ('新增','修改') AND erased=0 ORDER BY id DESC LIMIT 1""",
            (r["target"], r["source"], r["id"]),
        )
        .fetchone()
    )


def diff(r):
    if masked(r):
        return "内容已清除" if r["erased"] else "受保护内容"
    if r["source"] is None:
        if r["new_value"] is not None:
            values = {
                "yes": "开启",
                "no": "关闭",
                "manual": "手动",
                "semi": "半自动",
                "auto": "自动",
            }
            return " → ".join(
                values.get(v, v or "默认") for v in (r["old_value"], r["new_value"])
            )
        return r["reason"]
    old, new = json.loads(r["old_value"] or "{}"), json.loads(r["new_value"])
    parts = []
    for k, label in LABELS.items():
        if k not in new or old.get(k) == new[k] or (not old and not new[k]):
            continue

        def display(v):
            return LEVELS.get(v, "自动") if k == "level" else v or "空"

        parts.append(
            label
            + " "
            + (str(display(old.get(k))) + " → " if old else "")
            + str(display(new[k]))
        )
    if "level" in new:
        snapshot = rating_subject(r)
        parts.insert(
            0,
            json.loads(snapshot["new_value"])["title"]
            if snapshot
            else f"记忆 {r['target']}",
        )
    if "title" in new and new["title"] == old.get("title"):
        parts.insert(0, new["title"])
    return " · ".join(parts) or "更新版本"


def summarize(r):
    reason = r["reason"]
    if r["policy"] == "memory" and not masked(r):
        after = json.loads(r["new_value"])
        if r["action"] == "新增":
            if after["state"] == "待确认":
                reason += "，内容尚未核实或存在冲突，暂未采用"
            elif after["state"] == "已确认" and r["actor"] != "用户":
                reason += "，原文可定位且通过冲突检查"
        elif (
            r["action"] == "修改"
            and after.get("expires")
            and after["expires"] < mem.today()
        ):
            reason += "，旧值保留为历史"
    return dict(
        id=r["id"],
        stamp=r["stamp"],
        actor=r["actor"],
        channel=r["channel"],
        action=r["action"],
        reason=reason,
        text=diff(r),
        record=r["target"] if r["source"] else None,
        undone_by=r["undone_by"],
        undo_of=r["undo_of"],
        erased=bool(r["erased"]),
    )


def search(query="", page=1, limit=PAGE):
    conditions = []
    values = []
    terms = []
    for word in query.split():
        if word in ("用户", "系统", "AI", "ai", "QQ", "网页"):
            col = "channel" if word in ("QQ", "网页") else "actor"
            conditions.append(col + "=?")
            values.append(word.upper())
        elif word in ("今天", "昨天", "近7天") or re.fullmatch(
            r"\d{4}-\d\d-\d\d", word
        ):
            try:
                day = (
                    date.fromisoformat(mem.today())
                    - timedelta(days={"今天": 0, "昨天": 1, "近7天": 6}[word])
                    if word in ("今天", "昨天", "近7天")
                    else date.fromisoformat(word)
                )
            except ValueError:
                raise ValueError("日期无效。") from None
            conditions.append("stamp>=?" if word == "近7天" else "stamp LIKE ?")
            values.append(day.isoformat() + ("" if word == "近7天" else "%"))
        elif word == "记忆":
            conditions.append("source IS NOT NULL")
        else:
            terms.append(word.casefold())
    if not 1 <= page <= 10000 or len(query) > 120:
        raise ValueError("请缩短查询条件或检查页码。")
    sql = (
        "SELECT * FROM audit_log"
        + (" WHERE " + " AND ".join(conditions) if conditions else "")
        + " ORDER BY id DESC"
    )
    offset = (page - 1) * limit
    rows = []
    if not terms:
        sql += " LIMIT ? OFFSET ?"
        values.extend([limit + 1, offset])
        offset = 0
    for r in db().execute(sql, values):
        item = summarize(r)
        if terms:
            text = (" ".join([item["text"], item["action"], item["reason"]])).casefold()
            if not all(t in text for t in terms):
                continue
        if offset:
            offset -= 1
            continue
        rows.append(item)
        if len(rows) > limit:
            break
    return dict(items=rows[:limit], more=len(rows) > limit, page=page)


def origin(r):
    if masked(r) or not r["source"]:
        return {}
    result = {}
    if r["turn"]:
        turn = (
            db()
            .execute("SELECT question FROM turns WHERE id=?", (r["turn"],))
            .fetchone()
        )
        if turn and safe(turn[0]):
            result["question"] = turn[0][:500]
    source = (
        db()
        .execute(
            """SELECT s.name,s.body,e.start_pos,e.end_pos FROM sources s
        LEFT JOIN evidence e ON e.record=? WHERE s.id=?""",
            (r["target"], r["source"]),
        )
        .fetchone()
    )
    if source and safe(source["body"]) and safe(source["name"]):
        result["source"] = r["source"]
        result["name"] = source["name"]
        start, end = source["start_pos"], source["end_pos"]
        if end and end > start:
            result["quote"] = source["body"][start:end][:500]
        if source["name"] in ("自动观察", "观察确认"):
            result["quote"] = source["body"][:500]
    return result


def check(rows):
    if any(r["undone_by"] for r in rows):
        raise ValueError("这次操作已经撤销。")
    if any(r["erased"] or masked(r) for r in rows):
        raise ValueError("包含已清除或受保护的内容，无法撤销。")
    if any(
        r["policy"] not in RESTORABLE or not r["source"] or r["undo_of"] for r in rows
    ):
        raise ValueError(
            "此操作不支持审计撤销。复盘调整请用「撤回调整」，排程请用「撤回排程」。"
        )
    ids = {r["target"] for r in rows}
    for r in rows:
        record = (
            db()
            .execute(
                "SELECT * FROM records WHERE id=? AND source=?",
                (r["target"], r["source"]),
            )
            .fetchone()
        )
        after = json.loads(r["new_value"])
        if not record or record["version"] != after["version"]:
            raise ValueError("记录已变化，未覆盖后续修改。")
        if (
            db()
            .execute(
                "SELECT 1 FROM audit_log WHERE target=? AND source=? AND id>? AND batch!=? AND erased=0 AND policy!='rank'",
                (r["target"], r["source"], r["id"], r["batch"]),
            )
            .fetchone()
        ):
            raise ValueError("此后已有其他修改，未撤销。")
        if r["action"] == "手动调级":
            level = (
                db()
                .execute(
                    "SELECT level FROM memory_priority WHERE record=?", (r["target"],)
                )
                .fetchone()
            )
            if (level[0] if level else None) != after["level"]:
                raise ValueError("重要性已被更改。")
            continue
        if any(record[k] != after[k] for k in FIELDS):
            raise ValueError("记录已变化，未覆盖后续修改。")
        if (
            db()
            .execute(
                "SELECT 1 FROM plan_links WHERE event=? OR origin=?",
                (record["id"], record["id"]),
            )
            .fetchone()
        ):
            raise ValueError("有关联的日历安排，请先核对排程。")
        if r["old_value"]:
            before = json.loads(r["old_value"])
            if before["state"] == "已确认":
                candidate = dict(record) | before
                if any(
                    m["id"] not in ids and m["state"] == "已确认"
                    for m in comparisons(candidate)
                ):
                    raise ValueError("恢复后会与现有记忆冲突，未做修改。")
                if before["kind"] == "日程" and before["day"] >= mem.today():
                    from planner import calendar, event_range

                    span = event_range(before["title"])
                    if any(
                        span is None or a < span[1] and b > span[0]
                        for a, b, *_ in calendar(before["day"], exclude=tuple(ids))[0]
                    ):
                        raise ValueError("原日程时段已有安排，未做修改。")


def details(eid):
    r = find_event(eid)
    rows = group(r)
    error = ""
    try:
        check(rows)
    except ValueError as exc:
        error = str(exc)
    return dict(
        **summarize(r),
        **origin(r),
        related=[summarize(t) for t in rows if t["id"] != eid],
        reversible=not error,
        limit=error,
    )


def restore(eid, confirmation=None):
    with db(), operation("用户", f"撤销审计 #{eid}", "locked", eid):
        db().execute("BEGIN IMMEDIATE")
        r = find_event(eid)
        if confirmation:
            token = json.loads(setting(confirmation) or "null")
            if not token or token[:2] != [eid, r["batch"]] or token[2] < time.time():
                raise ValueError("请先发送 /撤销 编号，核对范围后在 5 分钟内确认。")
            db().execute("DELETE FROM settings WHERE key=?", (confirmation,))
        rows = group(r)
        check(rows)
        for entry in reversed(rows):
            rid = entry["target"]
            before = json.loads(entry["old_value"] or "{}")
            if entry["action"] == "手动调级":
                if before["level"] is None:
                    db().execute("DELETE FROM memory_priority WHERE record=?", (rid,))
                else:
                    db().execute(
                        """INSERT INTO memory_priority VALUES(?,?) ON CONFLICT(record)
                        DO UPDATE SET level=excluded.level""",
                        (rid, before["level"]),
                    )
            elif before:
                fields = [
                    k for k in FIELDS if k not in ("created", "updated", "version")
                ]
                db().execute(
                    "UPDATE records SET "
                    + ",".join(k + "=?" for k in fields)
                    + ",updated=?,version=version+1 WHERE id=?",
                    [before[k] for k in fields] + [mem.now(), rid],
                )
            else:
                db().execute(
                    "UPDATE records SET state='已失效',updated=?,version=version+1 WHERE id=?",
                    (mem.now(), rid),
                )
                db().execute(
                    "UPDATE sources SET digest=NULL WHERE id=? AND NOT EXISTS (SELECT 1 FROM records WHERE source=? AND state!='已失效')",
                    (entry["source"], entry["source"]),
                )
        reversal = (
            db()
            .execute("SELECT max(id) FROM audit_log WHERE undo_of=?", (eid,))
            .fetchone()[0]
        )
        if not reversal:
            raise ValueError("未生成撤销记录，操作已取消。")
        db().execute(
            "UPDATE audit_log SET undone_by=? WHERE batch=?", (reversal, r["batch"])
        )
        mem.index_records(db())
    return f"已撤销 #{eid} 所在的操作，共处理 {len(rows)} 条。撤销记录 #{reversal}。"


@audit_api.get("")
def listing():
    return jsonify(
        search(
            request.args.get("q", "").strip(), request.args.get("page", 1, type=int), 15
        )
    )


@audit_api.get("/<int:eid>")
def detail(eid):
    return jsonify(details(number(eid)))


@audit_api.post("/<int:eid>/undo")
def undo(eid):
    return jsonify(reply=restore(number(eid)))


def natural(text):
    """Only explicit, whole-message requests; ordinary discussion is not an action."""
    value = text.strip(" 。？！?!")
    m = re.fullmatch(
        r"(?:帮我|请|看看)?(?:你)?(今天|昨天|近7天|最近)(?:你)?(?:都)?(?:修改|改动|更新|新增|更改|改)了哪些记忆",
        value,
    )
    if m:
        return "/审计 记忆 " + ("" if m[1] == "最近" else m[1])
    if value in (
        "为什么记住这件事",
        "为什么记住了这件事",
        "你为什么记住这件事",
        "为什么记住它",
        "为什么记住这条记忆",
    ):
        return "/为什么"
    if value in (
        "撤销刚才的修改",
        "撤销刚才的记忆修改",
        "撤销上次记忆修改",
        "撤回刚才的记忆修改",
    ):
        return "/撤销"
    return text


def line(item):
    status = " · 已撤销" if item["undone_by"] else ""
    return f"#{item['id']} {item['stamp'][:16].replace('T', ' ')} {item['actor']} · {item['action']}{status}\n{item['text'][:115]}"


def latest(term):
    if re.fullmatch(r"#?\d+", term):
        return number(term)
    items = search("记忆 " + term, limit=PAGE)["items"]
    if not items:
        raise ValueError("从启用审计后没有找到相应记忆的变更。")
    return items[0]["id"]


def command(name, arg, qq, temporary):
    try:
        if name == "审计":
            match = re.search(r"(?:^|\s)第(\d{1,5})页$", arg)
            page = int(match[1]) if match else 1
            query = arg[: match.start()].strip() if match else arg
            data = search(query, page)
            if not data["items"]:
                return "没有匹配的审计记录。"
            lines = [line(i) for i in data["items"]]
            if data["more"]:
                lines.append(f"下一页 /审计 {query} 第{page + 1}页")
            return "\n".join(lines) + "\n查看前后变化请发 /审计详情 编号"
        key = f"audit_confirm:{'qq' if qq else 'web'}:{current()['persona']}"
        if name == "取消撤销":
            with db():
                db().execute("DELETE FROM settings WHERE key=?", (key,))
            return "已取消撤销预览，记忆没有变化。"
        if name == "确认撤销":
            if temporary:
                return "临时对话不能撤销记忆。"
            return restore(number(arg), key)
        eid = number(arg) if name == "审计详情" else latest(arg)
        info = details(eid)
        if name == "撤销":
            if temporary:
                return "临时对话不能撤销记忆。"
            if not info["reversible"]:
                return info["limit"]
            batch = find_event(eid)["batch"]
            with db():
                set_value(key, json.dumps([eid, batch, time.time() + 300]))
            rows = [info] + info["related"]
            lines = [
                f"即将撤销同一次操作的 {len(rows)} 条变更。新增项会失效，修改项恢复原值。"
            ]
            lines.extend(line(t) for t in rows[:5])
            if len(rows) > 5:
                lines.append("这里只列出前五条，请在网页审计详情中查看完整范围。")
            lines.append(
                f"记忆尚未改动。确定请在 5 分钟内发送 /确认撤销 {eid}，或发送 /取消撤销。"
            )
            return "\n".join(lines)
        lines = [
            f"#{eid} {info['stamp'][:16].replace('T', ' ')} {info['channel']} · {info['actor']} · {info['action']}",
            info["text"][:450],
            "原因 · " + info["reason"],
        ]
        if info.get("question"):
            lines.append("触发消息 · " + info["question"][:220])
        if info.get("quote") and info["quote"] != info.get("question"):
            lines.append("来源原文 · " + info["quote"][:220])
        if info["related"]:
            lines.append(
                "同次操作 "
                + "、".join("#" + str(r["id"]) for r in info["related"][:20])
            )
        if info["undone_by"]:
            lines.append(f"已由 #{info['undone_by']} 撤销。")
        elif info["reversible"]:
            lines.append(f"预览撤销 /撤销 {eid}")
        else:
            lines.append(info["limit"])
        return "\n".join(lines)[:1460]
    except ValueError as exc:
        return str(exc)
