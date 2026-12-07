from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config"

RAG_REVIEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS rag_reviews (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id),
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    state TEXT NOT NULL DEFAULT 'pending',
    level INTEGER CHECK(level BETWEEN 1 AND 4)
)
"""

OUTBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    kind TEXT NOT NULL CHECK(kind IN ('urgent', 'waiting', 'reply_overdue')),
    created_at INTEGER NOT NULL,
    next_attempt_at INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    delivered_at INTEGER,
    delivery_channel TEXT
)
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff (
    username TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK(role IN ('volunteer', 'coordinator')),
    salt TEXT NOT NULL,
    password TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS staff_sessions (
    token TEXT PRIMARY KEY,
    username TEXT NOT NULL REFERENCES staff(username) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS quick_options (
    id TEXT PRIMARY KEY,
    parent_id TEXT REFERENCES quick_options(id),
    label TEXT NOT NULL,
    prompt TEXT,
    position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY,
    guest_token TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL,
    urgent INTEGER NOT NULL DEFAULT 0,
    topic TEXT,
    assigned_to TEXT REFERENCES staff(username),
    first_read_at INTEGER,
    first_reply_at INTEGER,
    closed_at INTEGER
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    sender TEXT NOT NULL CHECK(sender IN ('guest', 'volunteer')),
    body TEXT NOT NULL,
    sent_at INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    UNIQUE(ticket_id, sender, request_id)
);
CREATE TABLE IF NOT EXISTS priority_history (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    urgent INTEGER NOT NULL CHECK(urgent IN (0, 1)),
    changed_at INTEGER NOT NULL,
    actor TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_queue ON tickets(closed_at, urgent, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_ticket ON messages(ticket_id, id);
CREATE INDEX IF NOT EXISTS idx_tickets_created ON tickets(created_at);
CREATE INDEX IF NOT EXISTS idx_priority_urgent_ticket ON priority_history(ticket_id) WHERE urgent = 1;
"""


def database_path():
    return Path(os.environ.get("COMPASS_DB", str(BASE / "data" / "compass.sqlite3"))).resolve()


@contextmanager
def connect(*, write=False):
    connection = sqlite3.connect(database_path(), timeout=8, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        if write:
            connection.execute("BEGIN IMMEDIATE")
        yield connection
        if write:
            connection.commit()
    except BaseException:
        if write:
            connection.rollback()
        raise
    finally:
        connection.close()


def initialize():
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(descriptor)
    with connect() as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(SCHEMA)
    options = json.loads((CONFIG / "quick_options.json").read_text(encoding="utf-8"))
    with connect(write=True) as connection:
        initialize_outbox(connection)
        initialize_rag_reviews(connection)
        connection.execute("DELETE FROM quick_options WHERE parent_id IS NOT NULL")
        connection.execute("DELETE FROM quick_options")
        for position, option in enumerate(options):
            insert_option(connection, option, None, position)
            for index, child in enumerate(option["children"]):
                insert_option(connection, child, option["id"], index)
        connection.execute("DELETE FROM staff_sessions WHERE expires_at <= ?", (int(time.time()),))


def initialize_outbox(connection):
    schema = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'outbox'"
    ).fetchone()
    if schema and "'reply_overdue'" not in schema["sql"]:
        # SQLite requires rebuilding the table to extend its CHECK constraint.
        connection.execute("ALTER TABLE outbox RENAME TO outbox_legacy")
        connection.execute(OUTBOX_SCHEMA)
        columns = "id, ticket_id, kind, created_at, next_attempt_at, attempts, delivered_at, delivery_channel"
        connection.execute(f"INSERT INTO outbox ({columns}) SELECT {columns} FROM outbox_legacy")
        connection.execute("DROP TABLE outbox_legacy")
    else:
        connection.execute(OUTBOX_SCHEMA)
    connection.execute("CREATE INDEX IF NOT EXISTS idx_outbox_pending ON outbox(delivered_at, next_attempt_at)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_outbox_urgent_ticket ON outbox(ticket_id) WHERE kind = 'urgent'")
    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_outbox_waiting ON outbox(ticket_id) WHERE kind = 'waiting'")
    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_outbox_reply ON outbox(ticket_id) WHERE kind = 'reply_overdue'")


def initialize_rag_reviews(connection):
    columns = connection.execute("PRAGMA table_info(rag_reviews)").fetchall()
    legacy = any(column["name"] == "ticket_id" and column["pk"] for column in columns)
    if legacy:
        connection.execute("ALTER TABLE rag_reviews RENAME TO rag_reviews_legacy")
    connection.execute(RAG_REVIEWS_SCHEMA)
    if legacy:
        connection.execute(
            """INSERT INTO rag_reviews (message_id, ticket_id, state, level)
               SELECT message_id, ticket_id, state, level FROM rag_reviews_legacy"""
        )
        connection.execute("DROP TABLE rag_reviews_legacy")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_rag_reviews_ticket ON rag_reviews(ticket_id, message_id DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_rag_reviews_pending ON rag_reviews(message_id) WHERE state = 'pending'"
    )


def insert_option(connection, option, parent_id, position):
    connection.execute(
        "INSERT INTO quick_options VALUES (?, ?, ?, ?, ?)",
        (option["id"], parent_id, option["label"], option.get("prompt"), position),
    )


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def password_hash(password, salt):
    import hashlib

    return hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=2**15,
                          r=8, p=1, maxmem=64 * 1024 * 1024).hex()


def save_staff(username, role, password):
    salt = secrets.token_hex(16)
    encoded = password_hash(password, salt)
    with connect(write=True) as connection:
        connection.execute(
            """INSERT INTO staff (username, role, salt, password) VALUES (?, ?, ?, ?)
               ON CONFLICT(username) DO UPDATE SET
               role = excluded.role, salt = excluded.salt, password = excluded.password""",
            (username, role, salt, encoded),
        )
        connection.execute("DELETE FROM staff_sessions WHERE username = ?", (username,))
