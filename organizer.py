"""Ground extracted records in retained text and compare overlapping facts."""

import re
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from database import db
import memory as mem

DATE = re.compile(r"(?<!\d)(\d{4})[-年./](\d{1,2})[-月./](\d{1,2})日?(?!\d)")
CHANGE = re.compile(
    r"最新通知|补充通知|变更通知|通知|截止日期|截止时间|截止日|截止到|截止至|截至|截止|延期至|推迟至|延长至|调整为|调整至|变更为|改为|改至|更新为|原定于|原为|现为|延至|日期|时间|最晚|请于|之前|务必|完成|提交前|^(?:提醒|请|需要|待办|任务|关于)"
)
DATED = {"任务", "日程", "目标"}


def compact(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def subject(text):
    return compact(CHANGE.sub("", DATE.sub("", text))).strip(
        "的于为至在前后从由原现已将请"
    )


def local_items(body):
    """Only parse explicit facts and full dates. Preserve ambiguous text as notes."""
    items = []
    for m in re.finditer(r"[^。！？；\n\r]+", body):
        line = m.group().strip()
        if not line:
            continue
        text = re.sub(r"^\[.+? · 第\d+行\]\s*", "", line)
        day = ""
        dates = DATE.findall(text)
        if len(dates) == 1 or (
            dates and re.search("调整|改为|变更|改至|延至|推迟|延期|延长", text)
        ):
            try:
                day = date(*map(int, dates[-1])).isoformat()
            except ValueError:
                pass
        kind, topic = "笔记", ""
        if re.search("截止|截至|报名|待办|任务|提交|交付|完成|需在|请于", text):
            kind = "任务"
        elif re.search("开会|会议|日程|预约|面试|例会|培训时间", text):
            kind = "日程"
        elif re.search("偏好|喜欢|习惯", text):
            kind = "偏好"
        elif re.search("目标|计划达成", text):
            kind = "目标"
        elif re.search("我住|居住|住址|搬到|我叫|我的|个人信息|职业", text):
            kind = "个人信息"
            if re.search("我住|居住|搬到|住址", text):
                topic = "居住地"
            elif re.search("我叫|我的名字", text):
                topic = "姓名"
            elif "职业" in text:
                topic = "职业"
        if kind == "任务" and day and subject(text):
            topic = "截止日·" + subject(text)[:50]
        items.append(
            dict(
                kind=kind,
                title=text[:2000],
                topic=topic,
                day=day,
                quote=line[:500],
                offset=m.start() + m.group().index(line),
            )
        )
        if len(items) >= 30:
            break
    return items or [dict(kind="笔记", title=body[:300])]


def locate(body, item):
    """Use only literal spans, never accept a model-supplied offset or paraphrase."""
    value = item.get("quote") or item["title"]
    quote = value.strip()[:600] if isinstance(value, str) else ""
    start = body.find(quote) if quote else -1
    if start >= 0:
        if body.find(quote, start + 1) < 0:
            return start, start + len(quote), "原文"
        off = item.get("offset")
        if type(off) == int and off >= 0 and body.startswith(quote, off):
            return off, off + len(quote), "原文"
    # Unmatched model evidence is explicitly labelled, never presented as a quote.
    return 0, 0, "未精确定位"


def citation(r, body, name):
    start, end = r["start_pos"], r["end_pos"]
    if end is None or end <= start:
        return dict(location="未精确定位，请核对完整原文", quote="")
    ext = Path(name).suffix.lower()
    prefix = body[:start]
    line = prefix.count("\n") + 1
    label = f"第 {line} 行"
    if ext == ".pdf":
        label = f"第 {prefix.count(chr(12)) + 1} 页 · " + label
    elif ext == ".docx":
        label = f"第 {line} 段"
    elif ext == ".xlsx":
        row = re.match(r"\[([^\n]+? · 第\d+行)\]", body[prefix.rfind("\n") + 1 :])
        if row:
            label = row[1]
    elif ext in (".jpg", ".jpeg", ".png", ".gif", ".webp"):
        label = "图片转写 · " + label
    return dict(
        location=label + f" · 字符 {start + 1}–{end}",
        quote=body[start:end],
        start=start,
        end=end,
    )


def relation(a, b):
    if a["id"] == b["id"]:
        return ""
    if b["state"] not in ("已确认", "待确认"):
        return ""
    if min(a["expires"] or "9999-12-31", b["expires"] or "9999-12-31") < max(
        mem.today(), a["since"], b["since"]
    ):
        return ""
    same = bool(a["topic"] and compact(a["topic"]) == compact(b["topic"]))
    dated = a["kind"] in DATED and b["kind"] in DATED
    exact = a["kind"] == b["kind"] and compact(a["title"]) == compact(b["title"])
    if exact and a["day"] == b["day"]:
        return "重复"
    if dated and not same and a["day"] != b["day"] and a["kind"] == "日程":
        return (
            "疑似日期冲突"
            if exact
            or (subject(a["title"]) and subject(a["title"]) == subject(b["title"]))
            else ""
        )
    if dated:
        x, y = subject(a["title"]), subject(b["title"])
        if same or exact or (x and x == y):
            return "日期冲突" if a["day"] != b["day"] else "疑似重复"
        if min(len(x), len(y)) >= 3 and (
            x in y or y in x or SequenceMatcher(None, x[:160], y[:160]).ratio() >= 0.78
        ):
            return "疑似日期冲突" if a["day"] != b["day"] else "疑似重复"
    return "属性冲突" if same else ""


def comparisons(item):
    matches = []
    for row in db().execute(
        """SELECT r.*,e.start_pos,e.end_pos,s.name FROM records r JOIN sources s ON s.id=r.source
       LEFT JOIN evidence e ON e.record=r.id WHERE r.state IN ('已确认','待确认') AND r.id!=? ORDER BY r.id DESC""",
        (item["id"],),
    ):
        why = relation(item, row)
        if not why:
            continue
        body = (
            db()
            .execute("SELECT body FROM sources WHERE id=?", (row["source"],))
            .fetchone()[0]
        )
        matches.append(
            {
                k: row[k]
                for k in (
                    "id",
                    "source",
                    "name",
                    "title",
                    "day",
                    "version",
                    "kind",
                    "state",
                    "topic",
                )
            }
            | dict(reason=why, evidence=citation(row, body, row["name"]))
        )
    return matches


def review_source(sid, body, name):
    result = {}
    for row in db().execute(
        """SELECT r.*,e.start_pos,e.end_pos FROM records r LEFT JOIN evidence e ON e.record=r.id WHERE source=?""",
        (sid,),
    ):
        result[row["id"]] = dict(
            version=row["version"],
            evidence=citation(row, body, name),
            matches=comparisons(row) if row["state"] == "待确认" else [],
        )
    return result
