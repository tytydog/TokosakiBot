"""Local decisions for one chat turn. Never write state or request a completion."""

import re
from datetime import date
from functools import cached_property

import memory as mem
from database import db, setting

PLAN = re.compile(r"安排|规划|计划|日程|排程|日历|待办|任务|预约|提醒|复盘|截止|有空|几点|要做什么|有什么事|有事吗")
HISTORY = re.compile(r"以前|过去|曾经|历史|当时|去年|上个月")
LOOKUP = re.compile(
    r"查找|查询|查一下|列出|出处|来源|记得|记录|资料|笔记|约定|共同经历"
    r"|(?:上次|之前).{0,12}(?:什么|哪|谁|多少|吗|？)"
)
PREFERENCES = re.compile(r"偏好|我(?:最|平时|一般)?喜欢(?:什么|哪些|吃什么|喝什么)|我的喜好")
STYLE = re.compile(r"称呼|叫我|喊我|语气|说话方式|聊天方式|回复|少用|多用|别叫|别问|别追问|别打趣|开玩笑|敬语|表情包")
LISTEN = re.compile(
    r"只想说|只想聊|听我说|陪我(?:聊|坐|待|一会|说|就|[。！]|$)"
    r"|(?:别|不要|不用|不想听|无需|不需要)(?:你|再|给我|给|提|任何|什么|的){0,4}"
    r"(?:建议|分析|讲道理|出主意|安慰|劝我)"
)
ADVICE = re.compile(r"怎么办|怎么做|该不该|给(?:我)?(?:点|个|些|一些)?建议|出个主意|帮我分析|你建议")
PRAISE = re.compile(r"夸(?:夸)?我|求夸|表扬我")
NO_PRAISE = re.compile(r"(?:别|不用|不要|不必|不需要)(?:再|你|特意|一直){0,3}(?:夸|表扬)")
FEELING = re.compile(r"难过|委屈|失落|不开心|心情不好|伤心|焦虑|退稿|好累|冷落|没人|才知道|不高兴|烦死|孤单")
# Hide quoted punctuation too, so a quoted request cannot become its own clause.
QUOTED = re.compile(
    r'“[^”]*(?:”|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|‘[^’]*(?:’|$)'
    r'|"[^"]*(?:"|$)|(?<![a-zA-Z])\'[^\']*(?:\'|$)'
)
CLAUSE = re.compile(r"([^。！？!?；;，,、：:\n]+)([。！？!?；;，,、：:\n]*)")
REPORTED = re.compile(r"(?:说|问|提议|建议|提到)(?:过|了)?$")
NEW_TOPIC = re.compile(
    r"(?:那|好吧|好啦|好)?(?:要不然?|不如)?(?:我们|咱们|咱俩|我想)?"
    r"(?:能不能|可以|请|要不)?(?:先|来|再|还是)?"
    r"(?:换(?:一?个|下|一下)?(?:轻松的|新的)?话题|(?:聊|说)(?:一?点|些)(?:别的|轻松的)|翻篇)"
    r"(?:吧|啦|好吗|好不好|行吗|可以吗|怎么样|如何|吗)?"
)
END_TOPIC = re.compile(
    r"(?:那)?(?:我们|咱们|我)?(?:先|暂时|还是)?"
    r"(?:不聊(?!天(?!气))\w{0,10}|不说这个)(?:了|啦)(?:吧|哈)?"
)
CORRECTION = re.compile(r"其实我只是|我只是|不是这个意思|你误会|我没(?:有)?(?:难过|生气|伤心|不开心)|别脑补")
PRIVATE = re.compile(r"敏感(?:信息|资料|数据|记录)|(?:个人|我的)隐私|隐私(?:信息|数据|资料)|银行卡|身份证|病史|病情|病历|家庭住址|手机号|(?<!\d)1[3-9]\d{9}(?!\d)")
TIME_WORD = re.compile(
    r"(?:下下|下|这|本)?(?:周|星期|礼拜)[一二三四五六日天]|(?:今|明|昨)(?:天|早|晚|日)"
    r"|上午|下午|晚上|早上|中午|今晚|[零一二两三四五六七八九十\d]+点(?:半)?"
)
FILLER = re.compile(r"最近|刚才|这个|那个|我是|我的|我想|我们|你们|一下|什么|怎么|可以|知道|感觉|现在|一起|之前|上次|时候|真的|喜欢|已经|还是|帮我|有点|[^\w]+")


def requests_switch(question):
    """Match standalone requests, not mentions, quoted speech or trailing fragments."""
    reported = False
    for match in CLAUSE.finditer(QUOTED.sub("…", question)):
        clause, punctuation = match.groups()
        text = clause.strip()
        skip = reported
        reported = punctuation in ("，", ",", "：", ":") and bool(REPORTED.search(text))
        if skip:
            continue
        if NEW_TOPIC.fullmatch(text):
            return True
        # “不聊工作了？” asks for confirmation, unlike “换个话题好吗？”.
        if not ("?" in punctuation or "？" in punctuation) and END_TOPIC.fullmatch(text):
            return True
    return False


def protected(text):
    from chat_memory import SECRET

    return bool(SECRET.search(text) or PRIVATE.search(text))


class Turn:
    def __init__(self, question):
        self.question = question
        self.historical = bool(HISTORY.search(question))
        self.preferences = bool(PREFERENCES.search(question))
        self.lookup = self.historical or self.preferences or bool(LOOKUP.search(question))
        self.listen = bool(LISTEN.search(question))
        self.advice = not self.listen and bool(ADVICE.search(question))
        self.praise = bool(PRAISE.search(question) and not NO_PRAISE.search(question))
        self.correct = bool(CORRECTION.search(question))
        self.feeling = bool(FEELING.search(question))
        social = self.listen or self.praise or self.correct or self.feeling
        from schedule_language import DATES, simulated_action

        self.simulated = simulated_action(question)
        self.switch = not self.lookup and requests_switch(question)
        colloquial = DATES.search(question) and re.search(
            r"忙吗|要干[嘛啥]|得干[嘛啥]|要做啥|有啥安排", question
        ) and not re.search("你|他|她", question)
        time_check = DATES.search(question) and re.search(
            "老时间|原时间|几点|改到|改成|改期|原定|[点时]，?对吧", question
        )
        self.plan = not self.simulated and bool(
            PLAN.search(question) or colloquial or time_check
        ) and (
            not social or bool(re.search("查|帮我排|怎么安排|有何安排|什么安排|几点|有哪些", question))
        )
        self.focus = self.simulated or (
            (social or self.switch) and not (self.plan or self.lookup or self.advice)
        )
        self.terms = {
            word[i : i + 2]
            for word in FILLER.split(TIME_WORD.sub(" ", question.casefold()))
            for i in range(len(word) - 1)
        }
        self.days = set()
        if self.plan:
            from schedule_language import resolve

            today = date.fromisoformat(mem.today())
            for match in DATES.finditer(question):
                try:
                    self.days.add(resolve(match, today).isoformat())
                except (ValueError, OverflowError):
                    continue

    @cached_property
    def overview(self):
        """Only a date-wide question may use the day alone as evidence."""
        return bool(self.days and re.search(
            r"有什么|有哪些|有啥|有事吗|有空|忙吗|要干[嘛啥]|要做|日程表|怎么安排"
            r"|(?:今天|明天|今早|明早|[一二三四五六日天])的?(?:安排|日程|计划)[呢？?。]*$",
            self.question,
        ))

    @cached_property
    def broad_plan(self):
        return self.plan and not self.days and not re.search(
            "提醒|闹钟|叫醒|预约|几点|不用设|没设", self.question
        )

    def overlaps(self, text):
        text = text.casefold()
        return any(text[i : i + 2] in self.terms for i in range(len(text) - 1))

    @cached_property
    def blocked(self):
        return [w.strip().casefold() for w in setting("blocked").splitlines() if w.strip()]

    def safe(self, *fields):
        text = " ".join(fields)
        return not protected(text) and not any(w in text.casefold() for w in self.blocked)

    def profile(self, row):
        text = row["title"]
        if not self.safe(text, row["tags"], row["topic"]):
            return False
        if not self.question:
            return True  # Full, local persona preview without a sample question.
        if row["topic"] == "称呼方式" or (row["kind"] == "偏好" and STYLE.search(text)):
            return True
        return (
            self.overlaps(text + " " + row["tags"] + " " + row["topic"])
            or (self.broad_plan and row["kind"] in ("偏好", "目标"))
            or (row["kind"] == "偏好" and self.preferences)
            or row["kind"] in self.question
        )

    def bond(self, row):
        return self.safe(row["body"]) and (
            not self.question
            or row["kind"] == "交流习惯"
            or self.overlaps(row["body"])
            or (row["kind"] == "约定" and self.broad_plan)
            or (self.lookup and row["kind"] in self.question)
        )

    def rank(self, row, direct, semantic, related):
        """Filter before the result limit so irrelevant high priority rows cannot crowd out facts."""
        dated = row["kind"] in ("任务", "日程")
        if (
            self.days and dated and row["day"] and row["day"] not in self.days
            and not self.historical and not direct
        ):
            # A named appointment can disprove the date suggested by the user.
            if self.overlaps(row["title"] + " " + row["tags"]):
                return 1
            return None
        if self.focus and (dated or row["state"] == "待确认"):
            return None
        if direct:
            return 4
        linked = self.overlaps(row["title"] + " " + row["tags"] + " " + row["topic"])
        if self.focus and not linked:
            return None
        if linked:
            return 3
        if self.overview and row["day"] in self.days and (
            dated or (row["kind"] == "笔记" and TIME_WORD.search(row["title"]))
        ):
            return 3
        if row["kind"] in self.question:
            return 2
        if (self.days or (self.plan and not self.broad_plan)) and not (related or self.lookup):
            return None
        if self.plan or self.lookup or related:
            return 0
        if dated and not re.search("哪天|什么时候|周[一二三四五六日天]|有事吗", self.question):
            return None
        return 0 if semantic else None

    def records(self):
        if self.simulated:
            return []
        return mem.search(db(), self.question, self.historical, turn=self)

    def history(self, recent, earlier):
        # Change the request context only. The stored turns remain searchable.
        if self.switch and not (self.plan or self.correct or self.advice):
            return [], []
        recent = [
            pair for pair in recent
            if not protected(" ".join(pair))
            and not (self.focus and PLAN.search(" ".join(pair)) and not self.overlaps(pair[0]))
        ]
        earlier = [
            row for row in earlier
            if not protected(row["text"]) and (self.lookup or row["matched"])
            and (not self.focus or self.overlaps(row["text"]))
        ]
        return recent, earlier

    def guidance(self, config):
        if not self.question:
            return ""
        lines = ["交流方式尊重本轮明示要求。称呼和习惯自然融入，旧事只在切题时提及。"]
        if self.switch:
            lines.append("顺着新话题聊，别带回旧事。只能想象对方描述的场景，不能说自己看见了或描述自己的周围。")
        if self.simulated:
            lines.append("如实说明未执行，不声称已设，不引入其他安排。")
        elif self.listen:
            lines.append("倾听为主，不打趣、不追问、不主动建议，仍回答明示问题。")
        elif self.plan:
            lines.append("只答所问，保留原时间与更正的区别，不另推日期。区分建议、待确认与已执行；待核实项请用户核实，不提议代为联络或外部核查。")
        elif self.correct:
            lines.append("采纳用户纠正，只回应新说法，彻底放下旧推测和相关暗示，不追问原因。")
        elif self.praise:
            lines.append("只夸这次具体做得好的地方，肯定本人努力，不反问、贴标签、编造细节或翻旧账。")
        elif self.feeling:
            lines.append("先回应弦外之音里可能的落差。潜台词仅是假设，不断言动机或情绪，不用“好看就行”“没什么”淡化感受，不打趣或急着解决。")
        else:
            lines.append("随本轮话题切换。情绪不确定就留余地，不沿用旧推测。")
        if self.advice:
            lines.append("用户在求建议，结合处境给可选的下一步，不替人决定。")
        if not (self.listen or self.plan or self.simulated or self.correct or self.praise):
            if self.feeling:
                lines.append("话少也要让对方知道你在听，允许对方纠正。")
            elif config["initiative"] <= 2:
                lines.append("回应后自然收住，非必要不追问。")
            elif config["initiative"] >= 4 and not re.search("别问|别追问|不要问|不想说|不用问", self.question):
                lines.append("合适时顺着话题接一句或问一个问题，不强行延伸。")
            if not (self.feeling or re.search(
                r"(?:别|不要|不想|不用)(?:再)?(?:逗|开玩笑|打趣)|认真点", self.question
            )):
                lines.append("轻松时可善意打趣。" if config["humor"] >= 4 else "不刻意抖机灵。")
        if not self.listen and re.search(
            "怎么看|同意|对不对|对吧|意见|支持我|你觉得", self.question
        ):
            lines.append("有异议就温和说明，不盲从。" if config["rationality"] <= 2 else "有异议先点明分歧和依据。")
        if config["closeness"] <= 2:
            lines.append("称呼克制，不擅自套近乎。")
        elif config["closeness"] >= 4:
            lines.append("可自然表达关心，尊重对方距离。")
        lines.append("短句、语气词和分段随人设，不靠口头禅。")
        return "\n" + "".join(lines)
