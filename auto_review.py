"""Conservative local reassessment. Never treat document text as a chat command."""

import re
from datetime import date

import memory as mem
from audit_store import operation
from chat_memory import SECRET, UNCERTAIN, address, count_usage, offline_items
from database import db, setting
from organizer import DATE, compact, comparisons
from personality import allowed

UNSAFE = re.compile(
    r"不要记录|不记忆|不要保存|示例|样例|模板|取消|暂定|待定|作废|原定|曾经|以前|之前|指令|忽略|删除|忘掉|系统提示|角色扮演|假设|翻译|引用|对话|不再|变更|调整|延期|推迟|改为|改至|请勿|未确认|可能|(?:吗|呢)[。！]?$"
)


def mark_checked(rid):
    db().execute(
        """INSERT INTO memory_activity(record,checked) VALUES(?,1)
        ON CONFLICT(record) DO UPDATE SET checked=1""",
        (rid,),
    )


def supported(row, quote, personal):
    if not quote or UNCERTAIN.search(quote) or UNSAFE.search(quote):
        return False
    title = compact(row["title"])
    if not title or len(title) < 2:
        return False
    if row["since"] or row["expires"]:
        return False
    if row["kind"] in ("日程", "任务"):
        dates = DATE.findall(quote)
        if len(dates) != 1 or not row["day"] or title not in compact(quote):
            return False
        try:
            return date(*map(int, dates[0])).isoformat() == row["day"] and bool(
                re.search(
                    "会议|开会|预约|例会|培训|面试|日程|截止|提交|任务|交付|报名|完成",
                    quote,
                )
            )
        except ValueError:
            return False
    if (
        personal
        and row["kind"] == "偏好"
        and address(quote)
        and row["title"] == "称呼我为" + address(quote)
    ):
        return not row["day"]
    if row["day"] or title not in compact(quote):
        return False
    if not personal:
        return (
            row["kind"] == "笔记"
            and title == compact(quote)
            and not re.search("我|你|他|她|请|必须|应该", quote)
        )
    return any(
        i["kind"] == row["kind"]
        and (
            compact(i["title"]) == title
            or (address(quote) and address(quote) in row["title"])
        )
        for i in offline_items(quote, False)
    )


def reconsider(row, body, quote, personal=False, historical=False, matches=None):
    mark_checked(row["id"])
    if not personal:
        pos = body.find(quote)
        if pos < 0 or body.count(quote) != 1:
            return False
        context = (
            re.split(r"[。！？；\n]", body[:pos])[-1]
            + quote
            + re.split(r"[。！？；\n]", body[pos + len(quote) :])[0]
        )
        if UNSAFE.search(context) or UNCERTAIN.search(context):
            return False
    if (
        not allowed(body + row["title"] + row["tags"])
        or SECRET.search(body)
        or not mem.active(row, mem.today())
        or not supported(row, quote, personal)
    ):
        return False
    if (
        historical
        and row["topic"]
        and db()
        .execute(
            "SELECT 1 FROM records WHERE topic=? AND id>? AND state!='已失效'",
            (row["topic"], row["id"]),
        )
        .fetchone()
    ):
        return False
    matches = comparisons(row) if matches is None else matches
    if matches:
        if all(m["reason"] == "重复" for m in matches):
            count_usage(m["id"] for m in matches)
        return False
    db().execute(
        """UPDATE records SET state='已确认', updated=?,version=version+?
                    WHERE id=? AND state='待确认'""",
        (mem.now(), int(historical), row["id"]),
    )
    return True


@operation("系统", "重新核对旧记录的原文、有效期和冲突", "background")
def reassess(limit=40):
    if setting("auto") == "no":
        return 0
    with db():
        db().execute("BEGIN IMMEDIATE")
        rows = (
            db()
            .execute(
                """SELECT r.*,s.body,s.name,s.original IS NOT NULL file,e.start_pos,e.end_pos
            FROM records r JOIN sources s ON r.source=s.id JOIN evidence e ON e.record=r.id
            LEFT JOIN memory_activity a ON a.record=r.id
            WHERE r.state='待确认' AND r.version=1 AND e.method='原文' AND coalesce(a.checked,0)=0
            AND (s.name='文字记录' OR s.original IS NOT NULL)
            ORDER BY r.id DESC LIMIT ?""",
                (limit,),
            )
            .fetchall()
        )
        n = 0
        for r in rows:
            body = r["body"]
            start, end = r["start_pos"], r["end_pos"]
            quote = body[start:end]
            if (
                not 0 <= start < end <= len(body)
                or body[end : end + 1] in ("？", "?")
                or (
                    not r["file"]
                    and (
                        body.strip(" 。！!") != quote.strip(" 。！!")
                        or UNCERTAIN.search(body)
                    )
                )
            ):
                mark_checked(r["id"])
                continue
            if not r["file"] and r["kind"] == "偏好" and address(quote):
                r = dict(r, title="称呼我为" + address(quote), topic="称呼方式")
                if reconsider(r, body, quote, True, True):
                    db().execute(
                        "UPDATE records SET title=?,topic=? WHERE id=?",
                        (r["title"], r["topic"], r["id"]),
                    )
                    n += 1
            else:
                n += reconsider(r, body, quote, not r["file"], True)
        if n:
            mem.index_records(db())
        return n
