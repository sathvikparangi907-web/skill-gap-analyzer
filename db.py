"""Database layer: connection, first-run setup and the activity log."""
import os
import sqlite3
from pathlib import Path

from flask import g, request

import seed

ROOT = Path(__file__).parent
PATH = Path(os.environ.get("DATABASE", ROOT / "instance" / "app.db"))
NETWORK_DISK = os.environ.get("NETWORK_DISK") == "1"  # set online, where the disk is usually another computer's


def connect():
    con = sqlite3.connect(PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    if not NETWORK_DISK:
        con.execute("PRAGMA synchronous = NORMAL")  # safe with WAL, and saves don't wait for the disk each time
    return con


def db():
    """This request's connection. Wrap writes in `with db():` to commit or roll back."""
    if "db" not in g:
        g.db = connect()
    return g.db


def close(_error=None):
    if "db" in g:
        g.pop("db").close()


def rows(sql, *args):
    return db().execute(sql, args).fetchall()


def row(sql, *args):
    return db().execute(sql, args).fetchone()


def log(action, detail="", user_id=None):
    """Record an action. Call inside `with db():`."""
    user_id = user_id or (g.user["user_id"] if g.get("user") else None)
    db().execute("INSERT INTO activity_log (user_id, action, detail, ip) VALUES (?, ?, ?, ?)",
                 (user_id, action, detail, request.remote_addr or ""))


def init():
    """Create and fill the database on first run, or bring an older one up to date. All or nothing."""
    PATH.parent.mkdir(parents=True, exist_ok=True)
    new, con = not PATH.exists(), connect()
    if new and not NETWORK_DISK:  # where WAL can't work
        con.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer. The file remembers this.
    with con:
        con.execute("BEGIN IMMEDIATE")
        columns = {column["name"] for column in con.execute("PRAGMA table_info(users)")}
        if not columns:
            for statement in (ROOT / "schema.sql").read_text(encoding="utf-8").split(";"):
                con.execute(statement)
            con.executemany(
                "INSERT INTO courses (skill_covered, difficulty, course_name, provider, duration, url, description)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)", seed.COURSES)
            for name, description, required in seed.ROLES:
                role_id = con.execute("INSERT INTO job_roles (role_name, description) VALUES (?, ?)",
                                      (name, description)).lastrowid
                con.executemany("INSERT INTO role_skills VALUES (?, ?, ?)",
                                [(role_id, skill, level) for skill, level in required.items()])
        elif "is_guest" not in columns:  # made before the site worked without an account
            con.execute("ALTER TABLE users ADD COLUMN is_guest INTEGER NOT NULL DEFAULT 0")
        # ponytail: guests idle for 30 days are cleared at startup; use a daily job if the server runs for months
        con.execute("DELETE FROM users WHERE is_guest = 1 AND registration_date < date('now', 'localtime', '-30 days')"
                    " AND user_id NOT IN (SELECT user_id FROM activity_log WHERE user_id IS NOT NULL"
                    " AND created_at > datetime('now', 'localtime', '-30 days'))")
    con.close()
