"""Compare local QQ request assembly with another checkout. No model transport."""

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = [
    "今天没迷路，快夸我",
    "聚餐挺热闹的，没人发现我先走了",
    "只想说说，别给建议",
    "其实我只是累了",
    "周六有什么安排？",
    "上次青岛的落日你还记得吗？",
    "你觉得这个想法怎么样？",
    "明天怎么规划学习时间？",
]


def run(source):
    sys.path.insert(0, str(source))
    from app import app
    from database import db
    import assistant_service
    import memory

    memory.MODEL = ROOT / "private" / "bge"
    samples = []

    class Prepared(Exception):
        pass

    def capture(prompt, payload):
        samples.append((prompt, payload))
        raise Prepared

    def prepare(question):
        start = time.perf_counter()
        try:
            assistant_service.ask(question)
        except Prepared:
            return 1000 * (time.perf_counter() - start)
        raise AssertionError("missing chat request")

    with app.test_request_context("/internal/qq"), patch.object(assistant_service, "model", capture):
        c = db()
        with c:
            c.execute("INSERT INTO bonds(persona,kind,body,stamp) VALUES(1,'共同经历','青岛的落日','2026-11-01')")
            for i in range(500):
                kind, title = [
                    ("日程", "周六画室预约"), ("偏好", "喜欢喝红茶"),
                    ("笔记", "设计资料"), ("任务", "完成画稿"), ("目标", "学习插画"),
                ][i % 5]
                title += str(i)
                sid = c.execute(
                    "INSERT INTO sources(name,body,channel) VALUES('文字记录',?,'网页')",
                    (title,),
                ).lastrowid
                c.execute(
                    "INSERT INTO records(source,kind,title,state,day) VALUES(?,?,?,'已确认','')",
                    (sid, kind, title),
                )
            memory.index_records(c)
            memory.index(c, 3)
        for q in QUESTIONS:
            prepare(q)
        samples.clear()
        times = [
            prepare(q)
            for i in range(10)
            for q in (QUESTIONS if i % 2 == 0 else reversed(QUESTIONS))
        ]
        assert len(samples) == len(times)
        lengths = [len(p) + len(json.dumps(v, ensure_ascii=False)) for p, v in samples]
        print(json.dumps(dict(
            bge=memory.available(), count=len(times),
            mean_ms=round(statistics.mean(times), 2),
            median_ms=round(statistics.median(times), 2),
            p95_ms=round(sorted(times)[75], 2),
            mean_chars=round(statistics.mean(lengths)),
            praise_with_schedule=sum(
                v["question"] == QUESTIONS[0] and "画室" in str((p, v)) for p, v in samples
            ),
            schedule_hits=sum(
                v["question"] == QUESTIONS[4] and "画室" in str((p, v)) for p, v in samples
            ),
        )))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(MYAI_ENV="test", MYAI_DATA=tmp)
        run(args.source.resolve())
