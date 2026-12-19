"""Bounded operational metadata. Never store payloads, IDs from QQ, or exception messages."""

from contextlib import contextmanager, closing
from contextvars import ContextVar
from datetime import datetime, timedelta
from functools import wraps
import json
import logging
import re
import secrets
import sqlite3
import time

import httpx
from flask import g, has_request_context, request
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")

log = logging.getLogger("myai.diagnostics")
bridge = ContextVar("qq_delivery", default=None)
SCHEMA = """
CREATE TABLE IF NOT EXISTS diagnostics(
 id INTEGER PRIMARY KEY, trace TEXT UNIQUE NOT NULL, stamp TEXT NOT NULL,
 channel TEXT NOT NULL, status TEXT NOT NULL, elapsed INTEGER NOT NULL, stages TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS trace_audit_key ON audit_log(request_key);
CREATE INDEX IF NOT EXISTS diagnostics_stamp ON diagnostics(stamp);
"""


def current():
    return getattr(g, "trace", None) if has_request_context() else None


def failure(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return "HTTP " + str(exc.response.status_code)
    if isinstance(exc, httpx.TimeoutException):
        return "请求超时"
    if isinstance(exc, httpx.RequestError):
        return "网络异常"
    return type(exc).__name__


class Trace:
    def __init__(self, channel):
        self.key = secrets.token_hex(16)
        self.channel = channel
        self.stamp = datetime.now(TZ).isoformat(timespec="milliseconds")
        self.start = time.monotonic()
        self.steps = []
        self.status = "成功"
        self.sender = None
        self.attempted = False
        self.closed = False

    def step(self, name, start=None, detail=""):
        now = time.monotonic()
        if start is None:
            start = now
        if len(self.steps) < 100:
            self.steps.append(
                dict(
                    name=name,
                    at=round((start - self.start) * 1000),
                    ms=round((now - start) * 1000),
                    detail=detail,
                )
            )

    def send(self, answer):
        self.attempted = True
        start = time.monotonic()
        try:
            self.sender(answer)
        except Exception as exc:
            if self.status not in ("部分接受", "发送结果未知"):
                self.status = "发送失败"
            self.step("QQ 发送", start, failure(exc))
            raise
        self.step("QQ 发送", start, "接口已接受")

    def finish(self):
        if self.closed:
            return
        self.closed = True
        elapsed = round((time.monotonic() - self.start) * 1000)
        from database import connect

        try:
            with closing(connect()) as c, c:
                c.execute("PRAGMA busy_timeout=200")
                c.execute(
                    "INSERT INTO diagnostics(trace,stamp,channel,status,elapsed,stages) VALUES(?,?,?,?,?,?)",
                    (
                        self.key,
                        self.stamp,
                        self.channel,
                        self.status,
                        elapsed,
                        json.dumps(self.steps, ensure_ascii=False),
                    ),
                )
                c.execute(
                    "DELETE FROM diagnostics WHERE stamp<? OR id <= (SELECT id FROM diagnostics ORDER BY id DESC LIMIT 1 OFFSET 1000)",
                    (cutoff(),),
                )
        except sqlite3.Error as exc:
            log.warning(
                "trace_write_failed trace=%s type=%s", self.key, type(exc).__name__
            )


def cutoff():
    return (datetime.now(TZ) - timedelta(days=7)).isoformat(timespec="milliseconds")


def start_request():
    if request.path not in ("/internal/qq", "/api/chat", "/api/stream", "/api/upload"):
        return
    g.trace = bridge.get() or Trace("QQ" if request.path == "/internal/qq" else "网页")
    g.trace.step("接收请求")


def complete(response):
    t = current()
    if not t:
        return response
    response.headers["X-Trace-ID"] = t.key
    if response.status_code >= 400 and t.status == "成功":
        t.status = "请求失败"
    if not response.is_streamed:
        t.step("接口返回", detail=str(response.status_code))
        if t is not bridge.get():
            t.finish()
    return response


def mark(name, detail=""):
    t = current()
    if t:
        t.step(name, detail=detail)


@contextmanager
def stage(name):
    t = current()
    if not t:
        yield
        return
    start = time.monotonic()
    try:
        yield
    except Exception as exc:
        t.step(name, start, failure(exc))
        raise
    else:
        t.step(name, start)


def timed(name):
    def decorate(fn):
        @wraps(fn)
        def call(*args, **kwargs):
            with stage(name):
                return fn(*args, **kwargs)

        return call

    return decorate


def gateway(reason, detail="", duration=0):
    t = Trace("QQ 网关")
    t.status = reason
    t.step("连接", detail=detail + ("，中断 %d ms" % duration if duration else ""))
    t.finish()


def recent(limit=20, prefix=""):
    from database import db

    result = []
    for row in db().execute(
        "SELECT * FROM diagnostics WHERE stamp>=? AND trace LIKE ? ORDER BY id DESC LIMIT ?",
        (cutoff(), prefix + "%", limit),
    ):
        item = dict(row)
        item["stages"] = json.loads(item["stages"])
        item["audit"] = [
            r[0]
            for r in db().execute(
                "SELECT id FROM audit_log WHERE request_key=? ORDER BY id LIMIT 20",
                (row["trace"],),
            )
        ]
        result.append(item)
    return result


def summary(prefix=""):
    if prefix:
        if not re.fullmatch(r"[a-fA-F0-9]{10,32}", prefix):
            return "请用 /诊断 列出的追踪编号查询。"
        rows = recent(2, prefix)
        if len(rows) != 1:
            return "未找到唯一记录，请在设置中核对完整追踪编号。"
        row = rows[0]
        lines = [
            row["trace"],
            f"{row['channel']} {row['status']} · {row['elapsed']} ms",
        ]
        if row["audit"]:
            lines.append("相关审计 " + "、".join(map(str, row["audit"])))
        lines.extend(
            f"+{s['at']}ms {s['name']} {s['ms']}ms {s['detail']}".strip()
            for s in row["stages"]
        )
        return "\n".join(lines)[:1450]
    lines = []
    for item in recent(6):
        steps = "、".join(
            f"{s['name']} {s['ms']}ms {s['detail']}".strip()
            for s in item["stages"]
            if s["ms"] or s["detail"]
        )
        lines.append(
            f"{item['stamp'][5:19].replace('T', ' ')} {item['channel']} {item['status']} {item['elapsed']}ms · {item['trace'][:10]}\n{steps[:155]}"
        )
    return "\n".join(lines) or "暂无诊断记录。"
