"""Transaction-local SQLite audit triggers. Only business fields enter snapshots."""

import json
import diagnostics
import secrets
from contextlib import contextmanager
from contextvars import ContextVar

from flask import has_request_context, request

import memory as mem

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log(
 id INTEGER PRIMARY KEY AUTOINCREMENT, stamp TEXT NOT NULL,
 batch TEXT NOT NULL, request_key TEXT NOT NULL, actor TEXT NOT NULL,
 channel TEXT NOT NULL, reason TEXT NOT NULL, action TEXT NOT NULL,
 target INTEGER, source INTEGER, old_value TEXT, new_value TEXT,
 policy TEXT NOT NULL, erased INTEGER NOT NULL DEFAULT 0,
 turn INTEGER REFERENCES turns(id) ON DELETE SET NULL,
 undo_of INTEGER, undone_by INTEGER
);
CREATE INDEX IF NOT EXISTS audit_batch ON audit_log(batch,id);
CREATE INDEX IF NOT EXISTS audit_request ON audit_log(request_key);
CREATE INDEX IF NOT EXISTS audit_target ON audit_log(target,id);
CREATE INDEX IF NOT EXISTS audit_source ON audit_log(source);
CREATE INDEX IF NOT EXISTS audit_turn ON audit_log(turn);
CREATE INDEX IF NOT EXISTS audit_stamp ON audit_log(stamp);
"""
FIELDS = (
    "title",
    "kind",
    "day",
    "state",
    "topic",
    "tags",
    "since",
    "expires",
    "completed",
    "created",
    "updated",
    "version",
)
_scope = ContextVar("audit_scope", default=None)
_sensitive = ContextVar("audit_sensitive", default=False)


@contextmanager
def operation(actor, reason, policy="memory", undo_of=None):
    token = _scope.set((secrets.token_hex(16), actor, reason, policy, undo_of))
    try:
        yield
    finally:
        _scope.reset(token)


@contextmanager
def sensitive(flag):
    token = _sensitive.set(bool(flag))
    try:
        yield
    finally:
        _sensitive.reset(token)


def install(c):
    """Triggers share the transaction of the underlying write, including rollback."""
    from chat_memory import SECRET

    endpoint = request.endpoint if has_request_context() else None
    channel = "QQ" if endpoint == "qq" else "网页" if endpoint else "本地"
    trace = diagnostics.current()
    key = trace.key if trace else secrets.token_hex(16)
    defaults = {
        "edit": ("用户", "在记忆中心核对或编辑", "memory"),
        "forget": ("用户", "永久删除来源及关联记忆", "locked"),
        "add_memory": ("用户", "手动添加记忆", "memory"),
        "qq": ("用户", "QQ 指令或确认", "memory"),
        "cognition.priority": ("用户", "手动设置记忆重要性", "priority"),
        "cognition.decision": ("用户", "核对行为观察", "memory"),
        "planner.confirm": ("用户", "确认规划并写入日历", "locked"),
        "adjustments.apply": ("用户", "确认复盘调整", "locked"),
        "adjustments.undo": ("用户", "撤回复盘调整", "locked"),
        "settings": ("用户", "更改应用设置", "locked"),
        "persona_api.change": ("用户", "修改人格设置", "locked"),
        "personas.change": ("用户", "修改人格设置", "locked"),
    }
    default = (
        key,
        *defaults.get(endpoint, ("用户" if endpoint else "系统", "应用操作", "locked")),
        None,
    )
    blocked = c.execute("SELECT value FROM settings WHERE key='blocked'").fetchone()
    words = [
        w.strip().casefold()
        for w in (blocked[0] if blocked else "").splitlines()
        if w.strip()
    ]

    def pack(*args):
        raw = json.dumps(dict(zip(FIELDS, args)), ensure_ascii=False)
        if (
            _sensitive.get()
            or SECRET.search(raw)
            or any(w in raw.casefold() for w in words)
        ):
            return None
        return raw

    c.create_function("audit_meta", 1, lambda i: (_scope.get() or default)[i])
    c.create_function("audit_pack", len(FIELDS), pack)
    c.create_function("audit_now", 0, mem.now)
    c.create_function("audit_channel", 0, lambda: channel)
    c.create_function("audit_request_key", 0, lambda: key)
    c.create_function(
        "audit_rank",
        4,
        lambda k, t, d, h: mem.importance(
            dict(kind=k, topic=t, day=d, hits=h, priority=None)
        ),
    )

    def snapshot(prefix):
        return "audit_pack(" + ",".join(prefix + "." + f for f in FIELDS) + ")"

    old, new = snapshot("OLD"), snapshot("NEW")
    cols = "stamp,batch,request_key,actor,channel,reason,action,target,source,old_value,new_value,policy,undo_of"
    common = "audit_now(),audit_meta(0),audit_request_key(),audit_meta(1),audit_channel(),audit_meta(2)"
    insert = f"INSERT INTO audit_log({cols})"
    same = "batch=audit_meta(0) AND target=NEW.id AND source=NEW.source AND action IN ('新增','修改') AND erased=0"
    protected = """EXISTS(SELECT 1 FROM audit_log WHERE target=OLD.id AND source=OLD.source
                     AND action IN ('新增','修改') AND new_value IS NULL AND erased=0)"""
    c.executescript(f"""
    CREATE TEMP TRIGGER audit_add AFTER INSERT ON main.records BEGIN
        {insert} VALUES({common},'新增',NEW.id,NEW.source,NULL,{new},audit_meta(3),audit_meta(4));
    END;
    CREATE TEMP TRIGGER audit_edit AFTER UPDATE ON main.records BEGIN
        UPDATE audit_log SET new_value=CASE WHEN new_value IS NOT NULL THEN {new} END WHERE {same};
        {insert} SELECT {common},'修改',NEW.id,NEW.source,
            CASE WHEN NOT {protected} THEN {old} END,
            CASE WHEN NOT {protected} THEN {new} END,audit_meta(3),audit_meta(4)
            WHERE NOT EXISTS(SELECT 1 FROM audit_log WHERE {same});
    END;
    CREATE TEMP TRIGGER audit_remove AFTER DELETE ON main.records BEGIN
        {insert} SELECT {common},'删除',OLD.id,OLD.source,NULL,NULL,'locked',audit_meta(4)
            WHERE NOT EXISTS(SELECT 1 FROM audit_log WHERE batch=audit_meta(0) AND action='新增' AND target=OLD.id AND source=OLD.source);
        DELETE FROM audit_log WHERE batch=audit_meta(0) AND action='新增' AND target=OLD.id AND source=OLD.source AND erased=0;
        UPDATE audit_log SET old_value=NULL,new_value=NULL,turn=NULL,erased=1
            WHERE target=OLD.id AND source=OLD.source AND erased=0;
    END;
    CREATE TEMP TRIGGER audit_purge AFTER DELETE ON main.sources BEGIN
        UPDATE audit_log SET old_value=NULL,new_value=NULL,turn=NULL,erased=1 WHERE source=OLD.id AND erased=0;
    END;
    CREATE TEMP TRIGGER audit_link AFTER INSERT ON main.turns BEGIN
        UPDATE audit_log SET turn=NEW.id WHERE request_key=audit_request_key() AND erased=0 AND turn IS NULL
          AND policy NOT IN ('background','metadata');
    END;
    CREATE TEMP TRIGGER audit_hits AFTER UPDATE OF hits ON main.memory_activity
    WHEN NEW.hits IN (2,5) AND OLD.hits<NEW.hits BEGIN
        {insert} SELECT audit_now(),audit_meta(0),audit_request_key(),'系统',audit_channel(),
           '重复提及或引用累计达到 '||NEW.hits||' 次','自动调级',id,source,
           json_object('level',audit_rank(kind,topic,day,OLD.hits)),
           json_object('level',audit_rank(kind,topic,day,NEW.hits)),'rank',NULL
        FROM records WHERE id=NEW.record AND NOT EXISTS(SELECT 1 FROM memory_priority WHERE record=NEW.record)
        AND audit_rank(kind,topic,day,OLD.hits)<>audit_rank(kind,topic,day,NEW.hits);
    END;
    """)
    for op, ref, before, after in [
        ("INSERT", "NEW", "NULL", "NEW.level"),
        ("UPDATE", "NEW", "OLD.level", "NEW.level"),
        ("DELETE", "OLD", "OLD.level", "NULL"),
    ]:
        c.execute(f"""CREATE TEMP TRIGGER audit_level_{op} AFTER {op} ON main.memory_priority
            WHEN {before} IS NOT {after} BEGIN
            {insert} SELECT {common},'手动调级',id,source,json_object('level',{before},'version',version),
            json_object('level',{after},'version',version),audit_meta(3),audit_meta(4)
            FROM records WHERE id={ref}.record; END""")
    # No chat bodies, tokens, provider credentials, custom prompts or file bytes.
    for table, op, action, target in [
        ("bonds", "INSERT", "新增相处记录", "NEW.id"),
        ("bonds", "DELETE", "删除相处记录", "OLD.id"),
        ("persona_versions", "INSERT", "更新人格版本", "NEW.persona"),
        ("chat_plans", "INSERT", "创建排程草稿", "NEW.turn"),
        ("chat_plans", "UPDATE", "更新排程草稿", "NEW.turn"),
        ("chat_plans", "DELETE", "移除排程草稿", "OLD.turn"),
        ("sessions", "DELETE", "移除会话", "NULL"),
        ("sessions", "UPDATE", "修改会话名称", "NULL"),
        ("turns", "UPDATE", "重新生成回答", "NEW.id"),
    ]:
        c.execute(f"""CREATE TEMP TRIGGER audit_{table}_{op} AFTER {op} ON main.{table} BEGIN
            {insert} VALUES({common},'{action}',{target},NULL,NULL,NULL,'metadata',audit_meta(4)); END""")
    c.executescript(f"""
    CREATE TEMP TRIGGER audit_settings BEFORE INSERT ON main.settings
    WHEN NEW.key IN ('offline','auto','retention','schedule_mode','active_persona','owner','blocked')
        AND NEW.value IS NOT (SELECT value FROM settings WHERE key=NEW.key) BEGIN
        {insert} VALUES({common},'设置 · '|| CASE NEW.key
            WHEN 'offline' THEN '仅本地检索' WHEN 'auto' THEN '自动记忆'
            WHEN 'retention' THEN '历史保留天数' WHEN 'schedule_mode' THEN '排程模式'
            WHEN 'active_persona' THEN '启用人格' WHEN 'owner' THEN 'QQ 绑定' ELSE '禁记词' END,
            NULL,NULL,CASE WHEN NEW.key NOT IN ('owner','blocked') THEN (SELECT value FROM settings WHERE key=NEW.key) END,
            CASE WHEN NEW.key NOT IN ('owner','blocked') THEN NEW.value END,'metadata',NULL);
    END;
    """)
