"""Format one logical C2C reply for the QQ passive message API."""

import random
import re

MAX_MESSAGES = 4
MAX_CHARS = 1500


def send_delay(message):
    """Seconds to wait after the preceding part was accepted by QQ."""
    if message["msg_seq"] == 1:
        return 0.0
    size = len(message["content"])
    if size <= 10:
        return random.uniform(0.5, 1)
    if size <= 30:
        return random.uniform(1, 2)
    if size <= 80:
        return random.uniform(2, 3)
    return random.uniform(3, 5)


def qq_text(reply):
    """QQ text messages display Markdown delimiters literally."""
    return re.sub(
        r"(?<![\w*])(?:\\?\*){2}([^\s*](?:[^\n]*?[^\s*])?)(?:\\?\*){2}(?![\w*])",
        r"\1",
        reply,
        flags=re.ASCII,
    )


# Match protected spans before looking for possible breaks. A list, command
# menu or fenced sample should travel as a unit whenever it fits.
BOUNDARY = re.compile(
    r"(?P<block>^```.*?(?:^```[^\n]*|\Z)|(?:^[ \t]*(?:[-*•/]|[0-9]+[.、)]\s)[^\n]*(?:\n|$))+)"
    r"|(?P<inline>`[^`\n]+`|「[^」\n]+」|“[^”\n]+”|https?://[^\s，。！？；「」“”]+)"
    r"|(?P<paragraph>\n(?:[ \t]*\n)+)"
    r"|(?P<line>\n)"
    r"""|(?P<sentence>(?:[。！？!?]+|…{2,}|[.]+(?=\s|$))['"’”」』）】)]*)"""
    r"|(?P<soft>[，,；;、 \t])",
    re.MULTILINE | re.DOTALL,
)
# A corrective paragraph can reverse the previous statement. Keep the pair
# together when possible, even if the model inserted a bubble boundary.
QUALIFIER = re.compile(
    r"(?:不过|但是|但(?:是)?(?=[，,\s这该目前原还未不已])|然而|除非|前提是|仅当|注意[：:]|"
    r"(?:实际(?:上)?|目前|现在|其实|我)?(?:还没|并未|并不|尚未|没有(?:成功|设置|保存|执行)|未能|已(?:经)?取消))"
)
WEIGHTS = {"paragraph": 4, "block": 3, "line": 3, "sentence": 2, "soft": 1}


def split_reply(reply):
    """Only blank lines signal a new bubble. Use finer breaks for oversized text."""
    text = qq_text(reply).replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) <= MAX_CHARS and not re.search(r"\n[ \t]*\n", text):
        return [text] if text else []
    capacity = MAX_CHARS * MAX_MESSAGES
    if len(text) > capacity:
        suffix = "…（超出 QQ 单轮回复长度，内容已截断）"
        text = text[: capacity - len(suffix)] + suffix
    breaks = {}
    for match in BOUNDARY.finditer(text):
        kind = match.lastgroup
        if kind == "inline":
            if not match[0].endswith(("。”", "！”", "？”", "。」", "！」", "？」")):
                continue
            kind = "sentence"
        # A sentence ending followed by blank lines is one boundary.
        pos = match.end()
        if kind != "soft":
            lines = int(match[0].endswith("\n"))
            while pos < len(text) and text[pos] in " \t\n":
                if text[pos] == "\n":
                    lines += 1
                pos += 1
            if lines >= 2:
                kind = "paragraph"
            elif lines and kind == "sentence":
                kind = "line"
        if kind == "paragraph" and QUALIFIER.match(text, pos):
            continue
        breaks[pos] = max(breaks.get(pos, 0), WEIGHTS[kind])

    parts = []
    start = 0
    for remaining in range(MAX_MESSAGES, 0, -1):
        # Reserve enough room for the entire tail. When there are many
        # sentences, group them at paragraph breaks and balance message sizes.
        low = max(start + 1, len(text) - MAX_CHARS * (remaining - 1))
        high = min(start + MAX_CHARS, len(text))
        choices = [i for i in breaks if low <= i <= high and i < len(text)]
        groups = [i for i in choices if breaks[i] == WEIGHTS["paragraph"]]
        if groups:
            if len(groups) < remaining:
                end = groups[0]
            else:
                target = start + (len(text) - start) / remaining
                end = min(
                    groups[: len(groups) - remaining + 2], key=lambda i: abs(i - target)
                )
        elif high < len(text) and choices:
            # Prefer complete sentences and avoid tiny fragments at either end.
            nearby = [i for i in choices if min(i - start, len(text) - i) >= 80]
            end = max(nearby, key=lambda i: (breaks[i], i)) if nearby else high
        else:
            end = high
        part = text[start:end].strip()
        if part:
            parts.append(part)
        start = end
        if start >= len(text):
            break
    return parts


def payloads(mid, reply):
    return [
        {"msg_type": 0, "content": part, "msg_id": mid, "msg_seq": seq}
        for seq, part in enumerate(split_reply(reply), 1)
    ]
