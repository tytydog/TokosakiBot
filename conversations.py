import json
import diagnostics
import re
import secrets
import threading
from contextlib import closing

from flask import (
    Blueprint,
    Response,
    current_app,
    g,
    jsonify,
    request,
    stream_with_context,
)

import memory as mem
from dialogue import Turn
from reply_json import ReplyError, cited_records
from persona_replies import phrase, result as local_result, remember_voice
import slash_commands
from assistant_service import (
    capture,
    forbidden,
    private_turn,
    prune,
    candidates,
    finish_memory,
    tool_context,
)
from chat_memory import visible_answer, count_usage
from database import db, setting
from personality import (
    current as current_persona,
    recent_turns,
    save_turn,
    mark_revision,
    get_persona,
)
from provider import has_key, stream_text
from schedule_chat import handle

chat_api = Blueprint("conversations", __name__)
jobs = {}
guard = threading.Lock()


@chat_api.get("/api/sessions")
def sessions():
    prune()
    rows = db().execute(
        "SELECT s.id,s.title,max(t.stamp) stamp,count(t.id) turns FROM sessions s JOIN turns t ON t.session=s.id GROUP BY s.id ORDER BY max(t.id) DESC"
    )
    return jsonify(items=[dict(r) for r in rows])


@chat_api.get("/api/sessions/<sid>")
def history(sid):
    prune()
    return jsonify(
        items=[
            dict(r) | {"answer": visible_answer(r["answer"])}
            for r in db().execute(
                """SELECT t.*,l.action as schedule_action,p.status as plan_status,p.body IS NOT NULL AND json_array_length(p.body,'$.slots')>0 as has_slots
                 FROM turns t LEFT JOIN scheduling_log l ON l.turn=t.id LEFT JOIN chat_plans p ON p.turn=t.id WHERE t.session=? ORDER BY t.id""",
                (sid,),
            )
        ]
    )


@chat_api.post("/api/sessions/<sid>")
def manage(sid):
    obj = request.get_json()
    with db():
        if obj.get("delete") is True:
            db().execute("DELETE FROM turns WHERE session=?", (sid,))
            db().execute("DELETE FROM sessions WHERE id=?", (sid,))
        else:
            title = str(obj.get("title", "")).strip()
            if not title:
                raise ValueError("请输入会话名称")
            db().execute("UPDATE sessions SET title=? WHERE id=?", (title[:80], sid))
    return jsonify(ok=True)


@chat_api.post("/api/stop/<job>")
def stop(job):
    with guard:
        if job in jobs:
            jobs[job].set()
    return jsonify(ok=True)


def packet(**values):
    return json.dumps(values, ensure_ascii=False) + "\n"


def generate(obj, sid, cancel):
    g.receipt_session = sid
    question = str(obj.get("text", "")).strip()
    mode = obj.get("mode", "auto")
    retry = obj.get("retry")
    prune()
    last = (
        db()
        .execute("SELECT * FROM turns WHERE session=? ORDER BY id DESC LIMIT 1", (sid,))
        .fetchone()
    )
    if retry:
        if not last or last["id"] != retry:
            raise ValueError("只能重新生成最后一条回答")
        if (
            db()
            .execute("SELECT 1 FROM scheduling_log WHERE turn=?", (retry,))
            .fetchone()
        ):
            raise ValueError("排程操作不能重新生成，请直接说明要修改的安排。")
        if last["persona"] != current_persona()["persona"]:
            raise ValueError("请切回原人格后重新生成。")
        question = last["question"]
        mode = "ask"
    if not 0 < len(question) <= 12000:
        raise ValueError("请输入 1 至 12000 字")
    yield packet(session=sid)
    if cancel.is_set():
        return
    if not retry:
        command = slash_commands.dispatch(
            question, temporary=mode == "temporary", saving=mode == "save"
        )
        if isinstance(command, str):
            yield packet(delta=command)
            yield packet(done=True, persist=False, saved=False, command=True)
            return
        if command:
            question, mode = command.text, "save"
    private = private_turn(question, mode) or setting("retention") == "0"
    g.temporary = private
    pid = current_persona()["persona"]
    if not private and not retry and mode == "auto":
        receipt = handle(question, sid, "网页", cancel, obj.get("seen"))
        if receipt:
            yield packet(delta=receipt)
            yield packet(done=True, persist=True, saved=True)
            return
    saved = capture(question, mode, "网页", cancel, sid)
    private = private or g.temporary
    if cancel.is_set():
        return
    if saved:
        yield packet(delta=saved)
        answer = saved
    else:
        turn = Turn(question)
        matches = turn.records()
        recent = [] if private else recent_turns(sid, 6, retry or -1)
        earlier = (
            []
            if private
            else mem.earlier(db(), sid, pid, question, retry or -1, 6, forbidden)
        )
        recent, earlier = turn.history(recent, earlier)
        answer = ""
        if has_key():
            extra = tool_context(question, private or bool(retry))
            if cancel.is_set():
                return
            with closing(
                stream_text(
                    {
                        **extra,
                        "question": question,
                        "recent": recent,
                        "records": matches,
                        "earlier": earlier,
                    }
                )
            ) as chunks:
                for delta in chunks:
                    if cancel.is_set():
                        return
                    answer += delta
                    yield packet(delta=delta)
        else:
            answer = (
                "\n".join(
                    f"{r['title']} {r['day']}".strip()
                    for r in matches
                    if r["state"] != "待确认"
                )
                or mem.recall_excerpt(earlier)
                or phrase(
                    "本地检索没有找到相关记忆。",
                    "本地未找到相关记忆。",
                    "本地没找到相关记忆，能再给点线索吗？",
                    "本地没找到呢，换个关键词试试？",
                )
            )
            if any(r["state"] != "待确认" for r in matches):
                answer = local_result("list", answer)
            yield packet(delta=answer)
    if cancel.is_set():
        return
    if not answer.strip():
        raise ValueError("模型没有返回内容")
    items = candidates(question) if getattr(g, "merge_memory", False) else []
    private = private or g.temporary
    follow = ""
    persist = (
        not private and not forbidden(question + answer) and setting("retention") != "0"
    )
    if persist:
        with db():
            db().execute("BEGIN IMMEDIATE")
            current = (
                db()
                .execute(
                    "SELECT id,answer FROM turns WHERE session=? ORDER BY id DESC LIMIT 1",
                    (sid,),
                )
                .fetchone()
            )
            if (tuple(current) if current else None) != (
                (last["id"], last["answer"]) if last else None
            ):
                raise ValueError("会话已更新，请重新打开")
            if items or retry:
                active = get_persona()
                if (
                    active["persona"] != pid
                    or active["revision"] != current_persona()["revision"]
                ):
                    raise ValueError("人格已更新，请重新发送")
            if items:
                follow = finish_memory(question, sid, "网页", items, nested=True)
                if follow:
                    answer += "\n\n" + follow
            if not retry and not saved:
                if "reply_sources" in g:
                    used = cited_records(matches, g.reply_sources, question, answer)
                else:
                    # Plain text streams and offline replies have no sources field.
                    used = (
                        r for r in matches[:3]
                        if r["title"] in answer or r["title"] in question
                    )
                count_usage(r["id"] for r in used)
            if retry:
                db().execute(
                    "UPDATE turns SET answer=?,stamp=? WHERE id=? AND persona=?",
                    (answer, mem.now(), retry, pid),
                )
                mark_revision(retry)
            else:
                db().execute(
                    "INSERT OR IGNORE INTO sessions VALUES(?,?,?)",
                    (sid, question[:32], mem.now()),
                )
                save_turn(mem.now(), "网页", question, answer, sid)
            remember_voice(g.pop("reply_voice", None))
            if cancel.is_set():
                db().rollback()
                diagnostics.mark("已取消写入")
                return
        diagnostics.mark("对话入库")
    elif items and setting("retention") == "0" and not forbidden(question + answer):
        follow = finish_memory(question, sid, "网页", items)
    if follow:
        yield packet(delta="\n\n" + follow)
    yield packet(
        done=True, persist=persist, saved=getattr(g, "memory_saved", bool(saved))
    )


@chat_api.post("/api/stream")
def stream():
    obj = request.get_json()
    job = obj.get("job", "")
    sid = obj.get("session") or secrets.token_hex(16)
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", sid) or not re.fullmatch(
        r"[a-zA-Z0-9_-]{8,80}", job
    ):
        raise ValueError("会话编号无效")
    if sid == "qq":
        raise ValueError("QQ 对话仅可查看")
    cancel = threading.Event()
    with guard:
        if job in jobs:
            return jsonify(error="该请求正在生成"), 409
        jobs[job] = cancel

    @stream_with_context
    def respond():
        try:
            trace = diagnostics.current()
            first = True
            for chunk in generate(obj, sid, cancel):
                if first and '"delta"' in chunk:
                    first = False
                    diagnostics.mark("首段回复")
                yield chunk
            if cancel.is_set():
                trace.status = "中止"
        except GeneratorExit:
            trace.status = "中止"
            raise
        except Exception as err:
            trace.status = "生成失败"
            diagnostics.mark("流式中断", diagnostics.failure(err))
            g.pop("maintenance_persona", None)
            current_app.logger.warning("stream_failed type=%s", type(err).__name__)
            message = (
                str(err)
                if type(err) in (ValueError, ReplyError)
                else "生成失败，请检查模型连接后重试"
            )
            yield packet(error=local_result("notice", message))
        finally:
            if cancel.is_set() or trace.status == "中止":
                g.pop("maintenance_persona", None)
            trace.step("流式结束")
            trace.finish()
            with guard:
                jobs.pop(job, None)

    return Response(
        respond(), mimetype="application/x-ndjson", headers={"X-Accel-Buffering": "no"}
    )
