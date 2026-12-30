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
        schema = (ROOT / "schema.sql").read_text(encoding="utf-8").split(";")
        if not columns:
            for statement in schema:
                con.execute(statement)
        elif "is_guest" not in columns:  # made before the site worked without an account
            con.execute("ALTER TABLE users ADD COLUMN is_guest INTEGER NOT NULL DEFAULT 0")
        if columns and "quizzed" not in {column["name"] for column in con.execute("PRAGMA table_info(skills)")}:
            con.execute("ALTER TABLE skills ADD COLUMN quizzed INTEGER NOT NULL DEFAULT 0")
        if columns and "hours" not in columns:  # made before the study plan
            con.execute("ALTER TABLE users ADD COLUMN hours INTEGER NOT NULL DEFAULT 0")
            con.execute(next(statement for statement in schema if "CREATE TABLE ticks" in statement))
        # Add the jobs and courses in seed.py that this database hasn't had yet. The number of each that it has had is
        # kept, so one that an admin deletes stays deleted.
        had = con.execute("PRAGMA user_version").fetchone()[0] or (9 if columns else 0)  # 9 before this was kept
        seen = con.execute("PRAGMA application_id").fetchone()[0] or (87 if columns else 0)  # 87 before this was kept
        if had < len(seed.ROLES) or seen < len(seed.COURSES):
            covered = {skill for skill, in con.execute("SELECT skill_covered FROM courses")}
            con.executemany(
                "INSERT INTO courses (skill_covered, difficulty, course_name, provider, duration, url, description)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [course for number, course in enumerate(seed.COURSES)
                 if number >= seen or had < len(seed.ROLES) and course[0] not in covered])
            for name, description, required in seed.ROLES[had:]:
                job = con.execute("INSERT OR IGNORE INTO job_roles (role_name, description) VALUES (?, ?)",
                                  (name, description))
                if job.rowcount:  # not when an admin has already made a job with this name
                    con.executemany("INSERT INTO role_skills VALUES (?, ?, ?)",
                                    [(job.lastrowid, skill, level) for skill, level in required.items()])
            con.execute(f"PRAGMA user_version = {len(seed.ROLES)}")
            con.execute(f"PRAGMA application_id = {len(seed.COURSES)}")
        # ponytail: guests idle for 30 days are cleared at startup; use a daily job if the server runs for months
        con.execute("DELETE FROM users WHERE is_guest = 1 AND registration_date < date('now', 'localtime', '-30 days')"
                    " AND user_id NOT IN (SELECT user_id FROM activity_log WHERE user_id IS NOT NULL"
                    " AND created_at > datetime('now', 'localtime', '-30 days'))")
    con.close()
