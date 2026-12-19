"""Session-scoped scheduling tools. All mutations and their receipts commit together."""

import json
import re, secrets
import diagnostics
from datetime import date, timedelta
from database import db, setting
from personality import allowed, current, save_turn
from persona_replies import phrase, result
from planner import (
    calendar,
    clock,
    minutes,
    fit,
    subtract,
    earliest,
    preferred_slots,
    preference,
    PERIODS,
    SPAN,
)
from schedule_language import (
    CONFIRM,
    WEEK,
    DATES,
    resolve,
    classify,
    amount,
    period,
    clean_title,
)
import memory as mem
from audit_store import operation


def mode():
    return setting("schedule_mode") or "semi"


def label(day):
    return day + " 周" + WEEK[date.fromisoformat(day).weekday()]


def get_preferences(day):
    return [
        dict(r)
        for r in db().execute(
            "SELECT * FROM records WHERE kind='偏好' AND state='已确认' ORDER BY updated DESC,id DESC"
        )
        if mem.active(r, day) and allowed(r["title"])
    ]


def get_schedule(day):
    prefs = get_preferences(day)
    slots = preferred_slots([(540, 720), (840, 1260)], prefs, [])
    slots = subtract(slots, 0, ((earliest(day) + 4) // 5) * 5)
    busy, _ = calendar(day)
    for a, b, *_ in busy:
        slots = subtract(slots, a, b)
    return slots, busy, preference(prefs)[0]


def parse_deadline(text, args):
    today = date.fromisoformat(mem.today())
    match = DATES.search(text)
    if match:
        d = resolve(match, today)
        if d > today and re.match(r"\s*(?:之前|以前|前)", text[match.end() :]):
            return d, True
        return d, False
    if "月底" in text:
        end = (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(
            days=1
        )
        return end, False
    if isinstance(args.get("deadline"), str) and args["deadline"]:
        return date.fromisoformat(args["deadline"]), False
    return None, False


def day_list(plan):
    today = date.fromisoformat(mem.today())
    due = date.fromisoformat(plan["deadline"])
    if due < today or (due - today).days > 365:
        raise ValueError("请提供今天起一年内的截止日期。")
    last = due - timedelta(days=1 if plan["strict"] else 0)
    dates = [
        (today + timedelta(days=i)).isoformat() for i in range((last - today).days + 1)
    ]
    if plan["next_week"]:
        monday = (due - timedelta(days=due.weekday())).isoformat()
        dates.sort(key=lambda d: d < monday)
    if plan.get("fixed_day"):
        dates = [d for d in dates if d == plan["deadline"]]
    return dates


def allowed_slots(plan, day):
    slots, _, pref = get_schedule(day)
    if plan.get("start") is not None:
        fixed = plan["start"]
        slots = (
            [(fixed, fixed + plan["minutes"])]
            if any(a <= fixed and fixed + plan["minutes"] <= b for a, b in slots)
            else []
        )
    if day == plan["deadline"]:
        slots = subtract(slots, plan["until"], 1440)
    for avoid in plan["avoid"]:
        if avoid["day"] == day:
            slots = subtract(slots, *PERIODS.get(avoid["period"], (0, 1440)))
    return slots, pref


def schedule_parts(plan, parts, kept=(), target="", preferred=""):
    result = list(kept)
    dates = day_list(plan)
    if target:
        dates = [target] if target in dates else []
    cache = {}
    for i, part in enumerate(parts):
        selected = None
        # Spread a multi-day project over the requested week, leaving the deadline clear.
        order = dates
        if plan["next_week"] and not kept and len(parts) > 1 and not target:
            due = date.fromisoformat(plan["deadline"])
            first = (due - timedelta(days=due.weekday())).isoformat()
            work = [d for d in dates if d >= first and d < plan["deadline"]]
            if len(work) >= len(parts):
                offset = i * (len(work) - 1) // (len(parts) - 1)
                order = (
                    work[offset:] + work[:offset] + [d for d in dates if d not in work]
                )
        for second, fallback in (
            (False, False),
            (False, True),
            (True, False),
            (True, True),
        ):
            for day in order:
                taken = [s for s in result if s["day"] == day]
                if taken and not second:
                    continue
                if day not in cache:
                    cache[day] = allowed_slots(plan, day)
                slots, pref = cache[day]
                for s in taken:
                    slots = subtract(
                        slots, minutes(s["start"]) - 10, minutes(s["end"]) + 10
                    )
                x = fit(slots, part["minutes"], preferred or plan["period"] or pref)
                if x is None and fallback and not (preferred or plan["period"]):
                    x = fit(slots, part["minutes"], "")
                if x is not None:
                    selected = part | dict(
                        day=day, start=clock(x), end=clock(x + part["minutes"])
                    )
                    break
            if selected:
                break
        if not selected:
            raise ValueError(
                "期限前没有符合要求的完整空档。请调整截止日期、时长或指定时段。没有写入日历。"
            )
        result.append(selected)
    plan["slots"] = sorted(result, key=lambda s: (s["day"], s["start"]))


def fill(plan, args):
    if not plan["deadline"] or not plan["minutes"] or not plan["title"]:
        return
    n = plan["minutes"]
    if not 1 <= n <= 3600:
        raise ValueError("暂支持 1 至 3600 分钟，请核对总时长。")
    count = 1 if plan.get("start") is not None else (n + 119) // 120
    steps = args.get("steps")
    if (
        not isinstance(steps, list)
        or len(steps) != count
        or not all(
            isinstance(t, str)
            and 0 < len(t.strip()) <= 100
            and not SPAN.search(t)
            and allowed(t)
            for t in steps
        )
    ):
        steps = [
            plan["title"] + (f"（{i + 1}/{count}）" if count > 1 else "")
            for i in range(count)
        ]
        if count == 3 and "论文" in plan["title"]:
            steps = [
                plan["title"] + " · " + t
                for t in ("查阅资料与大纲", "撰写初稿", "修改与校对")
            ]
    schedule_parts(
        plan,
        [
            dict(minutes=n // count + (i < n % count), title=steps[i])
            for i in range(count)
        ],
    )


def exact_time(text):
    timing = re.search(
        r"(?<!\d)([01]?\d|2[0-3]|十[一二]?|[一二两三四五六七八九])(?:[:：]([0-5]\d)|点(半)?)(之前|前|截止)?",
        text,
    )
    if not timing:
        return None, 1440
    hour = timing[1].replace("两", "二")
    hr = (
        int(hour)
        if hour.isdigit()
        else "一二三四五六七八九十".index(hour) + 1
        if len(hour) == 1
        else 10 + "一二".index(hour[-1]) + 1
    )
    if hr < 12 and period(text) in ("下午", "晚上"):
        hr += 12
    t = hr * 60 + int(timing[2] or (30 if timing[3] else 0))
    if timing[4] or re.search("截止|截至|最晚", text):
        return None, t
    return t, 1440


def create_plan(text, args):
    due, strict = parse_deadline(text, args)
    title = args.get("title")
    if (
        not isinstance(title, str)
        or not title.strip()
        or len(title) > 150
        or SPAN.search(title)
    ):
        title = clean_title(text)
    start, until = exact_time(text)
    plan = dict(
        title=title.strip(),
        note=text,
        deadline=due.isoformat() if due else "",
        strict=strict,
        minutes=amount(text),
        period=period(text) if start is None and until == 1440 else "",
        next_week="下周" in text or "下星期" in text,
        avoid=[],
        slots=[],
        until=until,
        start=start,
    )
    plan["fixed_day"] = bool(
        due
        and not strict
        and not re.search("截止|截至|之前|以前|期限|最晚|前完成|前交", text)
        and re.search("开会|会议|预约|面试|日程|明晚|明天上午|明天下午|明天晚上", text)
    )
    if start is not None:
        plan["fixed_day"] = True
        if span := SPAN.search(text):
            length = minutes(span[2]) - minutes(span[1])
            if length <= 0:
                raise ValueError("请核对起止时间，暂不支持跨午夜")
            plan["minutes"] = length
            plan["title"] = SPAN.sub("", plan["title"]).strip()
    plan["estimated"] = plan["minutes"] is None
    if plan["estimated"]:
        plan["minutes"] = 30
    fill(plan, args)
    return plan


def modify_plan(plan, text, args):
    dates = list(DATES.finditer(text))
    today = date.fromisoformat(mem.today())
    if (
        not plan["slots"]
        or amount(text)
        or re.search("截止|期限|总共|总计|总时长", text)
    ):
        if not plan["title"]:
            plan["title"] = clean_title(text)
        if dates:
            d, strict = parse_deadline(text, args)
            plan.update(deadline=d.isoformat(), strict=strict, next_week="下周" in text)
        if amount(text):
            plan.update(minutes=amount(text), estimated=False)
        if period(text):
            plan["period"] = period(text)
        plan["slots"] = []
        fill(plan, args)
        return plan
    old = plan["slots"]
    index = re.search(r"第([一二三四五六七八九十\d]+)[段次项天]", text)
    target = ""
    part = period(text)
    if index:
        k = (
            int(index[1])
            if index[1].isdigit()
            else "一二三四五六七八九十".find(index[1]) + 1
        )
        moving = old[k - 1 : k] if k > 0 else []
    elif dates:
        m = dates[0]
        if m[6] and not m[5]:
            moving = [
                s
                for s in old
                if WEEK[date.fromisoformat(s["day"]).weekday()]
                == m[6].replace("天", "日")
            ]
        else:
            moving = [s for s in old if s["day"] == resolve(m, today).isoformat()]
        if not moving and len(old) == 1 and re.search("到|挪|换成|改成", text):
            moving = old[:]
    elif len(old) == 1:
        moving = old[:]
    elif args.get("avoid"):
        moving = [s for s in old if s["day"] == args["avoid"]]
    else:
        moving = []
    if not moving:
        raise ValueError(
            "请指出要换的日期或第几段，例如「第 2 段换个时间」。原草稿没有改变。"
        )
    dest = (
        dates[-1]
        if dates
        and (
            len(dates) > 1
            or index
            or re.search("到|挪至|改成|换成", text[: dates[0].start()])
        )
        else None
    )
    if dest:
        d = resolve(dest, today)
        if dest[6] and not dest[5]:
            prior = date.fromisoformat(moving[0]["day"])
            d = prior + timedelta(days=d.weekday() - prior.weekday())
        target = d.isoformat()
    elif (
        isinstance(args.get("target"), str)
        and args["target"]
        and re.search("到|改成|换成", text)
    ):
        target = args["target"]
    desired = period(text[dest.end() :]) if dest else ""
    switch = re.search(
        r"(?:改到|调到|改为|改成|换到|挪到|改在)(?:今天|当天)?(早上|上午|下午|晚上|晚间)",
        text,
    )
    if switch and not dest:
        desired = period(switch[1])
        target = target or moving[0]["day"]
    requested, _ = exact_time(text)
    if requested is not None and re.search("改到|改成|挪到|换成|调到|改为|改在", text):
        target = target or moving[0]["day"]
        desired = ""
        if len(old) == 1:
            plan.update(start=requested, period="")
        else:
            if not any(
                a <= requested and requested + moving[0]["minutes"] <= b
                for a, b in allowed_slots(plan, target)[0]
            ):
                raise ValueError("指定时段不可用，原草稿没有改变。")
            if any(
                s["day"] == target
                and minutes(s["start"]) < requested + moving[0]["minutes"]
                and minutes(s["end"]) > requested
                for s in old
                if s not in moving
            ):
                raise ValueError("指定时段与其他步骤重叠。")
            if target not in day_list(plan):
                raise ValueError("指定日期超出期限。")
            moving[0].update(
                day=target,
                start=clock(requested),
                end=clock(requested + moving[0]["minutes"]),
            )
            plan["slots"] = sorted(old, key=lambda s: (s["day"], s["start"]))
            return plan
    if not target:
        for s in moving:
            a, b = PERIODS.get(part, (0, 0))
            avoid = part if a <= minutes(s["start"]) < b else ""
            plan["avoid"].append(dict(day=s["day"], period=avoid))
    if switch and desired and len(old) == 1:
        plan.update(start=None, period=desired)
    if target and plan.get("fixed_day"):
        plan["deadline"] = target
    schedule_parts(plan, moving, [s for s in old if s not in moving], target, desired)
    return plan


def describe(plan):
    missing = [
        label
        for key, label in (
            ("title", "要做的事"),
            ("deadline", "截止日期"),
            ("minutes", "预计总时长（如 2 小时）"),
        )
        if not plan[key]
    ]
    if missing:
        return "还需要" + "、".join(missing) + "。请补充后再安排。尚未写入日历。"
    cutoff = label(plan["deadline"]) + (
        " 之前"
        if plan["strict"]
        else " " + clock(plan["until"]) + " 前"
        if plan["until"] < 1440
        else " 当天截止"
    )
    estimate = "暂估" if plan["estimated"] else "共 "
    lines = [f"{plan['title']} · {estimate}{plan['minutes']} 分钟\n{cutoff}"]
    for i, s in enumerate(plan["slots"], 1):
        lines.append(f"{i}. {label(s['day'])} {s['start']}–{s['end']}  {s['title']}")
    return "\n".join(lines)


def confirm_plan(plan, token, channel):
    if mode() == "manual":
        raise ValueError("当前为手动模式，仅提供建议，未写入日历。")
    if not plan["slots"]:
        raise ValueError(describe(plan))
    for a, b in zip(plan["slots"], plan["slots"][1:]):
        if a["day"] == b["day"] and a["end"] > b["start"]:
            raise ValueError("时段重叠，请重新安排。")
    for s in plan["slots"]:
        if s["day"] not in day_list(plan) or not any(
            a <= minutes(s["start"]) < minutes(s["end"]) <= b
            for a, b in allowed_slots(plan, s["day"])[0]
        ):
            raise ValueError(
                "时段已过或出现新冲突，整组都未写入。请说明要换的日期或第几段。"
            )
    duplicate = (
        db()
        .execute(
            "SELECT 1 FROM sources s JOIN records r ON s.id=r.source WHERE s.name='对话排程' AND r.kind='任务' AND r.day=? AND substr(s.body,1,?)=?",
            (plan["deadline"], len(plan["note"]) + 1, plan["note"] + "\n"),
        )
        .fetchone()
    )
    if (
        duplicate
        or db()
        .execute(
            "SELECT 1 FROM records WHERE kind='任务' AND day=? AND title=? AND state!='已失效' AND (expires='' OR expires>=?)",
            (plan["deadline"], plan["title"], mem.today()),
        )
        .fetchone()
    ):
        raise ValueError("已有同名同截止日任务，未重复创建。请在资料库核对。")
    sid = (
        db()
        .execute(
            "INSERT INTO sources(name,body,channel,digest) VALUES('对话排程',?,?,?)",
            (plan["note"] + "\n" + describe(plan), channel, "chat:" + token),
        )
        .lastrowid
    )
    stamp = mem.now()

    def insert(kind, title, day):
        return (
            db()
            .execute(
                "INSERT INTO records(source,kind,title,day,state,created,updated) VALUES(?,?,?,?,'已确认',?,?)",
                (sid, kind, title, day, stamp, stamp),
            )
            .lastrowid
        )

    task = insert("任务", plan["title"], plan["deadline"])
    for i, s in enumerate(plan["slots"]):
        event = insert("日程", f"{s['start']}–{s['end']} {s['title']}", s["day"])
        db().execute(
            "INSERT INTO plan_links VALUES(?,?,?)", (token + ":" + str(i), event, task)
        )
    mem.index(db(), sid)
    mem.index_records(db())
    return sid


def undo_plan(row, plan):
    sid = row["source"]
    records = (
        db().execute("SELECT version FROM records WHERE source=?", (sid,)).fetchall()
    )
    if len(records) != len(plan["slots"]) + 1 or any(r[0] != 1 for r in records):
        raise ValueError("这组安排已有后续修改，未删除任何记录。请在日历逐项核对。")
    db().execute("UPDATE chat_plans SET source=NULL WHERE token=?", (row["token"],))
    db().execute("DELETE FROM records WHERE source=?", (sid,))
    db().execute("DELETE FROM sources WHERE id=?", (sid,))
    db().execute("DELETE FROM reports WHERE instr(body,?)>0", (plan["title"],))


def latest(sid, pid, status):
    return (
        db()
        .execute(
            """SELECT p.* FROM chat_plans p JOIN turns t ON p.turn=t.id
        WHERE t.session=? AND t.persona=? AND p.status=? ORDER BY p.turn DESC LIMIT 1""",
            (sid, pid, status),
        )
        .fetchone()
    )


@diagnostics.timed("排程识别")
def handle(text, sid, channel, cancel=None, seen=None):
    if (
        setting("retention") == "0"
        or not allowed(text)
        or text.startswith(("不要保存", "不记忆", "这次不要记录"))
    ):
        return None
    pid = current()["persona"]
    last = (
        db()
        .execute(
            "SELECT id FROM turns WHERE session=? ORDER BY id DESC LIMIT 1", (sid,)
        )
        .fetchone()
    )
    last_id = last[0] if last else 0
    row = latest(sid, pid, "draft")
    draft = json.loads(row["body"]) if row and allowed(row["body"]) else None
    initial = mode()
    immediate = bool(draft and row["turn"] == last_id)
    op, args = classify(text, draft, immediate)
    if not op:
        if re.fullmatch(CONFIRM, text.strip(" 。！!，,~～")):
            committed = latest(sid, pid, "committed")
            if committed and committed["turn"] == last_id:
                raise ValueError("这组安排已在日历中，没有重复添加。")
        return None
    if op == "undo_plan" and immediate:
        op = "cancel"
    if seen is not None and seen != last_id:
        raise ValueError("会话已更新，请重新打开再操作。")
    plan = None
    token = row["token"] if row else None
    if op == "create_plan":
        plan = create_plan(text, args)
        token = secrets.token_hex(16)
    elif op == "modify_plan":
        plan = modify_plan(draft, text, args)
    elif op == "confirm_plan":
        plan = draft
    elif op == "undo_plan":
        row = latest(sid, pid, "committed")
        if (
            not row
            or db()
            .execute(
                "SELECT 1 FROM scheduling_log WHERE turn=? AND action='undo_plan'",
                (last_id,),
            )
            .fetchone()
        ):
            raise ValueError("当前会话没有可以直接撤回的排程。")
        if row["turn"] != last_id and text.strip(" 。！!") in ("撤回", "撤销"):
            raise ValueError("要撤回本会话最近的整组日历安排，请明确回复「撤回排程」。")
        token = row["token"]
        plan = json.loads(row["body"])
    if cancel and cancel.is_set():
        return None
    if plan and not allowed(json.dumps(plan, ensure_ascii=False)):
        raise ValueError("排程包含禁记词，未保存。")
    actor = "系统" if initial == "auto" and op == "create_plan" else "用户"
    label_op = {
        "create_plan": "创建安排",
        "modify_plan": "调整草稿",
        "confirm_plan": "确认入历",
        "cancel": "取消草稿",
        "undo_plan": "撤回排程",
    }.get(op, "查看安排")
    with operation(actor, "对话排程 · " + label_op, "locked"), db():
        db().execute("BEGIN IMMEDIATE")
        now_last = (
            db()
            .execute(
                "SELECT id FROM turns WHERE session=? ORDER BY id DESC LIMIT 1", (sid,)
            )
            .fetchone()
        )
        if (
            (now_last[0] if now_last else 0) != last_id
            or mode() != initial
            or setting("retention") == "0"
            or int(setting("active_persona")) != pid
        ):
            raise ValueError("会话或设置已更新，请刷新后重试。")
        source, status = None, ""
        if op == "get_schedule":
            d, _ = parse_deadline(text, args)
            day = d.isoformat() if d else mem.today()
            slots, busy, _ = get_schedule(day)
            answer = (
                label(day)
                + "\n可用时段 · "
                + ("、".join(clock(a) + "–" + clock(b) for a, b in slots) or "无")
                + "\n"
                + ("\n".join(b[2] for b in busy) or "没有已登记的占用。")
            )
        elif op == "get_preferences":
            answer = "排程偏好\n" + (
                "\n".join(
                    f"#{r['source']} {r['title']}" for r in get_preferences(mem.today())
                )
                or "尚未记录偏好。"
            )
        elif op == "cancel":
            db().execute("DELETE FROM chat_plans WHERE token=?", (token,))
            answer = phrase(
                "已取消草稿，日历未变。",
                "草稿已取消，日历未变。",
                "草稿已取消，日历还是原来的安排。",
                "草稿已取消，日历没动哦！",
            )
        elif op == "undo_plan":
            undo_plan(row, plan)
            status = "undone"
            answer = (
                phrase("已撤回", "已撤回", "好的，已撤回", "好啦，已撤回")
                + f"「{plan['title']}」和关联的 {len(plan['slots'])} 段日程。"
            )
        else:
            if op == "create_plan" and row:
                db().execute("DELETE FROM chat_plans WHERE token=?", (row["token"],))
            if op == "confirm_plan" or (
                initial == "auto"
                and plan["slots"]
                and not re.search("只建议|先看看|先给我|先不|草稿|不要写入", text)
            ):
                source = confirm_plan(plan, token, channel)
                status = "committed"
                answer = (
                    f"已加入日历 · 来源 #{source}\n"
                    + describe(plan)
                    + "\n可回复「撤回排程」撤回这一组。"
                )
            else:
                status = "draft"
                answer = describe(plan)
                if plan["slots"]:
                    answer = (
                        ("排程建议" if initial == "manual" else "排程草稿")
                        + " · 尚未写入日历\n"
                        + answer
                    )
                    answer += (
                        "\n"
                        + phrase(
                            "可直接说明要调整哪一段。",
                            "可指定时段调整。",
                            "哪段时间不合适，直接说就好，可以再调。",
                            "想换哪一段，尽管说！",
                        )
                        + (
                            "手动模式只提供建议。"
                            if initial == "manual"
                            else "回复「可以」加入日历，或回复「取消草稿」。"
                        )
                    )
        if status == "draft":
            answer = result("draft", answer)
        elif op in ("get_schedule", "get_preferences"):
            answer = result("list", answer)
        else:
            answer = result("done", answer)
        if not allowed(text + answer) or (cancel and cancel.is_set()):
            raise ValueError("已停止或命中禁记词，未保存。")
        stamp = mem.now()
        db().execute(
            "INSERT OR IGNORE INTO sessions VALUES(?,?,?)",
            (sid, "QQ 私聊" if channel == "QQ" else text[:32], stamp),
        )
        turn = save_turn(stamp, channel, text, answer, sid)
        db().execute("INSERT INTO scheduling_log VALUES(?,?)", (turn, op))
        if status:
            db().execute(
                """INSERT INTO chat_plans VALUES(?,?,?,?,?) ON CONFLICT(token) DO UPDATE SET
              turn=excluded.turn,status=excluded.status,body=excluded.body,source=excluded.source""",
                (token, turn, status, json.dumps(plan, ensure_ascii=False), source),
            )
    return answer
