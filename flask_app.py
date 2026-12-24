# PythonAnywhere WSGI app: serves Project Odyssey and keeps the shared expense list in SQLite.
#
# Data safety rules this file follows:
#   * The database lives OUTSIDE the git checkout (default ~/odyssey_data/odyssey.db, override with ODYSSEY_DB),
#     so a git pull / clean / re-clone can never touch it.
#   * Nothing here ever drops, truncates or recreates tables. Schema creation is CREATE TABLE IF NOT EXISTS only.
#   * Every change is one explicit transaction (BEGIN IMMEDIATE ... COMMIT, ROLLBACK on error).
#   * Every replaced or deleted record is first copied into an append-only `history` table, so nothing is ever lost.
#   * If the database was initialised before and its file has gone missing, the API refuses to run (HTTP 503)
#     instead of silently starting a new empty database.
#   * Rolling backups are taken automatically (at most one per hour after a write, newest 30 kept) and on demand.
#
# Command line (run inside ~/odyssey):
#   python3 flask_app.py backup            # make a backup now
#   python3 flask_app.py restore FILE      # restore a backup (the current database is backed up first)
#   python3 flask_app.py export            # print every expense as JSON
import os, sys, json, glob, time, shutil, sqlite3, hmac, threading
from flask import Flask, send_from_directory, request, jsonify, abort

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.abspath(os.path.expanduser(os.environ.get("ODYSSEY_DB", "~/odyssey_data/odyssey.db")))
LEGACY_DB = os.path.join(HERE, "data", "odyssey.db")  # where earlier versions kept it (inside the repo)
BACKUP_DIR = os.path.abspath(os.path.expanduser(os.environ.get("ODYSSEY_BACKUP_DIR", "~/odyssey_backups")))
BACKUP_EVERY = 3600  # seconds between automatic backups
BACKUP_KEEP = 30
MARKER = DB + ".initialized"
SCHEMA_VERSION = 1
LOCK = threading.Lock()
app = Flask(__name__, static_folder=None)


class DbMissing(Exception):
    pass


def _connect():
    c = sqlite3.connect(DB, timeout=30, isolation_level=None)  # we manage transactions explicitly
    c.execute("PRAGMA busy_timeout = 30000")
    c.execute("PRAGMA synchronous = FULL")
    return c


def _schema(c):
    c.execute("CREATE TABLE IF NOT EXISTS expenses (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS history (n INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, op TEXT NOT NULL, id INTEGER NOT NULL, body TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    c.execute("INSERT OR IGNORE INTO meta (k, v) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))


def prepare():
    """Called once at start-up. Creates directories, migrates the old in-repo database if needed (copy only)."""
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    if not os.path.exists(DB):
        if os.path.exists(MARKER):
            # Was set up before and the file is gone: do NOT quietly create an empty one.
            print("ODYSSEY: database file is missing but was initialised before. Refusing to start empty. Restore a backup.", file=sys.stderr)
            return
        if os.path.exists(LEGACY_DB):
            # One-time migration: copy (never move) so the original stays exactly where it was.
            src = sqlite3.connect("file:%s?mode=ro" % LEGACY_DB, uri=True)
            dst = sqlite3.connect(DB)
            src.backup(dst)
            dst.close(); src.close()
            print("ODYSSEY: copied legacy database %s -> %s" % (LEGACY_DB, DB), file=sys.stderr)
    c = _connect()
    try:
        _schema(c)
    finally:
        c.close()
    with open(MARKER, "a"):
        pass


def backup_now(reason="auto"):
    """Consistent online copy using SQLite's backup API. Returns the path."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    path = os.path.join(BACKUP_DIR, "odyssey-%s.db" % time.strftime("%Y%m%d-%H%M%S"))
    src = sqlite3.connect(DB, timeout=30)
    dst = sqlite3.connect(path)
    try:
        src.backup(dst)
    finally:
        dst.close(); src.close()
    files = sorted(glob.glob(os.path.join(BACKUP_DIR, "odyssey-*.db")))
    for old in files[:-BACKUP_KEEP]:
        try:
            os.remove(old)
        except OSError:
            pass
    return path


def maybe_backup():
    try:
        files = sorted(glob.glob(os.path.join(BACKUP_DIR, "odyssey-*.db")))
        if not files or time.time() - os.path.getmtime(files[-1]) > BACKUP_EVERY:
            backup_now()
    except Exception as e:  # a failed backup must never break a save
        print("ODYSSEY: backup failed: %r" % (e,), file=sys.stderr)


def db():
    if not os.path.exists(DB):
        raise DbMissing()
    c = _connect()
    _schema(c)
    return c


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def clean(r):
    """Validate one expense record from the browser."""
    if not isinstance(r, dict):
        return None
    try:
        rid = int(r["id"])
        name = str(r["name"]).strip()[:120]
        amt = round(float(r["amt"]), 2)
        cat = str(r["cat"])[:60]
        paid = str(r["paid"])[:60]
        inc = [str(x)[:60] for x in r["inc"]][:40]
        day = int(r["day"])
    except Exception:
        return None
    if not name or not inc or not (0 < amt < 1e8) or not (1 <= day <= 8):
        return None
    out = {"id": rid, "name": name, "amt": amt, "cat": cat, "paid": paid, "inc": inc, "day": day}
    # Optional custom split: {person: cents}, must cover exactly the included people and add up to the total.
    sh = r.get("sh")
    if sh is not None:
        try:
            sh = {str(k)[:60]: int(v) for k, v in dict(sh).items()}
        except Exception:
            return None
        if set(sh) != set(inc) or any(v < 0 for v in sh.values()) or sum(sh.values()) != round(amt * 100):
            return None
        out["sh"] = sh
    # A recorded settle-up payment (payer paid inc[0]).
    if r.get("settle") is True:
        out["settle"] = True
    return out


def write(fn):
    """Run fn(connection) inside one explicit transaction. Commits on success, rolls back on any error."""
    with LOCK:
        c = db()
        try:
            c.execute("BEGIN IMMEDIATE")
            try:
                result = fn(c)
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
        finally:
            c.close()
    maybe_backup()
    return result


@app.errorhandler(DbMissing)
def _db_missing(e):
    resp = jsonify({"error": "database file missing; restore a backup"})
    resp.status_code = 503
    return resp


@app.route("/api/expenses", methods=["GET"])
def list_expenses():
    with LOCK:
        c = db()
        try:
            rows = c.execute("SELECT body FROM expenses ORDER BY id DESC").fetchall()
        finally:
            c.close()
    resp = jsonify({"expenses": [json.loads(b) for (b,) in rows]})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/expenses", methods=["POST"])
def change_expenses():
    data = request.get_json(silent=True) or {}
    op = data.get("op")
    if op == "put":
        r = clean(data.get("rec"))
        if not r:
            abort(400)

        def fn(c):
            old = c.execute("SELECT body FROM expenses WHERE id = ?", (r["id"],)).fetchone()
            body = json.dumps(r)
            if old and old[0] == body:
                return
            if old:
                c.execute("INSERT INTO history (ts, op, id, body) VALUES (?, 'replaced', ?, ?)", (now(), r["id"], old[0]))
            c.execute("INSERT OR REPLACE INTO expenses (id, body) VALUES (?, ?)", (r["id"], body))
            c.execute("INSERT INTO history (ts, op, id, body) VALUES (?, 'put', ?, ?)", (now(), r["id"], body))
        write(fn)
    elif op == "del":
        try:
            rid = int(data.get("id"))
        except (TypeError, ValueError):
            abort(400)

        def fn(c):
            old = c.execute("SELECT body FROM expenses WHERE id = ?", (rid,)).fetchone()
            if old:
                c.execute("INSERT INTO history (ts, op, id, body) VALUES (?, 'deleted', ?, ?)", (now(), rid, old[0]))
                c.execute("DELETE FROM expenses WHERE id = ?", (rid,))
        write(fn)
    else:
        abort(400)
    return jsonify({"ok": True})


@app.route("/api/health")
def health():
    c = db()
    try:
        n = c.execute("SELECT COUNT(*) FROM expenses").fetchone()[0]
    finally:
        c.close()
    resp = jsonify({"ok": True, "expenses": n})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/export")
def export_all():
    """Full JSON download for safekeeping. Disabled unless ODYSSEY_ADMIN_TOKEN is set; send it as ?token=..."""
    tok = os.environ.get("ODYSSEY_ADMIN_TOKEN", "")
    if not tok or not hmac.compare_digest(request.args.get("token", ""), tok):
        abort(404)
    c = db()
    try:
        ex = [json.loads(b) for (b,) in c.execute("SELECT body FROM expenses ORDER BY id").fetchall()]
        hist = [{"ts": t, "op": o, "id": i, "body": json.loads(b) if b else None} for (t, o, i, b) in c.execute("SELECT ts, op, id, body FROM history ORDER BY n").fetchall()]
    finally:
        c.close()
    resp = jsonify({"exported": now(), "expenses": ex, "history": hist})
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Disposition"] = "attachment; filename=odyssey-export.json"
    return resp


@app.route("/")
def home():
    return send_from_directory(HERE, "index.html")


@app.route("/<path:path>")
def files(path):
    # Only the site itself is public: never the database or this script.
    if path == "support.js" or path.startswith("assets/"):
        return send_from_directory(HERE, path)
    abort(404)


prepare()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "backup":
        print(backup_now("manual"))
    elif cmd == "restore" and len(sys.argv) > 2:
        src = os.path.abspath(os.path.expanduser(sys.argv[2]))
        chk = sqlite3.connect("file:%s?mode=ro" % src, uri=True)
        assert chk.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "backup file is corrupt"
        chk.execute("SELECT COUNT(*) FROM expenses").fetchone()
        chk.close()
        if os.path.exists(DB):
            print("current database saved as", backup_now("pre-restore"))
        tmp = DB + ".restoring"
        shutil.copyfile(src, tmp)
        os.replace(tmp, DB)
        print("restored", src, "->", DB, "(now click Reload on the Web tab)")
    elif cmd == "export":
        c = db()
        print(json.dumps([json.loads(b) for (b,) in c.execute("SELECT body FROM expenses ORDER BY id").fetchall()], indent=2))
    else:
        print(__doc__ if False else "usage: python3 flask_app.py backup | restore FILE | export")
