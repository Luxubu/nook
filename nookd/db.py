"""A small, thread-safe wrapper around one SQLite connection."""
import os
import sqlite3
import threading

from . import config

_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL COLLATE NOCASE, description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ready', error TEXT, allow_mac INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
  number INTEGER NOT NULL, file TEXT NOT NULL, name TEXT NOT NULL, event TEXT NOT NULL, branch TEXT NOT NULL,
  sha TEXT NOT NULL, message TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, error TEXT,
  created REAL NOT NULL, started REAL, finished REAL);
CREATE INDEX IF NOT EXISTS runs_repo ON runs(repo_id, id DESC);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  key TEXT NOT NULL, name TEXT NOT NULL, needs TEXT NOT NULL, spec TEXT NOT NULL, status TEXT NOT NULL,
  started REAL, finished REAL);
CREATE INDEX IF NOT EXISTS jobs_run ON jobs(run_id);
CREATE TABLE IF NOT EXISTS steps(
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL, started REAL, finished REAL);
CREATE INDEX IF NOT EXISTS steps_job ON steps(job_id);
CREATE TABLE IF NOT EXISTS secrets(
  repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE, name TEXT NOT NULL, value TEXT NOT NULL,
  updated REAL NOT NULL, PRIMARY KEY(repo_id, name));
CREATE TABLE IF NOT EXISTS apps(
  id INTEGER PRIMARY KEY AUTOINCREMENT, repo_id INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
  name TEXT NOT NULL, type TEXT NOT NULL, port INTEGER NOT NULL, status TEXT NOT NULL,
  desired TEXT NOT NULL DEFAULT 'running', note TEXT, release_id INTEGER, pid INTEGER, pid_start TEXT,
  updated REAL NOT NULL, UNIQUE(repo_id, name));
CREATE TABLE IF NOT EXISTS releases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, app_id INTEGER NOT NULL REFERENCES apps(id) ON DELETE CASCADE,
  run_id INTEGER NOT NULL, number INTEGER NOT NULL, sha TEXT NOT NULL, branch TEXT NOT NULL,
  message TEXT NOT NULL DEFAULT '', config TEXT NOT NULL, status TEXT NOT NULL, error TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sites(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, url TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS watch(
  key TEXT PRIMARY KEY, state TEXT NOT NULL, note TEXT, since REAL NOT NULL, last TEXT, last_since REAL,
  alerted INTEGER NOT NULL DEFAULT 0, alert INTEGER NOT NULL DEFAULT 1, hidden INTEGER NOT NULL DEFAULT 0, title TEXT, link TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, key TEXT NOT NULL, name TEXT NOT NULL, state TEXT NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS backups(
  repo_id INTEGER PRIMARY KEY REFERENCES repos(id) ON DELETE CASCADE, url TEXT NOT NULL, auto INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'waiting', error TEXT, sha TEXT, branch TEXT, tried REAL, saved REAL);
CREATE TABLE IF NOT EXISTS full_backups(
  id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, file TEXT, size INTEGER, status TEXT NOT NULL, error TEXT, detail TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS links(
  id INTEGER PRIMARY KEY AUTOINCREMENT, app_id INTEGER UNIQUE NOT NULL, app TEXT NOT NULL, repo TEXT NOT NULL, host TEXT UNIQUE NOT NULL, emails TEXT NOT NULL,
  state TEXT NOT NULL, error TEXT, zone TEXT NOT NULL, account TEXT NOT NULL, team TEXT NOT NULL, access_id TEXT, aud TEXT, dns_id TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS phones(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, key TEXT UNIQUE NOT NULL, created REAL NOT NULL, seen REAL NOT NULL);
CREATE INDEX IF NOT EXISTS releases_app ON releases(app_id, id DESC);
"""

COLUMNS = (("repos", "allow_buttons INTEGER NOT NULL DEFAULT 0"),
           ("watch", "off INTEGER NOT NULL DEFAULT 0"),    # 1: stopped with Nook's own button
           ("watch", "parts TEXT"),                        # the containers that were on when it last ran
           ("links", "hours INTEGER"),                     # how long it was asked to stay on. NULL: until it is turned off
           ("links", "until REAL"))                        # when that is over


def init():
    global _conn
    with _lock:
        if _conn:
            _conn.close()
        _conn = sqlite3.connect(config.DB, check_same_thread=False, isolation_level=None)
        os.chmod(config.DB, 0o600)  # holds secrets
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.executescript(SCHEMA)
        for table, column in COLUMNS:   # added since the first version
            if column.split()[0] not in [r["name"] for r in _conn.execute(f"PRAGMA table_info({table})")]:
                _conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")


def q(sql, *args):
    with _lock:
        return [dict(r) for r in _conn.execute(sql, args).fetchall()]


def one(sql, *args):
    rows = q(sql, *args)
    return rows[0] if rows else None


def ex(sql, *args):
    with _lock:
        return _conn.execute(sql, args).lastrowid


def update(table, id_, **fields):
    ex(f"UPDATE {table} SET {', '.join(k + '=?' for k in fields)} WHERE id=?", *fields.values(), id_)


class transaction:
    """Hold the lock and commit several writes together."""

    def __enter__(self):
        _lock.acquire()
        _conn.execute("BEGIN")

    def __exit__(self, exc, *_):
        try:
            _conn.execute("ROLLBACK" if exc else "COMMIT")
        finally:
            _lock.release()
