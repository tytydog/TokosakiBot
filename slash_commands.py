"""Allowlisted slash commands shared by the QQ and Web chat entry points."""

import re
import diagnostics
from dataclasses import dataclass
from datetime import date, timedelta
from difflib import get_close_matches

import memory as mem
import audit
import qq_actions
from assistant_service import forbidden, qq_sources
from chat_memory import SECRET, prompt_key
from database import db, setting
from personality import current
from persona_replies import result as local_result
from provider import balance_text, has_key


@dataclass(frozen=True)
class Command:
    name: str
    description: str
    aliases: str = ""
    args: str = ""
    example: str = ""
    qq_action: str = ""
    qq_only: bool = False

    @property
    def usage(self):
        return ("/" + self.name + " " + self.args).rstrip()


COMMANDS = (
    Command("诊断", "查看消息耗时和网关状态", "diagnostics", "[追踪编号]", "诊断"),
    Command(
        "能力",
        "查看自身认知与功能说明",
        "功能 自身认知 capabilities",
        "[主题]",
        "能力 审计",
    ),
    Command(
        "帮助",
        "查看指令库或单条用法",
        "指令 指令库 菜单 help commands ?",
        "[指令]",
        "帮助 日程",
    ),
    Command(
        "审计",
        "查询变更记录",
        "日志 变更 audit log",
        "[日期、操作者、关键词或页码]",
        "审计 今天 记忆",
    ),
    Command(
        "审计详情", "查看修改前后及依据", "变更详情 detail", "<编号>", "审计详情 12"
    ),
    Command(
        "为什么", "解释某次记忆变化", "为什么记住 why", "[编号或关键词]", "为什么 称呼"
    ),
    Command("撤销", "预览撤销一组变更", "回滚 rollback", "[编号]", "撤销 12"),
    Command("取消撤销", "放弃上一次撤销预览", "取消回滚"),
    Command("确认撤销", "执行已预览的撤销", "确认回滚", "<编号>", "确认撤销 12"),
    Command("状态", "查看当前人格、模型和记忆设置", "状态查询 status"),
    Command("余额", "查询 DeepSeek 余额", "balance"),
    Command(
        "日程",
        "查看指定日期的日程和任务",
        "安排 calendar agenda",
        "[今天、明天、后天或日期]",
        "日程 明天",
    ),
    Command("任务", "列出尚未完成的任务", "待办 tasks todo"),
    Command(
        "记住",
        "保存一条明确的记忆",
        "保存 remember save",
        "<内容>",
        "记住 我喜欢早晨散步",
    ),
    Command(
        "查找",
        "按关键词查找生效的记忆",
        "搜索 查询 记忆 find search",
        "<关键词>",
        "查找 散步",
    ),
    Command("偏好", "查看当前生效的偏好", "preferences prefs"),
    Command("待确认", "查看需要核对的内容", "pending", qq_action="看看待确认"),
    Command(
        "冲突", "核对多种说法", "查看冲突 conflicts", qq_action="查看冲突", qq_only=True
    ),
    Command(
        "整理",
        "复核旧记忆并采用明确内容",
        "整理记忆 organize",
        qq_action="整理记忆",
        qq_only=True,
    ),
    Command(
        "自动偏好",
        "查看自动观察形成的偏好",
        "patterns",
        qq_action="查看自动偏好",
        qq_only=True,
    ),
    Command(
        "忘掉",
        "先查看范围，再确认删除",
        "忘记 删除 forget",
        "<关键词或这件事>",
        "忘掉 骑行",
        "忘掉",
        True,
    ),
    Command(
        "出处",
        "查看上一条回答的依据或指定来源",
        "来源 source",
        "[来源编号]",
        "出处",
        qq_only=True,
    ),
    Command(
        "复盘", "查看逾期事项，按提示调整", "review", qq_action="复盘", qq_only=True
    ),
    Command(
        "撤回调整",
        "恢复上次 QQ 复盘调整前的安排",
        "undo",
        qq_action="撤回调整",
        qq_only=True,
    ),
    Command(
        "选择", "选择当前列表中的一项", "选 pick", "<序号>", "选择 2", "选择", True
    ),
    Command("下一页", "翻到下一页", "next", qq_action="下一页", qq_only=True),
    Command(
        "确认调整", "应用刚才预览的调整", "apply", qq_action="确认调整", qq_only=True
    ),
    Command(
        "确认删除",
        "永久删除刚才核对的来源及关联记忆",
        qq_action="确认删除",
        qq_only=True,
    ),
    Command(
        "取消", "放弃当前的记忆或复盘操作", "cancel", qq_action="取消", qq_only=True
    ),
)
INDEX = {}
for entry in COMMANDS:
    for token in [entry.name, *entry.aliases.split()]:
        if token in INDEX:
            raise RuntimeError(f"重复的指令名称 {token}")
        INDEX[token] = entry


@dataclass(frozen=True)
class Remember:
    text: str


def catalog(qq=False):
    return [
        dict(
            name=c.name,
            description=c.description,
            usage=c.usage,
            aliases=c.aliases.split(),
            example=c.example,
        )
        for c in COMMANDS
        if qq or not c.qq_only
    ]


def usage(c):
    lines = [c.usage + "  " + c.description]
    if c.example:
        lines.append("例如 /" + c.example)
    if c.aliases:
        lines.append("也可用 " + "、".join("/" + x for x in c.aliases.split()))
    return "\n".join(lines)


def lookup(token):
    return INDEX.get(token.lstrip("/／").casefold())


def help_text(query, qq):
    if query:
        c = lookup(query)
        if c:
            return usage(c) + (
                "\n仅限已绑定的 QQ 私聊。" if c.qq_only and not qq else ""
            )
        choices = [
            c.name
            for c in COMMANDS
            if (qq or not c.qq_only) and query in c.name + c.description
        ]
        return (
            "相关指令 " + "、".join("/" + n for n in choices)
            if choices
            else "没找到这条指令，发送 / 查看全部用法。"
        )
    return (
        "可用指令\n"
        + "\n".join(item["usage"] + "  " + item["description"] for item in catalog(qq))
        + "\n\n发 /帮助 日程 查看示例。尖括号表示必填，方括号表示可选。"
    )


def records(name, arg, *, for_model=False):
    clauses = ["state='已确认'"]
    values = []
    day = mem.today()
    heading = name
    if for_model:
        from dialogue import protected

        clauses.append("source NOT IN (SELECT source FROM private_sources)")
    if name == "日程":
        offsets = {"": 0, "今天": 0, "明天": 1, "后天": 2}
        if arg in offsets:
            day = (date.fromisoformat(day) + timedelta(days=offsets[arg])).isoformat()
        else:
            try:
                day = date.fromisoformat(arg).isoformat()
            except ValueError:
                return "日期请用今天、明天、后天或 YYYY-MM-DD，例如 /日程 2026-12-20。"
        clauses += ["day=?", "kind IN ('任务','日程')"]
        values.append(day)
        heading = day + " 的安排"
    elif name == "查找":
        clauses.append("instr(lower(title||' '||tags||' '||topic),lower(?))>0")
        values.append(arg)
    else:
        clauses.append("kind=?")
        values.append(name)
    clauses += ["(since='' OR since<=?)", "(expires='' OR expires>=?)"]
    values.extend((day, day))
    order = (
        "title,id"
        if name == "日程"
        else "day='',day,id DESC"
        if name == "任务"
        else "id DESC"
    )
    rows = db().execute(
        "SELECT * FROM records WHERE " + " AND ".join(clauses) + " ORDER BY " + order,
        values,
    )
    lines = []
    for row in rows:
        if not qq_actions.visible(row):
            continue
        if for_model and protected(row["title"] + " " + row["tags"]):
            continue
        prefix = row["day"] + " " if row["day"] and name != "日程" else ""
        lines.append("• " + prefix + row["title"][:98])
        if len(lines) > 10:
            break
    if not lines:
        return "没有匹配的生效记忆。" if name == "查找" else f"{heading}暂无内容。"
    return (
        heading
        + "\n"
        + "\n".join(lines[:10])
        + ("\n这里只显示前 10 条。" if len(lines) > 10 else "")
    )


def natural(text):
    text = audit.natural(text.strip())
    if (
        re.fullmatch(
            r"(?:你|(?i:Tokosaki|MyAI)|常咲)(?:现在|目前|都)?(?:能做什么|会做什么|有什么功能|有哪些功能|支持哪些功能|有哪些指令|支持哪些文件)[？?。]?",
            text,
        )
        and not has_key()
    ):
        if "指令" in text:
            return "/帮助"
        return "/能力 文件" if "文件" in text else "/能力"
    return text


@diagnostics.timed("指令识别")
def dispatch(text, *, qq=False, temporary=False, saving=False):
    """None means ordinary chat. Never fall back to model interpretation for a slash."""
    text = audit.natural(text.strip()) if saving else natural(text)
    if not text.startswith(("/", "／")):
        return None
    parts = text[1:].strip().split(maxsplit=1)
    c = INDEX.get(parts[0].casefold()) if parts else INDEX["帮助"]
    reply = _dispatch(parts, c, qq, temporary)
    if not isinstance(reply, str):
        return reply
    if not c:
        kind = "notice"
    elif (
        "回复「" in reply
        or "确认删除" in reply
        or "确认撤销" in reply
        and c.name == "撤销"
    ):
        kind = "check"
    elif c.name in ("日程", "任务", "查找", "偏好", "余额", "状态", "待确认"):
        kind = "list"
    else:
        kind = "details"
    return local_result(kind, reply)


def _dispatch(parts, c, qq, temporary):
    from self_knowledge import answer

    key = parts[0].casefold() if parts else "帮助"
    arg = parts[1].strip() if len(parts) == 2 else ""
    if not c:
        close = get_close_matches(key[:40], INDEX, n=1, cutoff=0.65)
        hint = f"你是不是想用 /{INDEX[close[0]].name}？" if close else ""
        return "没有这条指令。" + hint + "发送 / 查看指令库。"
    if c.qq_only and not qq:
        return f"/{c.name} 目前只支持已绑定的 QQ 私聊。"
    if (not c.args and arg) or (c.args.startswith("<") and not arg):
        return usage(c)
    if c.name == "帮助":
        return help_text(arg, qq)
    if arg and (forbidden(arg) or SECRET.search(arg)):
        return "内容涉及禁记词或私密信息，未执行。"
    if c.name in ("审计", "审计详情", "为什么", "撤销", "确认撤销", "取消撤销"):
        if c.name == "撤销" and arg and not re.fullmatch(r"#?[0-9]+", arg):
            return usage(c)
        return audit.command(c.name, arg, qq, temporary)
    if c.name == "能力":
        return answer(arg)
    if c.name == "诊断":
        return diagnostics.summary(arg)
    if c.name == "状态":
        return "\n".join(
            [
                "当前人格 · " + current()["config"]["name"],
                "对话模式 · " + ("DeepSeek" if has_key() else "本地检索"),
                "自动记忆 · " + ("关闭" if setting("auto") == "no" else "开启"),
                "聊天保留 · "
                + (
                    (setting("retention") or "30") + " 天"
                    if setting("retention") != "0"
                    else "关闭"
                ),
            ]
        )
    if c.name == "余额":
        return balance_text()
    if c.name == "记住":
        if temporary:
            return "临时对话不会保存记忆。"
        if arg.startswith(("/", "／", "不记忆", "不要保存", "这次不要记录")):
            return "请直接填写要记住的内容。"
        return Remember(arg)
    if c.name == "出处":
        if arg and not re.fullmatch(r"#?[1-9]\d{0,14}", arg):
            return usage(c)
        return qq_sources(arg.lstrip("#"))
    if c.name == "待确认" and not qq:
        rows = qq_actions.pending()
        return (
            "待核对的记忆\n"
            + "\n".join("• " + qq_actions.describe(r) for r in rows[:10])
            if rows
            else "没有需要核对的记忆。"
        )
    if c.qq_action:
        if c.name == "选择" and not re.fullmatch("[1-9一二三四五六七八九]", arg):
            return usage(c)
        result = qq_actions.dispatch(c.qq_action + arg)
        if not result and c.name == "取消":
            with db():
                cleared = db().execute(
                    "DELETE FROM settings WHERE key=?", (prompt_key("qq"),)
                )
                if cleared.rowcount:
                    return "已取消这次确认，原有记忆保持不变。"
        return result or "没有对应的待处理操作。发 / 查看可用指令。"
    return records(c.name, arg)
