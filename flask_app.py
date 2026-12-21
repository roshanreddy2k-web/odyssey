# PythonAnywhere WSGI app: serves Project Odyssey and keeps the shared expense list in SQLite.
import os, json, sqlite3, threading
from flask import Flask, send_from_directory, request, jsonify, abort

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "data", "odyssey.db")
os.makedirs(os.path.dirname(DB), exist_ok=True)
LOCK = threading.Lock()
app = Flask(__name__, static_folder=None)


def db():
    c = sqlite3.connect(DB, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS expenses (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
    return c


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


@app.route("/api/expenses", methods=["GET"])
def list_expenses():
    with LOCK, db() as c:
        rows = c.execute("SELECT body FROM expenses ORDER BY id DESC").fetchall()
    resp = jsonify({"expenses": [json.loads(b) for (b,) in rows]})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/expenses", methods=["POST"])
def change_expenses():
    data = request.get_json(silent=True) or {}
    with LOCK, db() as c:
        if data.get("op") == "put":
            r = clean(data.get("rec"))
            if not r:
                abort(400)
            c.execute("INSERT OR REPLACE INTO expenses (id, body) VALUES (?, ?)", (r["id"], json.dumps(r)))
        elif data.get("op") == "del":
            try:
                c.execute("DELETE FROM expenses WHERE id = ?", (int(data.get("id")),))
            except (TypeError, ValueError):
                abort(400)
        else:
            abort(400)
    return jsonify({"ok": True})


@app.route("/")
def home():
    return send_from_directory(HERE, "index.html")


@app.route("/<path:path>")
def files(path):
    # Only the site itself is public: never the database or this script.
    if path == "support.js" or path.startswith("assets/"):
        return send_from_directory(HERE, path)
    abort(404)
