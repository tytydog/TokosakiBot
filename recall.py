"""Deterministic memory layers, relevance and source-preserving consolidation."""

from collections import defaultdict
import re

LAYERS = {
    "个人信息": "长期事实",
    "人物": "长期事实",
    "项目": "长期事实",
    "目标": "长期目标",
    "偏好": "偏好",
    "经历": "经历",
    "日程": "经历",
    "任务": "行动",
    "反思": "反思",
    "笔记": "资料",
}
LEVELS = {1: "一般", 2: "关注", 3: "重要"}


def importance(r):
    if r["priority"]:
        return r["priority"]
    if r["kind"] in ("个人信息", "目标", "偏好") or r["topic"]:
        return 3
    base = (
        2
        if r["kind"] in ("人物", "项目", "反思") or (r["kind"] == "任务" and r["day"])
        else 1
    )
    hits = r["hits"] if "hits" in r.keys() else 0
    return min(3, base + int(hits >= 2) + int(hits >= 5))


def identity(r):
    # Never conflate two occurrences, contradictory facts or different review states.
    return (
        r["kind"],
        " ".join(r["title"].casefold().split()).rstrip("。"),
        r["day"],
        r["topic"],
        r["state"],
        r["since"],
        r["expires"],
        r["completed"],
    )


def grouped(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[identity(r)].append(r)
    return [
        sorted(g, key=lambda r: (importance(r), r["updated"], r["id"]), reverse=True)
        for g in groups.values()
    ]


def connections(rows):
    # Only explicit tags or literal mentions of known entities create a link.
    entities = {
        r["title"].strip()
        for r in rows
        if r["kind"] in ("人物", "项目", "目标") and 2 <= len(r["title"].strip()) <= 30
    }
    links = defaultdict(list)
    for r in rows:
        tags = set(r["tags"].split())
        tags.update(name for name in entities if name in r["title"])
        for t in sorted(tags):
            links[t].append(r["id"])
    return {k: v for k, v in links.items() if len(v) > 1}


def related(rows, query):
    direct = {
        r["id"]
        for r in rows
        if query in r["title"].casefold()
        or (len(r["title"]) >= 2 and r["title"].casefold() in query)
    }
    matches = {}
    for tag, ids in connections(rows).items():
        if tag.casefold() in query or direct.intersection(ids):
            for rid in ids:
                matches[rid] = tag
    return matches


def trust(r, day):
    if r["state"] == "已失效" or (r["expires"] and r["expires"] < day):
        return "历史记录"
    if r["since"] > day:
        return "尚未生效"
    if r["state"] == "待确认":
        return "未经核实"
    if r["name"] == "自动观察":
        return "自动观察"
    return "已确认的观察" if r["name"] == "观察确认" else r["state"]


def phrases(text):
    return [
        p.strip() for p in re.split(r"[\n。；！？!?]+", text) if len(p.strip()) >= 4
    ]


def summary(rows, query="", limit=5):
    """Extractive digest of user statements. No model replies become user facts."""
    terms = {query[i : i + 2].casefold() for i in range(len(query) - 1)}
    counts = {}
    for r in rows:
        for p in phrases(r["question"]):
            if re.match(r"^(确认加入日历|取消草稿|撤回排程|确认安排)$", p):
                continue
            key = re.sub(r"[\s，,]", "", p.casefold())
            if key in counts:
                counts[key]["count"] += 1
                continue
            score = sum(word in key for word in terms)
            matched = score >= 2 or (len(query) >= 2 and query.casefold() in key)
            if re.search("我|目标|计划|偏好|喜欢|讨厌|约定|记住|决定|以后", p):
                score += 1
            counts[key] = dict(
                score=score,
                matched=matched,
                stamp=r["stamp"][:10],
                turn=r["id"],
                text=p[:160],
                count=1,
            )
    return sorted(
        counts.values(),
        key=lambda a: (a["score"] + min(a["count"] - 1, 3), a["turn"]),
        reverse=True,
    )[:limit]
