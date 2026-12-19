import hmac, hashlib, json, re, secrets, threading, time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
import httpx
import diagnostics
from integration.delivery import claim
import qq_actions
from maintenance import after_chat
import slash_commands
import audit
from flask import Flask, g, abort, jsonify, render_template, request, Response
from werkzeug.exceptions import HTTPException
from config import ROOT, TZ, ENV, VERSION, secret
from database import db, connect as connect, initialize, close, setting, set_value
from provider import model, has_key, usage_summary, balance_text
from assistant_service import (
    fields,
    metadata,
    store_items,
    ingest,
    converse,
    forbidden,
    prune,
    clear_context,
    clean_qq_reply,
    deliver_chat,
    ask,
    private_turn,
    SOURCE_QUERY,
    qq_sources,
    STATES,
)
import memory as mem
from documents import MAX_BYTES
from conversations import chat_api
from persona_api import persona_api
from planner import planner_api
from cognition import cognition_api
from adjustments import adjustments_api, retrospective
from organizer import comparisons, review_source
from personality import legacy_update, current, task_prompt
from persona_replies import result as express

initialize()
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_BYTES + 65536
app.teardown_appcontext(close)
app.teardown_request(after_chat)
app.register_blueprint(chat_api)
app.register_blueprint(audit.audit_api)
app.register_blueprint(persona_api)
app.register_blueprint(planner_api)
app.register_blueprint(cognition_api)
app.register_blueprint(adjustments_api)
serial = threading.Lock()
uploads = threading.Lock()


@app.errorhandler(Exception)
def handle_error(exc):
    if isinstance(exc, HTTPException):
        return jsonify(
            error="文件过大" if exc.code == 413 else "请求无效或访问受限"
        ), exc.code
    app.logger.error(
        "request_failed endpoint=%s type=%s", request.endpoint, type(exc).__name__
    )
    return jsonify(error="操作失败，请重试"), 500


@app.get("/local/identity")
def local_identity():
    if ENV != "local":
        abort(404)
    nonce = request.args.get("nonce", "")
    if not re.fullmatch("[0-9a-f]{32}", nonce):
        abort(400)
    return hmac.digest(secret("web.key").encode(), nonce.encode(), "sha256").hex()


@app.before_request
def authorize():
    if app.config.get("QQ_DISABLED") and (
        request.path == "/internal/qq"
        or (request.path == "/api/pair" and request.method == "POST")
    ):
        abort(403)
    if request.path in ("/", "/local/identity") or request.path.startswith("/static/"):
        return
    key = "bridge.key" if request.path == "/internal/qq" else "web.key"
    expected = secret(key)
    if not expected or not secrets.compare_digest(
        request.headers.get("Authorization", "").encode(),
        ("Bearer " + expected).encode(),
    ):
        abort(403)
    diagnostics.start_request()


@app.get("/api/diagnostics")
def diagnostic_log():
    return jsonify(items=diagnostics.recent(50))


@app.after_request
def headers(resp):
    resp.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'",
        }
    )
    # A rejected QQ edit may still hold BEGIN IMMEDIATE. Teardown would
    # roll it back too late for the trace writer on its separate connection.
    if resp.status_code >= 400 and "db" in g and g.db.in_transaction:
        g.db.rollback()
    return diagnostics.complete(resp)


@app.errorhandler(ValueError)
def invalid(err):
    message = str(err)
    if request.path in ("/api/chat", "/internal/qq", "/api/upload"):
        message = express("notice", message)
    return jsonify(error=message), 400


@app.errorhandler(httpx.HTTPError)
def upstream(err):
    message = "上游服务暂时不可用，请重试。"
    if request.path in ("/api/chat", "/internal/qq", "/api/upload"):
        message = express("notice", message)
    return jsonify(error=message), 502


@app.post("/api/review")
def review():
    period = request.get_json().get("period", "周")
    if period not in ("日", "周", "月"):
        raise ValueError("请选择复盘周期")
    body = mem.report(db(), date.fromisoformat(mem.today()), period)
    if not has_key():
        return jsonify(reply=express("list", body))
    facts = [
        r
        for r in mem.search(db(), "目标 偏好 工作计划")
        if r["state"] == "已确认" and not forbidden(r["title"] + r["excerpt"])
    ]
    if forbidden(body):
        raise ValueError("报告含禁记词，请先核对")
    result = model(
        task_prompt()
        + "\n请根据报告和已确认的偏好及目标总结规律，给出下一周期可执行的个性化建议。引用依据和样本量，样本不足时说明，不将推测当事实。返回 {answer:文本}",
        {"report": body, "facts": facts},
    )
    return jsonify(reply=body + "\n\n" + str(result.get("answer", "")))


@app.post("/api/memory")
def add_memory():
    item = request.get_json()
    kind, title, day = fields(item)
    return jsonify(
        reply=store_items(
            "文字记录",
            None,
            title,
            "网页",
            [item],
            hashlib.sha256(
                json.dumps(
                    [kind, title, day, metadata(item)], ensure_ascii=False
                ).encode()
            ).hexdigest(),
            not item.get("review"),
        )
    )


@app.post("/api/search")
def find():
    obj = request.get_json()
    q = str(obj.get("query", "")).strip()[:200]
    return jsonify(
        items=mem.search(db(), q, bool(obj.get("history")), 80, True) if q else []
    )


@app.post("/api/persona")
def persona():
    with db():
        legacy_update(str(request.get_json()["persona"])[:4000])
    return jsonify(ok=True)


@app.get("/api/balance")
def balance():
    return jsonify(reply=balance_text())


@app.post("/api/settings")
def settings():
    obj = request.get_json()
    key = str(obj.get("key", "")).strip()
    if key:
        if not key.isascii() or len(key) < 15 or " " in key:
            raise ValueError("请检查密钥")
        (ROOT / "model.key").write_text(key)
    with db():
        if "persona" in obj:
            legacy_update(str(obj["persona"])[:4000])
        if "schedule_mode" in obj:
            if obj["schedule_mode"] not in ("manual", "semi", "auto"):
                raise ValueError("排程模式无效")
            set_value("schedule_mode", obj["schedule_mode"])
        set_value("blocked", str(obj.get("blocked", ""))[:2000])
        set_value("offline", "yes" if obj.get("offline") else "no")
        if "auto" in obj:
            set_value("auto", "yes" if obj["auto"] else "no")
        set_value("retention", str(max(0, min(3650, int(obj.get("retention", 30))))))
    prune()
    return jsonify(reply="已保存")


@app.post("/api/forget/<int:sid>")
def forget(sid):
    with db():
        db().execute("DELETE FROM records WHERE source=?", (sid,))
        db().execute("DELETE FROM sources WHERE id=?", (sid,))
        clear_context()
    return jsonify(reply="已删除来源及关联记忆，已清空对话上下文")


@app.post("/api/clear")
def clear():
    with db():
        clear_context()
    return jsonify(reply="已清空对话")


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/self-knowledge")
def knowledge():
    from self_knowledge import sections

    return jsonify(sections=list(sections().items()), version=VERSION)


@app.get("/api/data")
def listing():
    prune()
    view = request.args.get("view")
    compact = view == "compact"
    record_sql = "SELECT * FROM records"
    if compact:
        record_sql += " WHERE kind IN ('任务','日程','目标')"
    today = mem.today()
    counts = (
        db()
        .execute(
            """
        SELECT count(*) FILTER (WHERE state='待确认') pending,
               count(*) FILTER (WHERE state='已确认' AND (expires='' OR expires>=?) AND since<=?) confirmed,
               count(*) FILTER (WHERE state='待确认' AND (expires='' OR expires>=?) AND since<=?) active_pending
          FROM records""",
            (today,) * 4,
        )
        .fetchone()
        if compact
        else None
    )
    return jsonify(
        commands=slash_commands.catalog(),
        offline=setting("offline") == "yes",
        local=ENV != "production",
        windows_startup=app.config.get("WINDOWS_STARTUP", False),
        environment=ENV,
        version=VERSION,
        usage=usage_summary(),
        persona=current()["config"]["custom"],
        persona_name=current()["config"]["name"],
        persona_id=current()["persona"],
        kinds=mem.KINDS,
        semantic=mem.available(),
        connected=has_key(),
        blocked=setting("blocked"),
        schedule_mode=setting("schedule_mode") or "semi",
        auto=setting("auto") != "no",
        retention=int(setting("retention") or 30),
        reports=None if view in ("compact", "library") else mem.summaries(db()),
        counts=dict(counts) if counts else None,
        retrospective=retrospective(),
        turns=[
            dict(r)
            for r in db().execute("SELECT * FROM turns ORDER BY id DESC LIMIT 20")
        ],
        records=[dict(r) for r in db().execute(record_sql + " ORDER BY id DESC")],
        sources=[
            dict(r)
            for r in db().execute(
                "SELECT id FROM sources"
                if compact
                else "SELECT id,name,channel,original IS NOT NULL AS file FROM sources ORDER BY id DESC"
            )
        ],
        **qq_status(),
        today=datetime.now(TZ).date().isoformat(),
    )


@app.get("/api/reports")
def reports():
    return jsonify(reports=mem.summaries(db()))


@app.get("/api/records")
def record_page():
    view = request.args.get("view", "全部记忆")
    offset = request.args.get("offset", "0")
    if not re.fullmatch("[0-9]{1,9}", offset):
        abort(400)
    day = mem.today()
    filters = {
        "全部记忆": ("1", ()),
        "时间线": ("1", ()),
        "待确认": ("state='待确认'", ()),
        "已失效": ("state='已失效' OR (expires!='' AND expires<?)", (day,)),
        "我的画像": (
            "kind IN ('个人信息','偏好','目标','反思') AND state='已确认' AND (expires='' OR expires>=?) AND since<=?",
            (day, day),
        ),
    }
    # A single tag may span pages, so fetch the complete groupable subset.
    if view == "人物与项目":
        rows = db().execute(
            """SELECT * FROM records WHERE state='已确认'
            AND (tags!='' OR kind IN ('人物','项目','目标'))
            AND (expires='' OR expires>=?) AND since<=? ORDER BY id DESC""",
            (day, day),
        )
        return jsonify(items=[dict(r) for r in rows], more=False)
    if view not in filters:
        abort(400)
    where, args = filters[view]
    order = (
        "coalesce(nullif(day,''),created) DESC,id DESC"
        if view == "时间线"
        else "id DESC"
    )
    rows = (
        db()
        .execute(
            f"SELECT * FROM records WHERE {where} ORDER BY {order} LIMIT 81 OFFSET ?",
            (*args, int(offset)),
        )
        .fetchall()
    )
    return jsonify(items=[dict(r) for r in rows[:80]], more=len(rows) > 80)


@app.get("/api/source/<int:sid>")
def source(sid):
    row = (
        db()
        .execute("SELECT name,body,original FROM sources WHERE id=?", (sid,))
        .fetchone()
    )
    if not row:
        abort(404)
    if request.args.get("file") and row["original"] is not None:
        return Response(row["original"], mimetype="application/octet-stream")
    return jsonify(
        name=row["name"],
        body=row["body"],
        has_file=row["original"] is not None,
        review=review_source(sid, row["body"], row["name"]),
        records=[
            dict(r)
            for r in db().execute(
                "SELECT * FROM records WHERE source=? ORDER BY id DESC", (sid,)
            )
        ],
    )


@app.post("/api/record/<int:rid>")
def edit(rid):
    obj = request.get_json()
    kind, title, day = fields(obj)
    if obj.get("state") not in STATES:
        raise ValueError("记录状态无效")
    if forbidden(title):
        raise ValueError("内容匹配禁记词")
    with db():
        db().execute("BEGIN IMMEDIATE")
        old = (
            db()
            .execute(
                "SELECT * FROM records WHERE id=? AND version=?",
                (rid, obj.get("version")),
            )
            .fetchone()
        )
        if not old:
            return jsonify(error="记录已更新，请刷新后重试"), 409
        topic, tags, since, expires = metadata({**dict(old), **obj})
        if forbidden(topic + " " + tags):
            raise ValueError("内容匹配禁记词")
        if obj["state"] == "已确认":
            candidate = dict(old) | dict(
                topic=topic,
                kind=kind,
                title=title,
                day=day,
                since=since,
                expires=expires,
            )
            conflicts = comparisons(candidate)
            reviewed = obj.get("reviewed")
            current = [[m["id"], m["version"]] for m in conflicts]
            # Preserve the legacy unique-property API for explicitly recorded facts.
            legacy = (
                obj.get("replace") is True
                and reviewed is None
                and all(
                    m["reason"] == "属性冲突" and m["state"] == "已确认"
                    for m in conflicts
                )
            )
            if not legacy and (conflicts or reviewed) and reviewed != current:
                return jsonify(
                    error="发现重复或矛盾，请核对下方原文后再保存", matches=conflicts
                ), 409
            replace = (
                [m["id"] for m in conflicts] if legacy else obj.get("supersede", [])
            )
            if not isinstance(replace, list) or any(
                type(i) != int or i not in [m["id"] for m in conflicts] for i in replace
            ):
                raise ValueError("请重新核对要替换的记录")
            for m in conflicts:
                if m["id"] not in replace:
                    if m["reason"] in ("重复", "属性冲突", "日期冲突"):
                        raise ValueError(
                            "请替换冲突项，或先修改内容和唯一属性以区分不同事项"
                        )
                    continue
                cutoff = max(since, mem.today())
                until = (date.fromisoformat(cutoff) - timedelta(days=1)).isoformat()
                if m["state"] == "待确认":
                    db().execute(
                        "UPDATE records SET state='已失效',updated=?,version=version+1 WHERE id=?",
                        (mem.now(), m["id"]),
                    )
                else:
                    db().execute(
                        "UPDATE records SET expires=?,updated=?,version=version+1 WHERE id=?",
                        (until, mem.now(), m["id"]),
                    )
        completed = (old["completed"] or mem.now()) if obj["state"] == "已完成" else ""
        db().execute(
            "UPDATE records SET kind=?,title=?,day=?,state=?,topic=?,tags=?,since=?,expires=?,updated=?,completed=?,version=version+1 WHERE id=?",
            (
                kind,
                title,
                day,
                obj["state"],
                topic,
                tags,
                since,
                expires,
                mem.now(),
                completed,
                rid,
            ),
        )
        mem.index_records(db())
    return jsonify(reply="已保存")


@app.post("/api/chat")
def chat():
    obj = request.get_json()
    note = str(obj.get("text", "")).strip()
    if not 0 < len(note) <= 12000:
        raise ValueError("请输入 1 至 12000 字")
    mode = obj.get("mode", "auto")
    command = slash_commands.dispatch(
        note, temporary=mode == "temporary", saving=mode == "save"
    )
    if isinstance(command, str):
        return jsonify(reply=command)
    if command:
        note, mode = command.text, "save"
    return jsonify(reply=converse(note, mode, "网页"))


@app.post("/api/upload")
def upload():
    with uploads:
        f = request.files["file"]
        receipt = ingest(
            Path(f.filename or "文件").name[:200], f.read(MAX_BYTES + 1), "", "网页"
        )
        summary = (
            "这份资料之前已保存。"
            if receipt.startswith(("之前已保存", "该资料已保存", "已有相同记录"))
            else "这份资料已整理。"
        )
        return jsonify(reply=receipt, message=express("done", summary))


def qq_status():
    owner = setting("owner") or ""
    app_id = app.config.get("QQ_APP_ID")
    return dict(
        paired=owner.startswith(app_id + "_") if app_id else bool(owner),
        qq_status=app.config.get("QQ_STATUS", ""),
        qq_disabled=app.config.get("QQ_DISABLED", False),
    )


@app.get("/api/pair")
def pair_status():
    return jsonify(**qq_status())


@app.post("/api/pair")
def pair():
    code = secrets.token_urlsafe(18)
    with db():
        set_value("pair", code)
        set_value("expires", str(time.time() + 300))
    return jsonify(reply="绑定 " + code)


def qq_file(a):
    url = str(a.get("url", ""))
    if url.startswith("//"):
        url = "https:" + url
    elif "://" not in url:
        url = "https://" + url
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or u.username
        or u.password
        or u.port not in (None, 443)
        or not any(
            (u.hostname or "").endswith("." + suffix)
            for suffix in ("qq.com", "qpic.cn", "qq.com.cn", "qlogo.cn")
        )
    ):
        raise ValueError("附件地址未获支持，请从网页上传")
    name = Path(str(a.get("filename") or "图片")).name[:200]
    if not Path(name).suffix:
        name += {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif"}.get(
            a.get("content_type"), ""
        )
    buf = bytearray()
    with httpx.stream("GET", url, timeout=20, follow_redirects=False) as res:
        res.raise_for_status()
        for chunk in res.iter_bytes(65536):
            buf.extend(chunk)
            if len(buf) > MAX_BYTES:
                raise ValueError("文件超过 12 MiB")
    return ingest(name, bytes(buf), "", "QQ")


def asks_balance(note):
    text = re.sub(r"[\s，。！？,.!?：:]", "", note.lower())
    if len(text) > 48 or not re.search("余额|api|deepseek|多少钱|多少元", text):
        return False
    prefix = (
        r"(?:请问|请|麻烦|帮我|给我|帮忙|查一下|查询|查查|看看|看一下|查|告诉我|我想知道|"
        r"现在|目前|当前|你|我|咱们|的|api|deepseek|账户|账号|接口|可用|剩余)*"
    )
    question = (
        r"(?:余额(?:还剩|还有|剩下|有|是|为)?(?:多少[钱元]?|几元)?|"
        r"(?:还剩|剩下|还有|剩|有)多少[钱元]?(?:余额)?)(?:了|呢|吗|吧)*"
    )
    return bool(re.fullmatch(prefix + question, text))


@app.post("/internal/qq")
def qq():
    g.receipt_session = "qq"
    obj = request.get_json()
    uid, mid, note = (
        obj.get("uid", ""),
        obj.get("id", ""),
        str(obj.get("text", "")).strip(),
    )
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", uid) or not mid or len(mid) > 2048:
        abort(400)
    with serial:
        diagnostics.mark("QQ 路由")
        if note.startswith("绑定 "):
            code = setting("pair")
            if (
                code
                and time.time() < float(setting("expires"))
                and secrets.compare_digest(note[3:].strip().encode(), code.encode())
            ):
                if not claim(mid):
                    return jsonify(reply="")
                with db():
                    set_value("owner", uid)
                    db().execute(
                        "DELETE FROM settings WHERE key LIKE 'audit_confirm:qq:%'"
                    )
                    set_value("qq_action", "")
                    set_value("qq_adjustment", "")
                    set_value("pair", "")
                    set_value("last_qq_turn", "[]")
                return jsonify(
                    reply=express("done", "已绑定。发“记住 …”保存，或直接提问。")
                )
        if uid != setting("owner"):
            diagnostics.mark("未绑定账号")
            return jsonify(reply="")
        if not claim(mid):
            return jsonify(reply="")
        old = db().execute("SELECT reply FROM events WHERE id=?", (mid,)).fetchone()
        if old:
            diagnostics.mark("重复消息")
            return jsonify(reply=old[0])
        attachments = obj.get("attachments") or []
        if not attachments:
            note = slash_commands.natural(note)
        if note.startswith(("/", "／")):
            if attachments:
                return jsonify(
                    reply=express(
                        "notice", "请把指令和附件分开发送，本次没有保存附件。"
                    )
                )
            if len(note) > 12000:
                return jsonify(reply=express("notice", "指令请控制在 12000 字以内。"))
            g.previous_qq_turn = json.loads(setting("last_qq_turn") or "[]")
            command = slash_commands.dispatch(note, qq=True)
            if isinstance(command, slash_commands.Remember):
                with db():
                    set_value("qq_action", "")
                    set_value("last_qq_turn", "[]")
                reply = converse(command.text, "save", "QQ")
            else:
                reply = command
            with db():
                db().execute("INSERT INTO events VALUES(?,?)", (mid, "该指令已处理。"))
            return jsonify(reply=reply)
        query = SOURCE_QUERY.fullmatch(re.sub(r"[\s，。！？,.!?：:]", "", note))
        if query or attachments or private_turn(note, "auto") or asks_balance(note):
            with db():
                set_value("qq_action", "")
                db().execute(
                    "DELETE FROM settings WHERE key LIKE 'memory_question:%:qq'"
                )
        if query and not attachments and not forbidden(note):
            return jsonify(reply=express("details", qq_sources(query[1])))
        g.previous_qq_turn = json.loads(setting("last_qq_turn") or "[]")
        with db():
            set_value("last_qq_turn", "[]")
        if not attachments and asks_balance(note):
            return jsonify(reply=express("list", "DeepSeek API\n" + balance_text()))
        change = re.fullmatch(
            r"(完成|确认|改期)\s*#?(\d+)(?:\s+(\d{4}-\d{2}-\d{2}))?", note
        )
        if note.startswith(("不记忆", "不要保存", "这次不要记录")) or forbidden(note):
            return jsonify(reply=ask(note, temporary=True))
        action = None
        if not attachments and not private_turn(note, "auto"):
            action = qq_actions.dispatch(note)
        if action is not None:
            reply = express("check" if "回复「" in action else "list", action)
        elif change:
            op, rid, day = change.groups()
            db().execute("BEGIN IMMEDIATE")
            row = db().execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
            if not row:
                raise ValueError("找不到这个记录号，请在计划或资料库中核对")
            if op in ("确认", "改期") and comparisons(
                dict(row) | {"day": day if op == "改期" else row["day"]}
            ):
                if (
                    op == "确认"
                    and row["state"] == "待确认"
                    and qq_actions.visible(row)
                ):
                    with db():
                        reply = express("check", qq_actions.detail(row, "review"))
                        db().execute(
                            "INSERT INTO events VALUES(?,?)",
                            (
                                mid,
                                reply
                                if setting("retention") != "0"
                                else "该消息已处理",
                            ),
                        )
                    return jsonify(reply=reply)
                raise ValueError("存在重复或冲突，请发「查看冲突」核对。")
            if op == "改期":
                if not day:
                    raise ValueError("请输入：改期 记录号 YYYY-MM-DD")
                date.fromisoformat(day)
                db().execute(
                    "UPDATE records SET day=?,state='已确认',version=version+1 WHERE id=?",
                    (day, rid),
                )
            else:
                db().execute(
                    "UPDATE records SET state=?,version=version+1 WHERE id=?",
                    ("已完成" if op == "完成" else "已确认", rid),
                )
            db().execute(
                "UPDATE records SET updated=?,completed=? WHERE id=?",
                (mem.now(), mem.now() if op == "完成" else "", rid),
            )
            reply = f"「{row['title']}」已{op}" + (f"到 {day}" if day else "") + "。"
            reply = express("done", reply)
        elif attachments:
            diagnostics.mark("附件处理")
            for attachment in attachments[:3]:
                qq_file(attachment)
            reply = "附件已整理。"
            if len(attachments) > 3:
                reply += "\n本次只处理前三个附件。"
            if note:
                ingest("附件附言", None, note, "QQ")
            if getattr(g, "qq_pending", None):
                with db():
                    reply += "\n" + qq_actions.choose(
                        qq_actions.pending(g.qq_pending), "review"
                    )
            reply = express("done", reply)
        elif note:
            reply = converse(note[:12000], "auto", "QQ")
            if (
                getattr(g, "qq_conversation", False)
                and not getattr(g, "temporary", False)
                and len(reply) < 1100
                and not getattr(g, "memory_saved", False)
                and not forbidden(reply)
                and not private_turn(note, "auto")
            ):
                offer = qq_actions.daily_offer()
                if offer:
                    reply += "\n\n" + express("check", offer.strip())
        else:
            reply = express("notice", "请发送文字或支持的文件。")
        reply = clean_qq_reply(reply)
        if deliver_chat(reply):
            return jsonify(reply=reply)
        with db():
            if forbidden(note + reply) or note.startswith(
                ("不记忆", "不要保存", "这次不要记录")
            ):
                return jsonify(reply=reply)
            db().execute(
                "INSERT INTO events VALUES(?,?)",
                (
                    mid,
                    reply
                    if setting("retention") != "0"
                    and not getattr(g, "temporary", False)
                    else "该消息已处理",
                ),
            )
        return jsonify(reply=reply)
