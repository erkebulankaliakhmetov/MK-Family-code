import json
import sqlite3
from contextlib import contextmanager

from .config import cfg


def dump(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


@contextmanager
def db(write=False):
    conn = sqlite3.connect(cfg.db, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()


def init():
    cfg.db.parent.mkdir(exist_ok=True, parents=True)
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS inventory(id TEXT PRIMARY KEY,price INTEGER NOT NULL,active INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(sid TEXT PRIMARY KEY, channel TEXT, peer TEXT, state TEXT, touched REAL);
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, sid TEXT, role TEXT, content TEXT, created TEXT);
        CREATE INDEX IF NOT EXISTS chat ON messages(sid,id);
        CREATE TABLE IF NOT EXISTS tickets(code TEXT PRIMARY KEY,sid TEXT,channel TEXT,kind TEXT,data TEXT,status TEXT,paid INTEGER,created TEXT,updated TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,kind TEXT,detail TEXT,created TEXT);
        CREATE TABLE IF NOT EXISTS seen(key TEXT PRIMARY KEY,created REAL);
        CREATE TABLE IF NOT EXISTS inbox(id INTEGER PRIMARY KEY,key TEXT UNIQUE,channel TEXT,peer TEXT,payload TEXT,tries INTEGER DEFAULT 0,due REAL DEFAULT 0,received REAL);
        CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY,channel TEXT,peer TEXT,body TEXT,created REAL,due REAL DEFAULT 0,tries INTEGER DEFAULT 0,status TEXT DEFAULT 'queued',provider_id TEXT,error TEXT);
        CREATE TABLE IF NOT EXISTS delivery(channel TEXT,provider_id TEXT,status TEXT,error TEXT,created REAL,UNIQUE(channel,provider_id,status));
        CREATE INDEX IF NOT EXISTS in_peer ON inbox(channel,peer,id);
        CREATE INDEX IF NOT EXISTS out_peer ON outbox(channel,peer,status,id);
        CREATE INDEX IF NOT EXISTS out_queue ON outbox(channel,status,due,id);
        CREATE TABLE IF NOT EXISTS throttle(channel TEXT PRIMARY KEY,next_at REAL);
        """)
        if "buttons" not in {r[1] for r in c.execute("PRAGMA table_info(outbox)")}:
            c.execute("ALTER TABLE outbox ADD COLUMN buttons TEXT")
        # Never blindly resubmit an interrupted, possibly accepted, network write.
        c.execute("UPDATE outbox SET status='uncertain' WHERE status='sending'")
