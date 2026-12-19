import os
import sqlite3
from datetime import datetime
from pathlib import Path

from flask import g

import audit_store
import diagnostics
import memory as mem
from config import MOCK, ROOT
from deploy.backup import verified_snapshot

SCHEMA_VERSION = 10
SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY,name TEXT,body TEXT,original BLOB,digest TEXT UNIQUE,channel TEXT);
CREATE TABLE IF NOT EXISTS records(id INTEGER PRIMARY KEY,source INTEGER REFERENCES sources(id),kind TEXT,title TEXT,day TEXT,state TEXT,version INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,reply TEXT);
"""


def require_test_store(directory):
    if not MOCK or ROOT != Path(directory).resolve():
        raise RuntimeError("Refusing to use a non-isolated database for a test")


def connect():
    if os.environ.get("MYAI_ENV") == "test":
        require_test_store(os.environ["MYAI_DATA"])
    conn = sqlite3.connect(ROOT / "personal.sqlite3", timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA secure_delete=ON")
    return conn


def initialize():
    init = connect()
    try:
        version = init.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError("Database requires newer Tokosaki")
        if version < SCHEMA_VERSION and (
            version
            or init.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1"
            ).fetchone()
        ):
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            verified_snapshot(
                init,
                ROOT
                / "backups"
                / f"before-v{version}-to-v{SCHEMA_VERSION}-{stamp}.sqlite3",
            )
        init.execute("PRAGMA journal_mode=WAL")
        if version < 2:
            init.executescript(SCHEMA)
            mem.migrate(init)
            init.execute("PRAGMA user_version=2")
        if version < 3:
            init.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE sessions(id TEXT PRIMARY KEY,title TEXT NOT NULL,created TEXT NOT NULL);
            ALTER TABLE turns ADD COLUMN session TEXT NOT NULL DEFAULT 'legacy';
            UPDATE turns SET session='qq' WHERE channel='QQ';
            INSERT INTO sessions SELECT session,CASE WHEN session='qq' THEN 'QQ 私聊' ELSE '早期对话' END,min(stamp) FROM turns GROUP BY session;
            CREATE INDEX by_session ON turns(session,id);
            CREATE TABLE usage(id INTEGER PRIMARY KEY,stamp TEXT,feature TEXT,input INTEGER,output INTEGER,hits INTEGER,cost REAL,status TEXT,elapsed INTEGER);
            PRAGMA user_version=3;
            COMMIT;
            """)
        if version < 4:
            init.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE personas(id INTEGER PRIMARY KEY, revision INTEGER NOT NULL);
            CREATE TABLE persona_versions(
                persona INTEGER REFERENCES personas(id), revision INTEGER,
                config TEXT NOT NULL, stamp TEXT NOT NULL, note TEXT NOT NULL,
                PRIMARY KEY(persona,revision));
            CREATE TABLE bonds(
                id INTEGER PRIMARY KEY AUTOINCREMENT, persona INTEGER REFERENCES personas(id),
                kind TEXT NOT NULL, body TEXT NOT NULL, stamp TEXT NOT NULL,
                UNIQUE(persona,kind,body));
            INSERT INTO personas VALUES(1,1);
            INSERT INTO persona_versions VALUES(1,1,
                json_object('name','Tokosaki','custom',coalesce((SELECT value FROM settings WHERE key='persona'),'')),
                strftime('%Y-%m-%dT%H:%M:%S+08:00','now','+8 hours'),'初始版本');
            INSERT OR REPLACE INTO settings VALUES('active_persona','1');
            ALTER TABLE turns ADD COLUMN persona INTEGER NOT NULL DEFAULT 1;
            PRAGMA user_version=4;
            COMMIT;
            """)
        if version < 5:
            init.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE plan_links(
                token TEXT PRIMARY KEY,
                event INTEGER UNIQUE REFERENCES records(id) ON DELETE CASCADE,
                origin INTEGER REFERENCES records(id) ON DELETE SET NULL
            );
            CREATE INDEX by_origin ON plan_links(origin);
            PRAGMA user_version=5;
            COMMIT;
            """)
        if version < 6:
            init.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE evidence(
                record INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
                start_pos INTEGER NOT NULL, end_pos INTEGER NOT NULL,
                method TEXT NOT NULL
            );
            PRAGMA user_version=6;
            COMMIT;
            """)
        if version < 7:
            init.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE adjustments(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                action TEXT NOT NULL, stamp TEXT NOT NULL, before_json TEXT NOT NULL,
                version INTEGER NOT NULL,
                child INTEGER REFERENCES records(id) ON DELETE SET NULL,
                child_version INTEGER, undone TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX by_adjusted_record ON adjustments(record,id);
            PRAGMA user_version=7;
            COMMIT;
            """)
        if version < 8:
            init.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE chat_plans(
                token TEXT PRIMARY KEY,
                turn INTEGER UNIQUE NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
                status TEXT NOT NULL, body TEXT NOT NULL,
                source INTEGER REFERENCES sources(id) ON DELETE CASCADE
            );
            CREATE TABLE scheduling_log(
                turn INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,
                action TEXT NOT NULL
            );
            PRAGMA user_version=8;
            COMMIT;
            """)
        if version < 9:
            init.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE memory_priority(
                record INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
                level INTEGER NOT NULL CHECK(level BETWEEN 1 AND 3)
            );
            CREATE TABLE insights(
                fingerprint TEXT PRIMARY KEY, status TEXT NOT NULL,
                record INTEGER REFERENCES records(id) ON DELETE CASCADE
            );
            PRAGMA user_version=9;
            COMMIT;
            """)
        if version < 10:
            init.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS qq_delivery(
                id TEXT PRIMARY KEY,
                trace TEXT NOT NULL,
                total INTEGER NOT NULL DEFAULT 0,
                accepted INTEGER NOT NULL DEFAULT 0,
                seq INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL DEFAULT 'processing',
                updated INTEGER NOT NULL
            );
            PRAGMA user_version=10;
            COMMIT;
            """)
        init.executescript(audit_store.SCHEMA + diagnostics.SCHEMA)
        with init:
            init.execute("""CREATE TABLE IF NOT EXISTS private_sources(
                source INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE
            )""")
            init.execute("""CREATE TABLE IF NOT EXISTS memory_activity(
                record INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
                hits INTEGER NOT NULL DEFAULT 0, checked INTEGER NOT NULL DEFAULT 0
            )""")
            init.execute("""CREATE TABLE IF NOT EXISTS turn_versions(
                turn INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL
            )""")
            init.execute("""CREATE TABLE IF NOT EXISTS persona_voice(
                persona INTEGER NOT NULL, revision INTEGER NOT NULL, choices TEXT NOT NULL,
                PRIMARY KEY(persona,revision)
            )""")
            from self_knowledge import sync

            sync(init)
            if mem.available():
                for row in init.execute(
                    "SELECT id FROM sources WHERE id NOT IN (SELECT source FROM vectors)"
                ).fetchall():
                    mem.index(init, row[0])
                mem.index_records(init)
    finally:
        init.close()


def db():
    if "db" not in g:
        g.db = connect()
        audit_store.install(g.db)
    return g.db


def close(error):
    if "db" in g:
        g.db.close()


def setting(key):
    row = db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else ""


def set_value(key, value):
    db().execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))
