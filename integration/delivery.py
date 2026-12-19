"""Durable delivery fence for the built-in, single-worker QQ gateway.

Only a scoped digest and counters survive a restart. The accepted prefix is
contiguous. Mark each request unknown *before* I/O: a crash is never a retry.
"""

from contextlib import closing

import httpx

import diagnostics
from database import connect, db


def claim(mid):
    trace = diagnostics.bridge.get()
    if not trace:
        return True
    with db() as c:
        inserted = c.execute(
            """INSERT OR IGNORE INTO qq_delivery(id,trace,updated)
               SELECT ?,?,CAST(strftime('%s','now') AS INTEGER) WHERE NOT EXISTS (SELECT 1 FROM events WHERE id=?)""",
            (mid, trace.key, mid),
        ).rowcount
        if inserted:
            return True
        row = c.execute(
            "SELECT state,accepted,total,seq FROM qq_delivery WHERE id=?", (mid,)
        ).fetchone()
        detail = "已处理"
        if row:
            label = {
                "processing": "处理未确认",
                "unknown": "结果未知",
                "failed": "全部失败",
                "partial": "部分接受",
                "accepted": "全部接受",
            }[row["state"]]
            detail = (
                f"{label} · 已接受 {row['accepted']}/{row['total']} · 序号 {row['seq']}"
            )
        trace.step("重复消息", detail=detail)
        return False


def progress(mid, trace, seq, total, accepted, state):
    # The caller holds no business transaction, including during paced waits.
    with closing(connect()) as c, c:
        updated = c.execute(
            """UPDATE qq_delivery SET seq=?,total=?,accepted=?,state=?,updated=CAST(strftime('%s','now') AS INTEGER)
               WHERE id=? AND trace=?""",
            (seq, total, accepted, state, mid, trace.key),
        )
        if updated.rowcount != 1:
            raise RuntimeError("Unclaimed QQ delivery")


def send_part(mid, trace, seq, total, send):
    progress(mid, trace, seq, total, seq - 1, "unknown")
    try:
        send()
    except Exception as exc:
        rejected = (
            isinstance(exc, httpx.HTTPStatusError)
            and 400 <= exc.response.status_code < 500
            and exc.response.status_code != 408
        )
        if rejected:
            progress(
                mid, trace, seq, total, seq - 1, "partial" if seq > 1 else "failed"
            )
        trace.status = (
            ("部分接受" if seq > 1 else "发送失败") if rejected else "发送结果未知"
        )
        label = "拒绝" if rejected else "结果未知"
        trace.step("QQ 分条", detail=f"第 {seq}/{total} 条{label}，已接受 {seq - 1} 条")
        raise
    state = "accepted" if seq == total else "partial"
    progress(mid, trace, seq, total, seq, state)
    trace.step("QQ 分条", detail=f"接口已接受 {seq}/{total}")
