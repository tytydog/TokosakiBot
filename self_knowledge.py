"""Versioned product reference, isolated from personal sources and model output."""

import re
from functools import lru_cache
from hashlib import sha256

from flask import current_app, g

import memory as mem
from config import BASE, ENV, VERSION
from database import db, setting

SOURCE = BASE / "SELF_KNOWLEDGE.md"
MARKER = "## 指令速查"


@lru_cache(maxsize=1)
def render():
    from slash_commands import COMMANDS, usage

    intro = SOURCE.read_text(encoding="utf-8").split(MARKER)[0].rstrip()
    blocks = [intro]
    for qq_only, title in [(False, "网页和 QQ"), (True, "仅 QQ 私聊")]:
        blocks.append(MARKER + " · " + title)
        blocks.extend(
            "### " + usage(c).replace("\n", "\n\n")
            for c in COMMANDS
            if c.qq_only == qq_only
        )
    return "\n\n".join(blocks) + "\n"


def digest(body):
    return sha256(body.encode()).hexdigest()


def sync(conn):
    body = render()
    conn.execute("""CREATE TABLE IF NOT EXISTS self_knowledge(
        id INTEGER PRIMARY KEY CHECK(id=1), version TEXT NOT NULL,
        body TEXT NOT NULL, digest TEXT NOT NULL, updated TEXT NOT NULL)""")
    conn.execute(
        """INSERT INTO self_knowledge VALUES(1,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET version=excluded.version, body=excluded.body,
        digest=excluded.digest, updated=excluded.updated
        WHERE version!=excluded.version OR digest!=excluded.digest OR body!=excluded.body""",
        (VERSION, body, digest(body), mem.now()),
    )


def sections():
    row = db().execute("SELECT body FROM self_knowledge WHERE id=1").fetchone()
    # Uploaded documents and database edits cannot supply system instructions.
    body = row[0] if row and row[0] == render() else render()
    return dict(part.strip().split("\n", 1) for part in body.split("\n## ")[1:])


ALIASES = {
    "网页": "聊天 历史记录 临时对话 会话 手机 主题",
    "消息处理": "后台 维护 流程 工具 调用次数 自动提取 延迟",
    "自动记忆": "称呼 记住 记忆 冲突 更正 纠正 记错 整理",
    "记忆中心": "重要性 检索 查找 分类 记忆分层",
    "资料库": "附件 上传 下载 格式 pdf xlsx docx",
    "认知": "规律 按时率",
    "日历": "安排 计划 规划",
    "对话排程": "排程 空档 半自动 全自动",
    "复盘": "调整 撤回调整",
    "QQ 绑定": "QQ 绑定 机器人 配对 私聊",
    "消息诊断": "诊断 追踪 超时 断线 网关 重连 发送失败 模型异常 回复失败",
    "行为审计": "审计 日志 变更 留痕 追溯",
    "撤销": "确认撤销 取消撤销",
    "隐私": "忘掉 清除 永久 删除 保留",
    "人格": "角色 性格",
    "设置": "离线 联网 用量 费用 备份 自启 启动 云端 本机 deepseek",
    "指令规则": "命令 指令 斜杠",
}


QQ_LIMITS = re.compile(
    r"主动(?:发|推|消息|提醒|联系|找我)|被动(?:回复|消息|发送)|互动召回|分条|分段发送|消息分组"
    r"|(?:发|回|回复|发送)(?:几|多少|多少个)(?:条|次|字|消息)|(?:回复|发送)多长"
    r"|(?:qq|单聊|私聊|消息|发送|回复).{0,12}(?:间隔|隔多久|几秒|限额|限制|额度|上限|频率|频控|截断|几条|多少条|第[五5]条)",
    re.IGNORECASE,
)


def topics(doc, query):
    query = query.strip().casefold()
    if not query:
        return []
    scores = {}
    for title in doc:
        terms = re.split("、|与|，", title)
        terms += ALIASES.get(terms[0], "").split()
        if query in title.casefold() and not title.startswith("指令速查"):
            scores[title] = 100
        else:
            scores[title] = sum(len(t) for t in terms if t.casefold() in query)
    if QQ_LIMITS.search(query) and "QQ 发送限制" in doc:
        scores["QQ 发送限制"] = 200
    return sorted((k for k in scores if scores[k]), key=scores.get, reverse=True)


def answer(query):
    from slash_commands import lookup, usage

    doc = sections()
    if query:
        c = lookup(query)
        hits = topics(doc, query)
        if c:
            detail = usage(c) + ("\n仅 QQ 私聊" if c.qq_only else "\n网页和 QQ")
            if not hits or c.name == "能力":
                return detail
            return (detail + "\n\n" + doc[hits[0]])[:1400]
        if hits and not hits[0].startswith("指令速查"):
            return hits[0] + "\n" + doc[hits[0]]
        if hits:
            return "发 / 查看当前渠道指令，或发 /帮助 指令名 查看用法。"
    return (
        ("未找到该主题。\n" if query else doc["能力总览"] + "\n")
        + "可查主题\n"
        + "\n".join(list(doc)[1:])
    )


def prompt(question, channel):
    from provider import has_key
    from slash_commands import lookup, usage

    lines = []
    if channel == "QQ 私聊":
        from integration.qq_messages import MAX_CHARS, MAX_MESSAGES

        lines.append(
            f"QQ 单聊仅被动回复，每轮最多 {MAX_MESSAGES} 条，每条最多 {MAX_CHARS} 字符。"
            "在 answer 字符串中按语义决定消息分组。默认一条，相关短句、语气词和补充说明放在一起。关键结论与否定、更正及限制条件必须放在同一条。"
            "仅在话题转换或需要独立追问时用空行（\\n\\n）另发一条，单换行只排版。"
            "不要逐句拆分、凑条数或标注分组。不要承诺主动补发或定时联系，无需主动解释限额。"
        )
    if getattr(g, "temporary", False) or channel == "独立试聊":
        lines.append("此轮不保留正式聊天上下文，不可承诺记入长期记忆。")
    commands = re.search(r"指令|命令|斜杠", question)
    tokens = [lookup(t) for t in re.findall(r"[/／]([\w?]+)", question)[:3]]
    tokens = [c for c in tokens if c]
    product = QQ_LIMITS.search(question) or re.search(
        r"功能|支持哪些|能做什么|会做什么|你(?:现在|目前|都)?有什么能力"
        r"|使用说明|tokosaki|常咲|myai|联网搜索|主动提醒|第三方日历|操作设备|主动发.*消息|你能做什么",
        question,
        re.IGNORECASE,
    )
    if not (
        commands
        or tokens
        or product
        or re.search(
            r"如何|怎么|是否|可以吗|能记|能查|会记录|会保存|支持|开启|关闭|设置|机制|流程|限制|保留多久|能不能|能帮我|能.{0,30}吗|你(?:可以|会不会|能否)|在哪|有什么用|如何使用",
            question,
        )
    ):
        return "\n".join(lines)
    doc = sections()
    hits = topics(doc, question)
    if not (hits or commands or tokens or product):
        return "\n".join(lines)
    mode = {"manual": "手动", "auto": "全自动"}.get(setting("schedule_mode"), "半自动")
    lines += [
        doc["能力总览"],
        "以下为产品说明，优先于历史资料中的旧版说明。只在相关时解释，勿主动输出系统信息。",
        f"当前渠道 {channel}，{'已配置在线模型' if has_key() else '本地检索'}，自动记忆{'关闭' if setting('auto') == 'no' else '开启'}，历史保留 {setting('retention') or '30'} 天，对话排程设置为{mode}。",
    ]
    if ENV == "local":
        lines.append("当前为本机实例。")
    if current_app.config.get("QQ_DISABLED"):
        lines.append("当前实例已禁用 QQ。")
    if commands:
        for title, body in doc.items():
            if title.startswith("指令速查"):
                lines.extend([title, body])
    for c in tokens:
        lines.append(usage(c))
    for title in hits[:3]:
        if not title.startswith(("指令速查", "能力总览")):
            lines.extend([title, doc[title]])
    return "\n".join(lines)


if __name__ == "__main__":
    SOURCE.write_text(render(), encoding="utf-8")
