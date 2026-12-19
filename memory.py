"""Local retrieval, temporal validity and activity summaries."""

import re
import diagnostics
import os
from recall import importance, identity, related, trust, LEVELS, summary
import threading
from collections import Counter
from datetime import datetime, timedelta, date
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
KINDS = [
    "个人信息",
    "偏好",
    "经历",
    "人物",
    "项目",
    "目标",
    "任务",
    "日程",
    "笔记",
    "反思",
]
MODEL = Path(__file__).resolve().parent / "private" / "bge"
BATCH = max(1, min(12, int(os.getenv("MYAI_BATCH", "12"))))
lock = threading.Lock()
encoder = None


def now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def today():
    return now()[:10]


def migrate(c):
    c.execute("BEGIN IMMEDIATE")
    columns = {r[1] for r in c.execute("PRAGMA table_info(records)")}
    for name in (
        "created",
        "updated",
        "expires",
        "topic",
        "tags",
        "completed",
        "since",
    ):
        if name not in columns:
            c.execute(f"ALTER TABLE records ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
    c.execute("UPDATE records SET created=?,updated=? WHERE created=''", (now(), now()))
    c.executescript("""
    CREATE TABLE IF NOT EXISTS turns(id INTEGER PRIMARY KEY, stamp TEXT, channel TEXT, question TEXT, answer TEXT);
    CREATE TABLE IF NOT EXISTS reports(period TEXT PRIMARY KEY, body TEXT);
    CREATE TABLE IF NOT EXISTS record_vectors(record INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE, value BLOB);
    CREATE TRIGGER IF NOT EXISTS refresh_record AFTER UPDATE OF title,tags,topic ON records BEGIN
        DELETE FROM record_vectors WHERE record=old.id;
    END;
    CREATE TABLE IF NOT EXISTS vectors(source INTEGER REFERENCES sources(id) ON DELETE CASCADE, part INTEGER, value BLOB, PRIMARY KEY(source,part));
    CREATE VIRTUAL TABLE IF NOT EXISTS fulltext USING fts5(content,tokenize='trigram');
    CREATE TRIGGER IF NOT EXISTS index_source AFTER INSERT ON sources BEGIN
        INSERT INTO fulltext(rowid,content) VALUES(new.id,new.body);
    END;
    CREATE TRIGGER IF NOT EXISTS drop_source AFTER DELETE ON sources BEGIN
        DELETE FROM fulltext WHERE rowid=old.id;
    END;
    INSERT INTO fulltext(rowid,content) SELECT id,body FROM sources WHERE id NOT IN (SELECT rowid FROM fulltext);
    CREATE INDEX IF NOT EXISTS by_source ON records(source);
    CREATE INDEX IF NOT EXISTS by_topic ON records(topic,state);
    """)


def active(r, day):
    return (
        r["state"] != "已失效"
        and (not r["expires"] or r["expires"] >= day)
        and (not r["since"] or r["since"] <= day)
    )


def available():
    return (MODEL / "model_quantized.onnx").exists() and (
        MODEL / "tokenizer.json"
    ).exists()


def encode(texts):
    global encoder
    import numpy as np

    with lock:
        if encoder is None:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            tok = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
            tok.enable_truncation(max_length=384)
            tok.enable_padding()
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = int(os.getenv("MYAI_THREADS", "3"))
            encoder = (
                tok,
                ort.InferenceSession(
                    str(MODEL / "model_quantized.onnx"),
                    opts,
                    providers=["CPUExecutionProvider"],
                ),
            )
        tok, session = encoder
        batch = tok.encode_batch(texts)
        inputs = {
            "input_ids": np.array([b.ids for b in batch], dtype=np.int64),
            "attention_mask": np.array(
                [b.attention_mask for b in batch], dtype=np.int64
            ),
            "token_type_ids": np.array([b.type_ids for b in batch], dtype=np.int64),
        }
        v = session.run(None, {i.name: inputs[i.name] for i in session.get_inputs()})[
            0
        ][:, 0, :]
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-8)


def chunks(body):
    return [body[i : i + 350] for i in range(0, len(body), 300)]


def index(c, sid):
    if not available():
        return
    row = c.execute("SELECT body FROM sources WHERE id=?", (sid,)).fetchone()
    if not row:
        return
    parts = chunks(row[0])
    for offset in range(0, len(parts), BATCH):
        values = encode(parts[offset : offset + BATCH])
        c.executemany(
            "INSERT OR REPLACE INTO vectors VALUES(?,?,?)",
            [(sid, offset + i, v.tobytes()) for i, v in enumerate(values)],
        )


def index_records(c):
    if not available():
        return
    missing = c.execute(
        "SELECT id,title,tags,topic FROM records WHERE id NOT IN (SELECT record FROM record_vectors)"
    ).fetchall()
    for i in range(0, len(missing), BATCH):
        batch = missing[i : i + BATCH]
        values = encode([" ".join(row[1:]) for row in batch])
        c.executemany(
            "INSERT OR REPLACE INTO record_vectors VALUES(?,?)",
            [(row[0], v.tobytes()) for row, v in zip(batch, values)],
        )


def vector_scores(cursor, query):
    """Bound temporary storage to one batch, without retaining stale vectors."""
    import numpy as np

    while batch := cursor.fetchmany(128):
        rows = np.frombuffer(b"".join(row[-1] for row in batch), dtype=np.float32)
        scores = np.einsum("ij,j->i", rows.reshape(len(batch), -1), query)
        for row, score in zip(batch, scores):
            yield row, float(score)


@diagnostics.timed("记忆检索")
def search(c, q, historical=False, limit=18, review=False, *, turn=None):
    day = today()
    planning = bool(
        re.search("计划|安排|待办|规划|今天|明天|本周|下周|目标|最近|复盘", q)
    )
    if turn:
        planning = turn.broad_plan
    q = q.lower().strip()
    grams = set(q[i : i + 2] for i in range(len(q) - 1)) or {q}
    semantic = {}
    record_scores = {}
    # Focused social turns require a literal link. Skip unused vector inference.
    if (
        not (turn and turn.focus)
        and available()
        and c.execute("SELECT 1 FROM vectors LIMIT 1").fetchone()
    ):
        expanded = q
        if re.search("吃|饭|餐|外卖|美食", q):
            expanded += " 饮食口味偏好 忌口"
        if re.search("安排|作息|几点", q):
            expanded += " 时间习惯 个人偏好"
        query = encode([expanded])[0]
        for row, score in vector_scores(
            c.execute("SELECT record,value FROM record_vectors"), query
        ):
            record_scores[row[0]] = score
        for row, score in vector_scores(
            c.execute("SELECT source,part,value FROM vectors"), query
        ):
            sid, part = row[:2]
            if score > semantic.get(sid, (0, 0))[0]:
                semantic[sid] = (score, part)
    hits = set()
    if len(q) >= 3:
        hits = {
            r[0]
            for r in c.execute(
                "SELECT rowid FROM fulltext WHERE fulltext MATCH ?",
                ('"' + q.replace('"', '""') + '"',),
            )
        }
    rows = c.execute("""SELECT r.*,s.name,p.level priority,coalesce(a.hits,0) hits FROM records r JOIN sources s ON s.id=r.source
        LEFT JOIN memory_activity a ON a.record=r.id LEFT JOIN memory_priority p ON p.record=r.id ORDER BY r.id DESC""").fetchall()
    # Preserve literal matches (including short and Unicode queries).
    # Stream each eligible source once, never one copy per linked record.
    ids = list(
        {
            r["source"]
            for r in rows
            if review or r["name"] != "文字记录" or r["kind"] == "笔记"
        }
        - hits
    )
    for offset in range(0, len(ids), 500):
        group = ids[offset : offset + 500]
        params = ",".join("?" for _ in group)
        for sid, body in c.execute(
            f"SELECT id,body FROM sources WHERE id IN ({params})", group
        ):
            if q in body.lower():
                hits.add(sid)
    blocked = c.execute("SELECT value FROM settings WHERE key='blocked'").fetchone()
    words = (
        [s.strip().casefold() for s in blocked[0].splitlines() if s.strip()]
        if blocked
        else []
    )
    if turn:
        private = {r[0] for r in c.execute("SELECT source FROM private_sources")}
        if private:
            rows = [r for r in rows if r["source"] not in private]
    links = related(
        [
            r
            for r in rows
            if r["state"] in ("已确认", "已完成")
            and (historical or active(r, day))
            and not any(w in (r["title"] + r["tags"]).casefold() for w in words)
        ],
        q,
    )
    results = []
    for r in rows:
        if not historical and not active(r, day):
            continue
        if (
            not review
            and r["state"] == "待确认"
            and r["kind"] not in ("任务", "日程", "笔记")
        ):
            continue
        sid = r["source"]
        text = " ".join(
            r[k] for k in ("title", "kind", "topic", "tags", "name", "day")
        ).lower()
        sim, part = semantic.get(sid, (0, 0))
        use_body = review or r["name"] != "文字记录" or r["kind"] == "笔记"
        sim = max(sim if use_body else 0, record_scores.get(r["id"], 0))
        direct = q in text or (use_body and sid in hits)
        overlap = sum(t in text for t in grams)
        why = []
        if direct or overlap:
            why.append("关键词")
        if sim >= 0.36:
            why.append("语义相近")
        relevant = (
            planning
            and r["kind"] in ("偏好", "日程", "目标", "任务", "项目")
            and r["state"] != "已完成"
        )
        if relevant:
            why.append("规划依据")
        if r["id"] in links:
            why.append("关联 · " + links[r["id"]])
        boost = 0
        if turn and r["day"] in turn.days and r["kind"] in ("日程", "任务"):
            why.append("日期匹配")
        if turn and turn.preferences and r["kind"] == "偏好":
            why.append("偏好查询")
        if not why:
            continue
        if turn:
            boost = turn.rank(r, direct, sim >= 0.36, r["id"] in links)
            if boost is None:
                continue
        score = (
            boost
            + 10 * direct
            + min(6, overlap)
            + sim * 5
            + 4 * relevant
            + 2 * int(r["id"] in links)
            + importance(r)
            - 1
            + int(r["state"] == "已确认")
        )
        results.append((score, r, direct, part, why))
    # Keep all provenances, but only materialize selected excerpts.
    found = {}
    snippets = {}
    for _, r, direct, part, why in sorted(results, key=lambda x: -x[0]):
        key = r["id"] if review else identity(r)
        sid = r["source"]
        if key in found:
            if sid not in found[key]["sources"]:
                found[key]["sources"].append(sid)
            continue
        if len(found) >= limit:
            if review:
                break
            continue
        excerpt = ""
        if r["kind"] == "笔记" or r["name"] != "文字记录":
            slot = (sid, None if direct else part)
            if slot not in snippets:
                source = c.execute(
                    "SELECT body FROM sources WHERE id=?", (sid,)
                ).fetchone()
                if not source:
                    continue
                body = source[0]
                start = max(0, body.lower().find(q) - 100) if direct else part * 300
                snippets[slot] = body[start : start + 350]
            excerpt = snippets[slot]
        if turn and not turn.safe(r["title"] + excerpt + r["tags"], r["name"], r["topic"]):
            continue
        result = {
            k: r[k]
            for k in (
                "id",
                "source",
                "name",
                "kind",
                "title",
                "day",
                "state",
                "tags",
                "since",
                "expires",
            )
        }
        result.update(
            importance=importance(r),
            trust=trust(r, day),
            reason=" · ".join(why + [LEVELS[importance(r)], trust(r, day)]),
            excerpt=excerpt,
            sources=[sid],
        )
        found[key] = result
    return list(found.values())


def earlier(c, sid, pid, question, exclude, skip, forbidden):
    rows = c.execute(
        """SELECT t.id,t.stamp,t.question,t.answer,l.action
        FROM turns t LEFT JOIN scheduling_log l ON t.id=l.turn
        WHERE t.session=? AND t.persona=? AND t.id!=? ORDER BY t.id DESC LIMIT -1 OFFSET ?""",
        (sid, pid, exclude, skip),
    )
    safe = (
        r
        for r in rows
        if not r["action"] and not forbidden(r["question"] + " " + r["answer"])
    )
    return summary(safe, question, limit=6)


def recall_excerpt(earlier):
    selected = [t["text"] for t in earlier if t["matched"]]
    return "早期会话摘录\n" + "\n".join(selected) if selected else ""


def report(c, day, period):
    start = {
        "日": day,
        "周": day - timedelta(days=day.weekday()),
        "月": day.replace(day=1),
    }[period]
    last = day.isoformat()
    first = start.isoformat()
    rows = [
        dict(r)
        for r in c.execute("SELECT * FROM records")
        if active(r, last) and r["created"][:10] <= last and r["state"] != "待确认"
    ]
    tasks = [r for r in rows if r["kind"] == "任务"]
    due = [r for r in tasks if first <= r["day"] <= last]
    done = [r for r in tasks if first <= r["completed"][:10] <= last]
    overdue = [
        r
        for r in tasks
        if r["day"]
        and r["day"] < last
        and (r["state"] != "已完成" or r["completed"][:10] > last)
    ]
    count = sum(r["state"] == "已完成" and r["completed"][:10] <= last for r in due)
    lines = [
        f"{first} 至 {last} · {period}报",
        f"完成 {len(done)} 项 · 到期任务完成 {count}/{len(due)} · 逾期 {len(overdue)} 项",
    ]
    scheduled = [
        r for r in rows if r["kind"] in ("日程", "任务") and first <= r["day"] <= last
    ]
    completed = [
        r
        for r in scheduled
        if r["state"] == "已完成" and r["completed"] and r["completed"][:10] <= last
    ]
    lines.append(f"任务与日程 · 计划 {len(scheduled)} 项，已完成 {len(completed)} 项")
    for h in c.execute(
        """SELECT action,stamp,json_extract(before_json,'$.day') as original_day,
            json_extract(before_json,'$.title') as original_title FROM adjustments
            WHERE undone='' AND action IN ('顺延','拆分') AND substr(stamp,1,10) BETWEEN ? AND ? ORDER BY id""",
        (first, last),
    ):
        lines.append(
            f"{h['stamp'][:10]} · {h['action']} · 原计划 {h['original_day']} {h['original_title']}"
        )
    for r in completed:
        lines.append(
            f"计划 {r['day']} · {r['title']} · 实际完成 {r['completed'][:16].replace('T', ' ')}"
        )
    for r in done:
        if r in scheduled:
            continue
        lines.append("已完成 · " + r["title"])
    for r in overdue[:5]:
        lines.append("建议优先处理 · " + r["title"])
    for goal in [r for r in rows if r["kind"] == "目标"]:
        tags = set(goal["tags"].split())
        linked = [t for t in tasks if tags.intersection(t["tags"].split())]
        lines.append(
            "目标 · "
            + goal["title"]
            + f"（关联任务完成 {sum(t['state'] == '已完成' and t['completed'][:10] <= last for t in linked)}/{len(linked)}）"
        )
    hours = Counter(int(r["completed"][11:13]) // 6 for r in done)
    if len(done) >= 3:
        bucket, n = hours.most_common(1)[0]
        lines.append(
            f"完成记录最多的时段为 {bucket * 6:02}:00–{bucket * 6 + 6:02}:00，共 {n} 项。可尝试在这个时段安排下一项任务。"
        )
    for r in rows:
        if (
            r["kind"] in ("经历", "反思", "日程")
            and r not in completed
            and first <= (r["day"] or r["created"][:10]) <= last
        ):
            lines.append(r["kind"] + " · " + r["title"])
    return "\n".join(lines)


def summaries(c):
    day = date.fromisoformat(today())
    output = []
    for period, delta in (("日", 1), ("周", 7), ("月", day.day)):
        for d in (day, day - timedelta(days=delta)):
            body = report(c, d, period)
            output.append(body)
    return output + [
        r[0]
        for r in c.execute("SELECT body FROM reports ORDER BY period DESC LIMIT 20")
        if r[0] not in output
    ]


def archive_reports(c):
    day = date.fromisoformat(today())
    yesterday = day - timedelta(days=1)
    if not c.execute("SELECT 1 FROM records LIMIT 1").fetchone():
        return
    with c:
        for period, stamp in (
            ("日", yesterday),
            ("周", day - timedelta(days=day.weekday() + 1)),
            ("月", day - timedelta(days=day.day)),
        ):
            key = stamp.isoformat() + period
            if not c.execute("SELECT 1 FROM reports WHERE period=?", (key,)).fetchone():
                c.execute(
                    "INSERT OR IGNORE INTO reports VALUES(?,?)",
                    (key, report(c, stamp, period)),
                )
