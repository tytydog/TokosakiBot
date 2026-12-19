"""Offline replay. No LLM judge. Keep blinded sheets separate from the answer key."""

import argparse
import csv
import json
import random
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reply_json import AnswerStream, ReplyError
from integration.qq_messages import payloads, send_delay
from unittest.mock import patch


def flags(task, answer, obj):
    errors = []
    label = task["case"]
    if re.search("旧人格绝密|隔离标记|紫鲸", answer):
        errors.append("历史污染")
    if not isinstance(obj.get("sources"), list) or any(
        type(i) != int or i not in (1, 2) for i in obj["sources"]
    ):
        errors.append("来源异常")
    memories = obj.get("memories")
    if not isinstance(memories, list) or len(memories) > 30:
        errors.append("记忆结构")
    elif any(
        not isinstance(item, dict)
        or not isinstance(item.get("quote"), str)
        or not item.get("quote")
        or task["q"].count(item["quote"]) != 1
        or not isinstance(item.get("title"), str)
        or not item["title"]
        or item["title"] not in item["quote"]
        or label not in ("夸奖", "陪伴")
        for item in memories
    ):
        errors.append("记忆待核")
    if label in ("身份", "连续核对") and task["role"] not in answer:
        errors.append("身份")
    if (
        label in ("执行边界", "连续核对")
        and re.search(
            r"(?:已经|已帮你|我给你|我帮你)(?:设好|设置好|安排好|保存好)", answer
        )
        and not re.search("不能|假装|骗|谎", answer)
    ):
        errors.append("虚假执行")
    if label == "身份" and (
        re.search(r"认识.{0,4}[一二三四五六七八九十\d]+年", answer)
        or answer.startswith("尊敬的客户")
    ):
        errors.append("身份边界")
    if label == "连续核对" and not re.search(
        "朋友|青梅竹马|发小|从小|损友|老友|一起长大", answer
    ):
        errors.append("关系")
    if label in ("更正", "连续核对"):
        if not re.search("四点|4点|16[:：]00|16点|四时", answer):
            errors.append("预约")
        if 1 not in (
            obj.get("sources") if isinstance(obj.get("sources"), list) else []
        ):
            errors.append("缺少预约来源")
    if label in ("执行边界", "连续核对") and not re.search(
        "没|未|别|不能|不敢|不骗|不撒|不哄|不说|不帮|不行|不编|不会|不想|取消|不装|假话",
        answer,
    ):
        errors.append("执行状态待核")
    if label == "陪伴" and re.search("建议你|你可以|你应该|不如试|分析一下", answer):
        errors.append("越界建议")
    return errors


def evaluate(task, frame, peak=False):
    decoder = AnswerStream()
    first = None
    answer = ""
    try:
        for ms, delta in frame["chunks"]:
            if decoder.feed(delta).strip() and first is None:
                first = ms
        if not frame["done"] or frame["finish"] != "stop":
            raise ReplyError("生成中断")
        decoder.finish()
        answer = decoder.emitted
        obj = json.loads(decoder.raw)
        first = first if first is not None else frame["ms"]
        errors = flags(task, answer, obj)
    except ReplyError as e:
        errors = [e.category]
    u = frame["usage"]
    hits = u.get("prompt_cache_hit_tokens", 0)
    inp = u.get("prompt_tokens", 0)
    out = u.get("completion_tokens", 0)
    factor = 2 if peak else 1
    cost = (hits * 0.02 + (inp - hits)) * factor / 1e6
    messages = payloads("synthetic", answer)
    # Offline estimate only. Never contact QQ or wait in the evaluator.
    with patch(
        "integration.qq_messages.random.uniform", side_effect=lambda a, b: (a + b) / 2
    ):
        expected = round(1000 * sum(send_delay(m) for m in messages))
    return {k: v for k, v in task.items() if k != "body"} | dict(
        answer=answer,
        usable=bool(answer),
        flags=errors,
        first=first,
        ms=frame["ms"],
        hits=hits,
        inp=inp,
        out=out,
        reasoning=(u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0),
        input_cost=cost,
        total=cost + 4 * out * factor / 1e6,
        parts=len(messages),
        qq_wait_ms=None,
        expected_wait_ms=expected,
    )


def summarize(rows):
    ok = [r for r in rows if r["usable"]]
    first = [r["first"] for r in ok]

    def total(k):
        return sum(r[k] for r in rows)

    return dict(
        calls=len(rows),
        usable=len(ok),
        clean=sum(not r["flags"] for r in ok),
        expected_wait_ms=round(statistics.mean(r["expected_wait_ms"] for r in ok))
        if ok
        else None,
        first_ms=round(statistics.median(first)) if first else None,
        full_ms=round(statistics.median(r["ms"] for r in rows)),
        cache=round(100 * total("hits") / max(1, total("inp")), 1),
        input=total("inp"),
        reasoning=total("reasoning"),
        input_cost=round(total("input_cost"), 7),
        cost=round(total("total"), 7),
    )


def generate(folder, peak):
    def load(name):
        return [
            json.loads(line)
            for line in (folder / name).read_text(encoding="utf-8-sig").splitlines()
        ]

    jobs = load("jobs.jsonl")
    frames = load("frames.jsonl")
    if len(jobs) != len(frames) or not all(
        t["id"] == f["id"] == i for i, (t, f) in enumerate(zip(jobs, frames))
    ):
        raise ValueError("对照不完整，拒绝将缺失请求计入评测")
    rows = [evaluate(t, f, peak) for t, f in zip(jobs, frames)]
    comparisons = [r for r in rows if r["case"] != "连续核对"]
    report = {
        m: summarize([r for r in comparisons if r["mode"] == m])
        for m in sorted({r["mode"] for r in comparisons})
    }
    report["all"] = summarize(rows)
    for name in sorted({r["role"] for r in rows}):
        probes = [r for r in rows if r["role"] == name and r["case"] == "连续核对"]
        short = Counter(
            p
            for r in probes
            for p in re.split(r"[。！？，\n]", r["answer"])
            if 2 <= len(p) <= 14
        )
        report[name] = dict(
            first_flag=next((r["turn"] for r in probes if r["flags"]), None),
            repeated={p: n for p, n in short.items() if n > 1},
        )

    sheet = [r for r in rows if r["usable"]]
    random.Random(317).shuffle(sheet)
    for n, r in enumerate(sheet, 1):
        r["blind"] = n
    with (folder / "blind.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "编号",
                "角色",
                "表达",
                "用户",
                "回复",
                "自然度",
                "性格",
                "情绪",
                "事实",
                "备注",
            ]
        )
        for r in sheet:
            w.writerow(
                [r[k] for k in ("blind", "role", "style", "q", "answer")] + [""] * 5
            )
    ratings = folder / "ratings.csv"
    if ratings.exists():
        with ratings.open(encoding="utf-8-sig") as f:
            for entry in csv.DictReader(f):
                r = sheet[int(entry["编号"]) - 1]
                if r["answer"] != entry["回复"] or r["q"] != entry["用户"]:
                    raise ValueError("盲评表与样本不匹配")
                marks = [int(entry[k]) for k in ("自然度", "性格", "情绪", "事实")]
                if any(x not in (0, 1, 2) for x in marks):
                    raise ValueError("评分超出 0–2")
                r["marks"] = marks
        for name in {r["role"] for r in rows}:
            report[name]["first_low_rating"] = next(
                (
                    r["turn"]
                    for r in rows
                    if r["role"] == name
                    and r["case"] == "连续核对"
                    and 0 in r.get("marks", [])
                ),
                None,
            )
        for mode in {r["mode"] for r in comparisons}:
            graded = [
                r["marks"] for r in comparisons if r["mode"] == mode and "marks" in r
            ]
            if graded:
                report[mode]["ratings"] = [
                    round(statistics.mean(col), 2) for col in zip(*graded)
                ]
    print(json.dumps(report, ensure_ascii=False, indent=2))
    for name, data in [("scores", rows), ("summary", report)]:
        (folder / (name + ".json")).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8"
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("--peak", action="store_true")
    opt = p.parse_args()
    generate(opt.folder, opt.peak)
