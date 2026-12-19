"""Apply grounded chat facts without exposing storage receipts to the conversation."""

import json
import re
from datetime import date, timedelta

import memory as mem
from audit_store import operation
from database import db, set_value, setting
from organizer import comparisons, local_items
from personality import current
from persona_replies import phrase

SECRET = re.compile(
    r"密码|口令|验证码|私钥|密钥|身份证号|银行卡号|信用卡号|病历|诊断书|password|api[_ -]?key|sk-[\w-]{16,}|(?<!\d)\d{16,19}(?!\d)",
    re.IGNORECASE,
)
UNCERTAIN = re.compile(
    r"可能|也许|假如|如果|假设|似乎|大概|猜测|不确定|比如|举例|[?？]|(?:吗|么|呢)$"
)
ADDRESS = re.compile(
    r"^(?:请|你|麻烦你|以后|今后|从现在起|往后|就|可以|要|还是|改为|改成|改|，|,|\s)*(?:叫我|称呼我为?|喊我)([\w·-]{1,20}?)(?:吧|就好|就行|好了)?$"
)
UPDATE = re.compile(
    r"改成|改为|改叫|改称|改到|改至|更正|记错了|搬到|搬去|现在|以后|今后|从今天起|调整至|变更为|其实|不再"
)
PERSONAL = re.compile(
    r"^(?:其实|目前|现在|以前|以后|最近|今年|去年|从今天起|，|,|\s)*(?:我(?:现在|已经|目前)?(?:叫|住|搬|是|喜欢|爱好|不喜欢|讨厌|习惯|偏好|每天|每周|打算|计划|曾经|去过|在|的|和|想要|准备|要)|我家|本人)"
)
YES = {
    "是",
    "是的",
    "对",
    "好的",
    "好",
    "确认",
    "改",
    "改吧",
    "用新的",
    "是的，改称呼",
    "可以",
    "更新",
}
NO = {"不", "否", "不是", "不要", "不用", "不改", "保持原来的", "保留原来的", "算了"}
RECEIPT = re.compile(r"^(?:来源 #\d+\n)?记录 \d+ · (?:待确认|已确认|已失效|已完成) · ")


def visible_answer(text):
    if RECEIPT.match(text) or re.fullmatch(
        r"之前已保存，来源 #\d+。|该资料已保存。|已有相同记录。", text
    ):
        return ""
    return text


def address(text):
    m = ADDRESS.fullmatch(text.strip(" 。！!"))
    if m and not re.search("什么|怎么|干嘛|干什么|[吗呢]$", m[1]):
        return m[1]
    return ""


# Match entire short clauses, not a substring of a durable fact or future task.
_EPHEMERAL = re.compile(
    r"(?:其实|我|今天|刚才|现在|这会儿|刚刚|只是|有点|有些|真的|感觉|太|特别|很|好|有一点|还|已经)*"
    r"(?:累|疲惫|困|难过|伤心|失落|烦|心情不好|不开心|开心|没精神|饿"
    r"|(?:想|先|要|准备|打算|正在|就|马上|得|该|去)*(?:回家|回去|休息|睡觉|到家|出门)"
    r"|不是被冷落|没被冷落|没生气|没难过)"
    r"(?:了|啦|啊|呀|吧|呢|一会儿?|而已|一下|罢了)*"
)


def transient(quote):
    parts = re.split(r"[\s，,。！？!?；;、…]+", quote.strip())
    return all(not p or _EPHEMERAL.fullmatch(p) for p in parts)


def offline_items(text, explicit):
    items = []
    for item in local_items(text):
        line = item["title"]
        end = item.get("offset", 0) + len(item.get("quote", ""))
        if text[end : end + 1] in ("？", "?"):
            continue
        name = address(line)
        if name:
            item.update(kind="偏好", topic="称呼方式", title="称呼我为" + name)
        elif not explicit and (
            transient(line)
            or not PERSONAL.match(line)
            or UNCERTAIN.search(line)
            or re.search(
                "帮我|告诉我|怎么办|如何|为什么|能不能|想知道|的是不是|是不是|不要记",
                line,
            )
        ):
            continue
        elif re.match(
            "(?:现在|目前|其实)?我(?:现在|目前|已经)?(?:住在?|搬到|搬去)", line
        ):
            item.update(kind="个人信息", topic="居住地")
        elif re.match("我(?:的名字是|叫)", line):
            item.update(kind="个人信息", topic="姓名")
        elif item["kind"] == "笔记":
            if re.search("计划|打算|准备|目标", line):
                item["kind"] = "目标"
            elif re.search("每天|每周|讨厌|爱好", line):
                item["kind"] = "偏好"
            elif re.search("曾经|去过|以前|去年", line):
                item["kind"] = "经历"
            elif re.match("我和.+是|我家", line):
                item["kind"] = "人物"
            elif re.match("我是|我在.+工作", line):
                item["kind"] = "个人信息"
            elif not explicit:
                continue
        items.append(item)
    return items


def retire(row, since):
    cutoff = max(since, mem.today())
    until = (date.fromisoformat(cutoff) - timedelta(days=1)).isoformat()
    if row["state"] == "待确认" or row["since"] > until:
        db().execute(
            "UPDATE records SET state='已失效',updated=?,version=version+1 WHERE id=?",
            (mem.now(), row["id"]),
        )
    else:
        db().execute(
            "UPDATE records SET expires=?,updated=?,version=version+1 WHERE id=?",
            (until, mem.now(), row["id"]),
        )


def prompt_key(session):
    return f"memory_question:{current()['persona']}:{session}"


def describe(row):
    return (row["title"] + " " + row["day"]).strip()[:120]


def question(old, new):
    return f"之前你说的是「{describe(old)}」，现在要改成「{describe(new)}」吗？"


@operation("用户", "在聊天中回复记忆冲突询问")
def resolve(session, text):
    key = prompt_key(session)
    choice = text.strip(" 。！!")
    if not setting(key):
        return None
    with db():
        db().execute("BEGIN IMMEDIATE")
        value = setting(key)
        db().execute("DELETE FROM settings WHERE key=?", (key,))
        if not value or choice not in YES | NO:
            return None
        rows = [
            db()
            .execute("SELECT * FROM records WHERE id=? AND version=?", pair)
            .fetchone()
            for pair in json.loads(value)
        ]
        if not all(rows):
            return "之前的信息有变化了，能再说一遍你想怎么改吗？"
        old, new = rows
        last = (
            db()
            .execute(
                "SELECT answer FROM turns WHERE session=? AND persona=? ORDER BY id DESC LIMIT 1",
                (session, current()["persona"]),
            )
            .fetchone()
        )
        if not last or last[0].split("\n\n")[-1] != question(old, new):
            return None
        if choice in NO:
            retire(new, "")
            return phrase(
                "好，还是按原来的。",
                "保持原样。",
                "嗯，还是按原来的。",
                "好嘞，还是按原来的！",
            )
        if [m["id"] for m in comparisons(new) if m["state"] == "已确认"] != [old["id"]]:
            return "之前的信息有变化了，能再说一遍你想怎么改吗？"
        retire(old, new["since"])
        db().execute(
            "UPDATE records SET state='已确认',updated=?,version=version+1 WHERE id=?",
            (mem.now(), new["id"]),
        )
        mem.index_records(db())
        return phrase(
            "好的，以后就按你刚说的来。",
            "已更新。",
            "嗯，以后就按你刚说的来。",
            "更新好啦！",
        )


@operation("系统", "根据引用次数更新重要性", "rank")
def count_usage(ids):
    if setting("auto") == "no":
        return
    db().executemany(
        """INSERT INTO memory_activity(record,hits)
        SELECT id,1 FROM records WHERE id=? AND state='已确认'
        ON CONFLICT(record) DO UPDATE SET hits=hits+1""",
        [(rid,) for rid in set(ids)],
    )


class ChatMemory:
    def __init__(self, session):
        self.session = session
        self.reply = ""
        self.accepted = False
        self.pending = False
        self.match_versions = []

    def apply(self, row, item, method, matches):
        if (
            method != "原文"
            or item.get("inferred")
            or UNCERTAIN.search(item.get("quote") or row["title"])
        ):
            self.pending = True
            return True
        self.match_versions.append(
            [(m["id"], m.get("version"), m["state"]) for m in matches]
        )
        active = [m for m in matches if m["state"] == "已确认"]
        if any(m["reason"] == "重复" for m in active):
            self.accepted = True
            count_usage(m["id"] for m in active if m["reason"] == "重复")
            db().execute("DELETE FROM evidence WHERE record=?", (row["id"],))
            db().execute("DELETE FROM records WHERE id=?", (row["id"],))
            return False
        quote = item.get("quote") or row["title"]
        clear = (address(quote) or UPDATE.search(quote)) and all(
            m["reason"] in ("属性冲突", "日期冲突")
            and row["topic"]
            and m["topic"] == row["topic"]
            for m in active
        )
        if active and not clear:
            if not self.reply:
                self.reply = question(active[0], row)
                if len(active) == 1:
                    set_value(
                        prompt_key(self.session),
                        json.dumps([[r["id"], r["version"]] for r in (active[0], row)]),
                    )
                elif self.session == "qq":
                    from qq_actions import detail

                    self.reply = detail(row, "review")
                else:
                    self.reply = "这件事之前有几种说法，你能说清楚要改哪一项吗？"
            return True
        for match in matches:
            if (
                match["state"] == "待确认"
                and match["reason"] != "重复"
                and not (clear and match["topic"] == row["topic"] and row["topic"])
            ):
                continue
            old = (
                db()
                .execute("SELECT * FROM records WHERE id=?", (match["id"],))
                .fetchone()
            )
            retire(old, row["since"])
        db().execute("UPDATE records SET state='已确认' WHERE id=?", (row["id"],))
        self.accepted = True
        return True
