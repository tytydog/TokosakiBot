"""Local phrasing for verified results. Keep data and confirmation text verbatim."""

import json
import re
import sqlite3
from collections import OrderedDict
from threading import Lock

from flask import g

from database import db, setting
from personality import allowed, current


def tone():
    config = current()["config"]
    choice = config["receipt_tone"]
    if choice != "自动":
        return choice
    if config["closeness"] <= 2:
        return "简洁"
    if config["humor"] >= 4:
        return "活泼"
    if config["closeness"] >= 4:
        return "温柔"
    return "自然"


def phrase(natural, concise, warm, lively):
    text = {"自然": natural, "简洁": concise, "温柔": warm, "活泼": lively}[tone()]
    return text if allowed(text) else natural


# Local fallback when offline, no approved model wording yet, or tone is pinned.
SCENES = {
    "saved": (
        "我记住了。",
        "记住了。",
        "嗯，我记住了，会放在心上的。",
        "记住啦！",
        "哼，当然记住了。",
        "这件事，我已记下。",
        "好，记在小本本上啦。",
        "喵，记住啦！",
    ),
    "list": (
        "",
        "",
        "来，我们一起看看。",
        "来看看吧！",
        "喏，自己看吧。",
        "请过目。",
        "给你摊开看看。",
        "喵，看看这里。",
    ),
    "draft": (
        "",
        "",
        "咱们先看看这样合不合适。",
        "来试试这个思路！",
        "喏，先看看再说。",
        "请您审阅。",
        "先在纸上比划一下。",
        "先看看喵。",
    ),
    "check": (
        "",
        "",
        "不着急，咱们核对一下。",
        "先看清楚这一步哦。",
        "等等，看仔细点。",
        "请您仔细核对。",
        "先对一对细节吧。",
        "先核对一下喵。",
    ),
    "done": (
        "",
        "",
        "好啦，你看看。",
        "好嘞！",
        "哼，拿你没办法。",
        "遵命。",
        "好，听你的。",
        "好啦喵！",
    ),
    "details": (
        "",
        "",
        "我来给你讲讲。",
        "这就给你介绍一下！",
        "听好了哦。",
        "容我说明。",
        "咱们慢慢看。",
        "看这里喵。",
    ),
    "notice": (
        "",
        "",
        "我想提醒你一下。",
        "留意一下哦。",
        "哎，注意看。",
        "请留意。",
        "有个小提醒。",
        "注意一下喵。",
    ),
}

STYLES = ("自然", "简洁", "温柔", "活泼", "傲娇", "恭谨", "俏皮", "猫系")
STYLE_RE = (
    (r"喵|猫娘|猫耳|猫系", 7),
    (r"傲娇|嘴硬|毒舌", 4),
    (r"恭敬|恭谨|敬语|古风|文言", 5),
    (r"高冷|简短|简洁|少言|寡言|冷淡", 1),
    (r"俏皮|调皮|淘气", 6),
    (r"活泼|元气|欢快", 3),
    (r"温柔|温暖|体贴", 2),
)


# A closed vocabulary lets the model compose character-specific expressions
# without admitting dates, commands, arbitrary names or new execution claims.
GESTURE = r"(?:（(?:轻轻|悄悄|微微)?(?:点头|点点头|颔首|微笑|笑了笑|眨眼|眨眨眼|挑眉|别过脸|撇嘴|轻哼|推了推眼镜|歪头|晃晃尾巴|摇尾巴|竖起耳朵|清清嗓子|行礼|摊手)）)?"
SOUND = r"(?:[啊唔嗯哼唉哎呀喏喵汪嘿哈噢哦嗷啦嘻哟呐哒咳嘛哩吶咯嗨欸诶]{1,4}[，、。！…～~!,.]{0,3})?"
END = r"[啦啊呀了呢哦哟吧喵哒嘛噢呐哈咯]{0,3}[。！…～~!,.]{0,3}"
WORDS = {
    "saved": "记住了|我记住了|本喵记住了|我可记住了|我记在心里了|我记下了|记下了|记住|我记住|记下|我记下|好好记住了",
    "list": "请过目|请您过目|你看|看看吧|来看看|一起看看|咱们看看|你瞧|喏|请看|看这里|来瞧瞧|给你看看|瞧瞧|瞧",
    "draft": "先看看|你看看|看看合不合适|你看这样如何|请审阅|请过目|要不要看看|咱们先看看|先瞧瞧|喏",
    "check": "等等，看仔细点|先等等|等一下|等等|请核对|请确认|不急|不着急|看仔细|看清楚|看仔细点|一起核对一下|先核对一下|慢慢看|咱们再看看|先看看",
    "done": "好|好嘞|好吧|好的|明白|明白了|收到|知道了|遵命|遵命啦|如你所愿|好啦|真拿你没办法|拿你没办法|听你的|行|行啦",
    "details": "请看|你看|你瞧|听好|听好了|我来说说|我来讲讲|我来说明|容我说明|看这里|咱们慢慢看|请过目|喏",
    "notice": "等等|等一下|请注意|请留意|小提醒|注意一下|看这里|先等等|别急|先别急|慢慢来|请稍候",
}
PATTERNS = {
    kind: re.compile(GESTURE + SOUND + "(?:" + words + ")" + END)
    for kind, words in WORDS.items()
}


def _approved(value):
    if not isinstance(value, list) or len(value) != len(WORDS):
        return {}
    return {
        kind: line
        for (kind, pattern), line in zip(PATTERNS.items(), value)
        if isinstance(line, str)
        and 1 <= len(line) <= 24
        and pattern.fullmatch(line)
        and not (kind == "saved" and "了" not in line and "啦" not in line)
    }


def _voice():
    if "receipt_voice" not in g:
        p = current()
        row = (
            db()
            .execute(
                "SELECT choices FROM persona_voice WHERE persona=? AND revision=?",
                (p["persona"], p["revision"]),
            )
            .fetchone()
        )
        try:
            g.receipt_voice = _approved(json.loads(row[0])) if row else {}
        except (TypeError, ValueError):
            g.receipt_voice = {}
    return g.receipt_voice


def voice_request():
    """Learn once from a normal JSON conversation. Never make a separate request."""
    if (
        getattr(g, "temporary", False)
        or setting("retention") == "0"
        or current()["config"]["receipt_tone"] != "自动"
        or _voice()
    ):
        return ""
    g.requested_voice = True
    return (
        "\n在同一 JSON 的最后附加 voice 数组。按当前人格、口癖和相处方式写七句可复用的极短台词。"
        "依次是记忆成功的完整回复，及查询、草稿、核对、成功、讲解、异常时的开场白。"
        "每句只写可选的括号神态、语气词和一句短语，严禁个人信息、称呼、数据、具体操作或承诺。"
        '例如 ["哼，我可记住了！","喏，看看吧。","先看看。","等等，看仔细点。","好啦！","听好了。","先别急。"]。'
        "只根据角色创作，勿照搬示例。不要影响本轮 answer 或记忆提取。"
    )


def remember_voice(value):
    if not g.pop("requested_voice", False) or getattr(g, "temporary", False):
        return
    lines = _approved(value)
    if not lines:
        return
    p = current()
    # Caller owns the same transaction as the completed turn. Never commit here.
    choices = [lines.get(k, "") if allowed(lines.get(k, "")) else "" for k in WORDS]
    try:
        db().execute(
            "INSERT OR IGNORE INTO persona_voice VALUES(?,?,?)",
            (p["persona"], p["revision"], json.dumps(choices, ensure_ascii=False)),
        )
    except sqlite3.Error:
        return
    g.pop("receipt_voice", None)


def style():
    config = current()["config"]
    if config["receipt_tone"] != "自动":
        return STYLES.index(config["receipt_tone"])
    for field in ("custom", "style", "character", "role"):
        for pattern, index in STYLE_RE:
            if re.search(
                r"(?<!不)(?<!不要)(?<!禁止)(?<!别)(?:" + pattern + ")", config[field]
            ):
                return index
    return STYLES.index(tone())


# Parallel to SCENES. An empty opening stays empty for understated styles.
ALTERNATES = {
    "saved": (
        "我记下了。", "记下了。", "嗯，我记下了。", "好，记下啦！",
        "哼，我记下了。", "已为您记下了。", "好啦，我记住了。", "本喵记下啦！",
    ),
    "list": (
        "", "", "一起看看吧。", "来瞧瞧！", "喏，给你看看。", "请您过目。", "嘿，瞧瞧。", "来看看喵。",
    ),
    "draft": (
        "", "", "先看看合不合适吧。", "先瞧瞧吧！", "喏，你看看。", "请审阅。", "嘿，先瞧瞧。", "喵，先看看。",
    ),
    "check": (
        "", "", "咱们再核对一下。", "先看看哦！", "哼，看仔细点。", "请您核对。", "先瞧仔细啦。", "喵，先核对一下。",
    ),
    "done": (
        "", "", "嗯，好的。", "收到啦！", "哼，知道了。", "明白了。", "好嘞。", "喵，收到啦！",
    ),
    "details": (
        "", "", "咱们慢慢看。", "我来讲讲！", "喏，听好了。", "请过目。", "嘿，你瞧。", "喵，我来讲讲。",
    ),
    "notice": (
        "", "", "先别急。", "小提醒！", "喏，注意一下。", "请注意。", "哎，先等等。", "喵，注意一下。",
    ),
}

# Store only a short opening, never the factual body or the user's name.
SAVED_RECEIPT = "好，我记住了。"
_LIMIT = 512
_recent = OrderedDict()
_lock = Lock()


def _select(key, choices):
    # All validation and database access happen outside the critical section.
    with _lock:
        last = _recent.pop(key, None)
        lines = list(choices)
        index = (lines.index(last) + 1) % len(lines) if last in choices else 0
        line = lines[index]
        _recent[key] = line
        if len(_recent) > _LIMIT:
            _recent.popitem(last=False)
    return choices[line]


def result(kind, text):
    """Rotate only validated openings, preserving the verified body verbatim."""
    # Only the fixed, content-free success acknowledgement is replaceable.
    if kind == "saved" and text != SAVED_RECEIPT:
        return text
    if not text or (
        kind == "done" and text.startswith(("好，", "好的，", "好嘞，", "嗯，", "好啦，"))
    ):
        return text
    p = current()
    scene = "done" if kind == "address" else kind
    learned = _voice().get(scene) if p["config"]["receipt_tone"] == "自动" else None
    index = style()
    local = (SCENES[scene][index], ALTERNATES[scene][index])
    if kind == "address" and index < 4:
        # These styles have dedicated forms of address below.
        local = ()
    if not learned and not any(local) and kind != "address":
        return text
    choices = {}
    blocked = setting("blocked")
    sep = " " if kind == "draft" else "\n\n" if kind == "check" else "\n"
    for line in (learned, *local):
        if not line or line in choices:
            continue
        if kind == "address":
            if not allowed(line, blocked=blocked):
                continue
            answer = f"{line.rstrip('。！!')}，{text}。"
        elif kind == "saved":
            answer = line
        else:
            answer = line + sep + text
        if len(answer) <= 1500 and allowed(answer, blocked=blocked):
            choices[line] = answer
    if choices:
        session = getattr(g, "receipt_session", "legacy")
        # The stream endpoint reserves "qq" exclusively for the bound QQ chat.
        key = (session, p["persona"], p["revision"], kind)
        return _select(key, choices)
    if kind == "address":
        return phrase(
            f"好的，{text}，以后就这么叫你。",
            f"好，{text}。",
            f"嗯，{text}，以后我就这样叫你。",
            f"收到啦，{text}！",
        )
    return text
