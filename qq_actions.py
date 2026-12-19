"""Owner-only QQ follow-ups. Actions are parsed locally, never from model or attachment text."""

import hashlib
import json
import re
import time
from datetime import date, timedelta

from flask import g
from werkzeug.exceptions import Conflict

import adjustments as adj
import memory as mem
from audit_store import operation
from auto_review import reassess
from chat_memory import NO, SECRET, YES, describe, prompt_key, retire
from database import db, set_value, setting
from organizer import comparisons
from personality import allowed, current

KEY = "qq_action"
STALE = "内容有变化，这次没有操作。请重新查询后再选。"
CANCEL = NO | {"取消", "算了吧", "先不改", "暂时不用", "不用了", "先不管", "先不调整"}
HELP = """直接说「整理记忆」「看看待确认」「查看自动偏好」或「忘掉关于骑行的记忆」。
说「复盘一下」查看逾期事项，选中后可以说「已完成」「顺延到明天」「拆成两段」「换到下午」。看到具体时间后回复「确认调整」才会改动，也可以说「撤回调整」。"""


def save(kind, **data):
    set_value(
        KEY,
        json.dumps(
            dict(kind=kind, pid=current()["persona"], until=time.time() + 900, **data)
        ),
    )


def signature(rows):
    return hashlib.sha256(
        json.dumps(
            [
                [
                    r[k]
                    for k in (
                        "id",
                        "version",
                        "source",
                        "created",
                        "title",
                        "state",
                        "day",
                    )
                ]
                for r in rows
            ],
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def visible(r):
    return allowed(r["title"] + r["tags"] + r["topic"]) and not SECRET.search(
        r["title"]
    )


def fetch(rid):
    r = db().execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
    return r if r and visible(r) else None


def versions(rows):
    return dict(ids=[r["id"] for r in rows], sig=signature(rows))


def reload(data):
    rows = [fetch(i) for i in data["ids"]]
    if not all(rows) or signature(rows) != data["sig"]:
        raise ValueError(STALE)
    return rows


def choose(rows, mode):
    if not rows:
        return {
            "forget": "没找到对应的记忆。可以说「忘掉关于……的记忆」，把关键词换具体一点。",
            "review": "没有需要核对的记忆。",
            "plan": "没有已过期且还没完成的安排。",
            "patterns": "目前没有自动形成的偏好。",
        }[mode]
    if len(rows) == 1 and mode != "patterns":
        return detail(rows[0], mode)
    return page(rows, mode, 0)


def page(rows, mode, index):
    chunk = rows[index : index + 5]
    save("select", mode=mode, index=index, **versions(rows))
    title = {
        "forget": "想忘掉哪一条？",
        "review": "你想先核对哪一条？",
        "plan": "这些安排已过期，还没标成完成。想先处理哪项？",
        "patterns": "这些偏好来自多次观察，选中后可以删除。",
    }[mode]
    options = "\n".join(f"{i}. {describe(r)}" for i, r in enumerate(chunk, 1))
    return (
        title
        + "\n"
        + options
        + "\n回复序号选择"
        + ("，也可以说「下一页」" if len(rows) > 5 else "")
        + "。"
    )


def siblings(r):
    return (
        db()
        .execute("SELECT * FROM records WHERE source=? ORDER BY id", (r["source"],))
        .fetchall()
    )


def conflicts(r):
    return [fetch(m["id"]) for m in comparisons(r)]


def detail(r, mode):
    if mode in ("forget", "patterns"):
        rows = siblings(r)
        if not all(visible(t) for t in rows):
            return "同一来源还有受保护的内容，暂时不能在聊天中删除。"
        source = (
            db()
            .execute(
                "SELECT name, original IS NOT NULL FROM sources WHERE id=?",
                (r["source"],),
            )
            .fetchone()
        )
        save("delete", **versions(rows))
        others = "、".join("「" + describe(t)[:45] + "」" for t in rows[:8])
        scope = "原附件和" if source[1] else "原文和"
        return f"会永久删除{scope}同一来源的全部 {len(rows)} 条记忆，包括{others}。也会清理本地匹配的聊天和复盘缓存，无法撤销。确定的话请回复「确认删除」，否则回复「取消」。"
    if mode == "plan":
        save("plan", **versions([r]))
        return f"「{describe(r)}」还没标成完成。已经做完了，还是要顺延到明天、拆成两段或跳过？"
    if r["state"] != "待确认":
        return STALE
    old = conflicts(r)
    if not all(old):
        return "有相关内容受禁记设置保护，暂时保留原状。"
    if len(old) > 8:
        return (
            "相关说法超过八条，暂时保留原状。可以先用「忘掉关于……的记忆」清理旧内容。"
        )
    save("review", **versions([r] + old))
    evidence = (
        db()
        .execute(
            """SELECT substr(s.body,e.start_pos+1,min(140,e.end_pos-e.start_pos)) FROM sources s
        JOIN evidence e ON e.record=? WHERE s.id=?""",
            (r["id"], r["source"]),
        )
        .fetchone()
    )
    quote = evidence[0] if evidence else ""
    proof = (
        f"\n原文写的是「{quote}」。"
        if quote and allowed(quote) and not SECRET.search(quote) and quote != r["title"]
        else ""
    )
    if not old:
        return f"「{describe(r)}」这条准确吗？{proof}\n可以回复「采用」或「忽略」。"
    options = "\n".join(f"{i}. {describe(t)}" for i, t in enumerate([r] + old, 1))
    return f"下面几条可能重复或冲突，第一条是新说法。{proof}\n{options}\n回复「保留第几条」选出唯一保留项，其余会转为历史。也可以说「忽略新内容」或「取消」。"


@operation("用户", "在 QQ 选择采用、保留或忽略记忆")
def review_choice(rows, text):
    r, *old = rows
    actual = conflicts(r)
    if not all(actual) or signature(actual) != signature(old):
        return STALE
    if text in {"忽略", "忽略新内容", "保留原来的", "保持原来的", "不用改"}:
        retire(r, "")
        return "好，这条就不采用了。"
    i = number(text)
    if text in {"采用", "采用新的", "用新的"} or (not old and text in YES):
        i = 1
    if not i or i > len(rows):
        return detail(r, "review")
    kept = rows[i - 1]
    for other in rows:
        if other["id"] != kept["id"]:
            retire(other, kept["since"])
    if kept["state"] == "待确认":
        db().execute(
            "UPDATE records SET state='已确认',updated=?,version=version+1 WHERE id=?",
            (mem.now(), kept["id"]),
        )
    mem.index_records(db())
    return f"好，保留「{describe(kept)}」。"


@operation("用户", "QQ 二次确认永久删除来源", "locked")
def delete(rows):
    if signature(siblings(rows[0])) != signature(rows):
        return STALE
    sid = rows[0]["source"]
    src = db().execute("SELECT name,body FROM sources WHERE id=?", (sid,)).fetchone()
    terms = {r["title"] for r in rows}
    if src["body"]:
        terms.add(src["body"])
    if src["name"] == "自动观察":
        for title in terms:
            db().execute(
                "INSERT OR IGNORE INTO insights VALUES(?,'dismiss',NULL)",
                ("skip:" + hashlib.sha256(title.encode()).hexdigest(),),
            )
    for term in terms:
        if len(term.strip()) < 3:
            db().execute("DELETE FROM turns WHERE question=? OR answer=?", (term, term))
        else:
            db().execute(
                "DELETE FROM turns WHERE instr(question,?) OR instr(answer,?)",
                (term, term),
            )
            db().execute(
                "UPDATE sessions SET title='历史对话' WHERE instr(title,?)", (term,)
            )
            db().execute(
                "UPDATE events SET reply='该消息已处理' WHERE instr(reply,?)", (term,)
            )
    db().execute("DELETE FROM records WHERE source=?", (sid,))
    db().execute("DELETE FROM sources WHERE id=?", (sid,))
    db().execute("DELETE FROM reports")
    db().execute(
        "DELETE FROM settings WHERE key LIKE 'memory_question:%' OR key='last_qq_turn'"
    )
    return "已删除这份来源和关联记忆。QQ 客户端里的聊天记录仍由你自己管理。"


def number(text):
    m = re.fullmatch(
        r"(?:选|选择|保留|用)?第?([1-9一二三四五六七八九])(?:个|项|条)?", text
    )
    if m:
        return int(m[1]) if m[1].isdigit() else "一二三四五六七八九".index(m[1]) + 1


def pending(ids=None):
    return [
        r
        for r in db().execute(
            "SELECT * FROM records WHERE state='待确认' ORDER BY id DESC"
        )
        if (ids is None or r["id"] in ids) and visible(r) and mem.active(r, mem.today())
    ]


def overdue():
    return [
        r
        for r in db().execute(
            """SELECT * FROM records WHERE state='已确认' AND kind IN ('任务','日程')
        AND day!='' AND day<=? ORDER BY day DESC,id DESC""",
            (mem.today(),),
        )
        if visible(r) and adj.eligible(r) and adj.due_time(r) < mem.now()[:16]
    ]


def forget(query):
    if query in {"这件事", "这个", "这条", "刚才的事", "刚才说的", "刚才那件事"}:
        last = (
            db()
            .execute(
                "SELECT question,id,stamp FROM turns WHERE session='qq' AND persona=? ORDER BY id DESC LIMIT 1",
                (current()["persona"],),
            )
            .fetchone()
        )
        if not last:
            return "想忘掉哪件事？可以说「忘掉关于骑行的记忆」。"
        refs = getattr(g, "previous_qq_turn", [])
        if refs and refs[:2] == [last["id"], last["stamp"]] and refs[2]:
            candidates = []
            for sid, rid in refs[2]:
                r = fetch(rid)
                if r and r["source"] == sid:
                    candidates.append(r)
            return choose(candidates, "forget")
        query = re.sub(r"^(?:记住|记录|保存)[ ：:，,]*", "", last[0])
    if not query or query in {"所有", "所有记忆", "全部", "全部记忆", "一切"}:
        return "请提供具体的关键词，以便先列出匹配内容。"
    rows = [
        r
        for r in db().execute(
            """SELECT r.* FROM records r JOIN sources s ON r.source=s.id
        WHERE instr(r.title,?) OR instr(r.topic,?) OR instr(r.tags,?) OR s.body=? ORDER BY r.id DESC""",
            (query,) * 4,
        )
        if visible(r)
    ]
    return choose(rows, "forget")


def plan_reply(data, r, text):
    if text in {"完成", "已完成", "做完了", "已做完", "已经完成了", "完成了"}:
        result = adj.apply_adjustment(
            dict(
                id=r["id"],
                version=r["version"],
                action="完成",
                completed=mem.now()[:16],
            )
        )
        set_value("qq_adjustment", str(result["id"]))
        return "好，已经标为完成了。"
    if data["kind"] == "preview" and text in YES | {
        "确认调整",
        "就这样",
        "按这个来",
        "就这么安排",
    }:
        result = adj.apply_adjustment(data["proposal"])
        set_value("qq_adjustment", str(result["id"]))
        return "已经调整好了。想改回去可以说「撤回调整」。"
    previous = data.get("proposal", {})
    action = (
        "拆分"
        if "拆" in text
        else "顺延"
        if "顺延" in text
        else previous.get("action", "顺延")
    )
    offset = 2 if "后天" in text else 0 if "今天" in text else 1
    day = (date.fromisoformat(mem.today()) + timedelta(days=offset)).isoformat()
    if not any(k in text for k in ("今天", "明天", "后天")):
        day = previous.get("day", day)
    periods = {
        "上午": ("08:00", "12:00"),
        "下午": ("13:00", "18:00"),
        "晚上": ("18:00", "22:00"),
    }
    span = next((v for k, v in periods.items() if k in text), None)
    windows = (
        [dict(start=span[0], end=span[1])]
        if span
        else previous.get(
            "windows",
            [dict(start="09:00", end="12:00"), dict(start="13:00", end="21:00")],
        )
    )
    obj = dict(
        id=r["id"],
        version=r["version"],
        action=action,
        duration=adj.duration(r),
        windows=windows,
        day=day,
    )
    obj["slots"] = adj.suggest_adjustment(obj)["slots"]
    save("preview", proposal=obj, **versions([r]))
    times = "、".join(f"{s['day']} {s['start']}–{s['end']}" for s in obj["slots"])
    return f"建议把「{describe(r)}」{action}到 {times}。这会改动原日期和标题，任务截止日也会变化。回复「确认调整」才会生效，也可以说「换到下午」或「取消」。"


def route(text, data):
    if text in {"记忆帮助", "助手帮助", "怎么管理记忆"}:
        return HELP
    if text in {
        "整理记忆",
        "整理一下记忆",
        "重新评估记忆",
        "查看待确认",
        "看看待确认",
        "待确认",
        "处理冲突",
        "查看冲突",
        "核对记忆",
    }:
        n = data.get("processed", 0) if data else 0
        rows = pending()
        if "冲突" in text:
            rows = [r for r in rows if comparisons(r)]
        return (f"已核实并采用 {n} 条。\n" if n else "") + choose(rows, "review")
    if text in {"查看自动偏好", "看看自动偏好", "你观察到了什么"}:
        return choose(
            [
                r
                for r in db().execute("""SELECT r.* FROM records r JOIN insights i ON i.record=r.id
            WHERE i.status='auto' AND r.state='已确认'""")
                if visible(r) and mem.active(r, mem.today())
            ],
            "patterns",
        )
    m = re.fullmatch(
        r"(?:请|帮我|请帮我)?(?:忘掉|忘记|删除记忆|删除关于)(?:关于)?(.+?)(?:的记忆)?",
        text,
    )
    if m:
        return forget(m[1].strip(" ：:"))
    if text in {
        "复盘",
        "复盘一下",
        "帮我复盘",
        "看看逾期任务",
        "有哪些没做完",
        "今天复盘",
        "查看复盘",
    }:
        return choose(overdue(), "plan")
    if text in {"撤回调整", "撤销调整", "撤回刚才的调整"}:
        key = setting("qq_adjustment")
        if not key:
            return "没有可以撤回的 QQ 调整。"
        adj.undo_adjustment(dict(id=int(key)))
        set_value("qq_adjustment", "")
        return "已恢复调整前的安排。"
    if not data:
        if text in {"确认删除", "确认调整"}:
            return "没有正在等待确认的操作，请重新选择。"
        return None
    kind = data["kind"]
    if text in {"下一条", "下一个", "换一个"} and kind in {"plan", "preview", "review"}:
        queue = pending() if kind == "review" else overdue()
        if len(queue) < 2:
            return "没有其他需要处理的了。"
        pos = next((i for i, r in enumerate(queue) if r["id"] == data["ids"][0]), -1)
        return detail(
            queue[(pos + 1) % len(queue)], "review" if kind == "review" else "plan"
        )
    if text in CANCEL | {"跳过", "取消删除", "取消调整", "不删了", "先这样"}:
        return "好的，保持原样。"
    if kind == "delete":
        if text == "确认删除":
            return delete(reload(data))
        if text in YES:
            save("delete", **versions(reload(data)))
            return "还没有删除。确定永久删除请回复「确认删除」。"
    if kind == "select" and (number(text) or text in {"下一页", "上一页"}):
        rows = reload(data)
        idx = data["index"]
        if not number(text):
            start = idx + (5 if text == "下一页" else -5)
            return page(rows, data["mode"], start if 0 <= start < len(rows) else 0)
        n = number(text)
        if n <= len(rows[idx : idx + 5]):
            return detail(rows[idx + n - 1], data["mode"])
        return page(rows, data["mode"], idx)
    if kind == "review" and (
        number(text)
        or text in YES | {"采用", "采用新的", "用新的", "忽略", "忽略新内容", "不用改"}
    ):
        return review_choice(reload(data), text)
    if kind in {"plan", "preview"} and (
        text
        in YES
        | {
            "确认调整",
            "就这样",
            "按这个来",
            "就这么安排",
            "完成",
            "已完成",
            "做完了",
            "已做完",
            "已经完成了",
            "完成了",
        }
        or re.fullmatch(
            r"(?:请|帮我)?(?:顺延|推迟|拆分|拆成两段|换|改)?(?:到|至)?(?:今天|明天|后天)?(?:上午|下午|晚上)?(?:吧)?",
            text,
        )
        and re.search("顺延|推迟|拆|今天|明天|后天|上午|下午|晚上", text)
    ):
        if kind == "plan" and text in YES:
            return detail(reload(data)[0], "plan")
        return plan_reply(data, reload(data)[0], text)
    return None


def dispatch(note):
    text = note.strip(" 。！!，,")
    with db():
        db().execute("BEGIN IMMEDIATE")
        data = json.loads(setting(KEY) or "null")
        db().execute("DELETE FROM settings WHERE key=?", (KEY,))
        if data and (
            data["pid"] != current()["persona"] or data["until"] < time.time()
        ):
            data = None
    try:
        if text in {"整理记忆", "整理一下记忆", "重新评估记忆"}:
            data = {"processed": reassess(200)}
        with db():
            db().execute("BEGIN IMMEDIATE")
            result = route(text, data)
            if result is not None:
                db().execute("DELETE FROM settings WHERE key=?", (prompt_key("qq"),))
            return result
    except Conflict:
        return "安排或空闲时间有变化，未做修改。请说「复盘」重新选择。"
    except ValueError as exc:
        return str(exc)


def daily_offer():
    if (
        setting("auto") == "no"
        or setting("retention") == "0"
        or setting("qq_review_day") == mem.today()
        or setting(prompt_key("qq"))
        or setting(KEY)
    ):
        return ""
    rows = overdue()
    if not rows:
        return ""
    with db():
        set_value("qq_review_day", mem.today())
        return "\n\n" + detail(rows[0], "plan")
