import os, json, sqlite3, csv, io, time
from datetime import datetime, timezone
from flask import Flask, request, jsonify, g, Response
from flask_sock import Sock
from scoring import DEFAULT_CONFIG, score_attempt, evaluate_frame

DB_PATH = os.environ.get("DB_PATH", "smartblade.db")
DEVICE_KEY = os.environ.get("DEVICE_KEY", "smartblade-secret")            # required: shared secret with the ESP32
INSTRUCTOR_KEY = os.environ.get("INSTRUCTOR_KEY", "")    # optional: protects config/export/outcome edits

app = Flask(__name__, static_folder="static", static_url_path="/static")
sock = Sock(app)
viewer_clients = set()

LIVE = {}
ACTIVE_TRAINEE = {"name": "", "reg_number": ""}
INTUBATION_STATUS = {
    "active": False,
    "event": "IDLE",
    "started_at": None,
    "ended_at": None,
    "start_monotonic": None,
    "duration_s": 0.0,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS learners(id INTEGER PRIMARY KEY, learner_code TEXT UNIQUE NOT NULL, cohort TEXT);
CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, session_ref TEXT NOT NULL, learner_id INTEGER NOT NULL,
  mode TEXT NOT NULL, config_version INTEGER, started_at TEXT, UNIQUE(session_ref, learner_id, mode));
CREATE TABLE IF NOT EXISTS attempts(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL, device_id TEXT, attempt_number INTEGER,
  mode TEXT NOT NULL, config_version INTEGER, start_time TEXT, duration_ms INTEGER, peak_tip_N REAL, peak_gum_N REAL,
  time_over_amber_ms INTEGER, time_over_red_ms INTEGER, lever_ms INTEGER, peak_angle_deg REAL, outcome TEXT DEFAULT 'not recorded',
  force_score REAL, angle_score REAL, time_score REAL, total_score REAL);
CREATE TABLE IF NOT EXISTS samples(attempt_id INTEGER NOT NULL, t_ms INTEGER, tip_N REAL, gum_N REAL, angle_deg REAL);
CREATE INDEX IF NOT EXISTS ix_samples ON samples(attempt_id);
CREATE TABLE IF NOT EXISTS configs(version INTEGER PRIMARY KEY, thresholds TEXT, weights TEXT, created_at TEXT);
"""

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH); g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db

@app.teardown_appcontext
def close(_):
    d = g.pop("db", None)
    if d: d.close()

def init_db():
    c = sqlite3.connect(DB_PATH); c.executescript(SCHEMA)
    cols_att = [r[1] for r in c.execute("PRAGMA table_info(attempts)").fetchall()]
    if "peak_tube_N" not in cols_att:
        c.execute("ALTER TABLE attempts ADD COLUMN peak_tube_N REAL DEFAULT 0")
    if "tube_delivered" not in cols_att:
        c.execute("ALTER TABLE attempts ADD COLUMN tube_delivered INTEGER DEFAULT 0")
    cols_smp = [r[1] for r in c.execute("PRAGMA table_info(samples)").fetchall()]
    if "tube_N" not in cols_smp:
        c.execute("ALTER TABLE samples ADD COLUMN tube_N REAL DEFAULT 0")
    cols_lrn = [r[1] for r in c.execute("PRAGMA table_info(learners)").fetchall()]
    if "full_name" not in cols_lrn:
        c.execute("ALTER TABLE learners ADD COLUMN full_name TEXT DEFAULT ''")
    if not c.execute("SELECT 1 FROM configs").fetchone():  # version 1 = default scoring config, not data
        c.execute("INSERT INTO configs VALUES(1,?,?,?)", (json.dumps(DEFAULT_CONFIG["thresholds"]), json.dumps(DEFAULT_CONFIG["weights"]), now()))
    c.commit(); c.close()

def get_config(version=None):
    q = "SELECT * FROM configs WHERE version=?" if version else "SELECT * FROM configs ORDER BY version DESC LIMIT 1"
    r = db().execute(q, (version,) if version else ()).fetchone()
    if not r: return None
    return {"version": r["version"], "thresholds": json.loads(r["thresholds"]), "weights": json.loads(r["weights"]), "created_at": r["created_at"]}

def need_device(f):
    from functools import wraps
    @wraps(f)
    def w(*a, **k):
        key = request.headers.get("X-Device-Key")
        if not DEVICE_KEY: return jsonify(error="Server has no DEVICE_KEY set"), 503
        if key != DEVICE_KEY: return jsonify(error="bad device key", received=key, expected=DEVICE_KEY), 401
        return f(*a, **k)
    return w

def instructor_ok(): return (not INSTRUCTOR_KEY) or request.headers.get("X-Instructor-Key") == INSTRUCTOR_KEY
def device_ok(): return bool(DEVICE_KEY) and request.headers.get("X-Device-Key") == DEVICE_KEY

def need_instructor(f):
    from functools import wraps
    @wraps(f)
    def w(*a, **k):
        if not instructor_ok(): return jsonify(error="instructor key required"), 401
        return f(*a, **k)
    return w

REQUIRED = ["device_id", "learner_code", "session_id", "attempt_number", "mode", "duration_ms", "peak_tip_N", "peak_gum_N",
            "time_over_amber_ms", "time_over_red_ms", "lever_ms", "peak_angle_deg"]
NUM = REQUIRED[5:]

def clean_outcome(o):
    o = (o or "not recorded").replace("_", " ").lower()
    return o if o in ("success", "fail", "not recorded") else None

def rescore(aid):
    d = db(); a = d.execute("SELECT * FROM attempts WHERE id=?", (aid,)).fetchone()
    cfg = get_config(a["config_version"]) or get_config()
    s = score_attempt(dict(a), cfg)
    d.execute("UPDATE attempts SET force_score=?,angle_score=?,time_score=?,total_score=? WHERE id=?",
              (s["force_score"], s["angle_score"], s["time_score"], s["total_score"], aid))
    return s

@app.post("/api/attempts")
@need_device
def post_attempt():
    j = request.get_json(silent=True) or {}
    miss = [k for k in REQUIRED if k not in j]
    if miss: return jsonify(error="missing fields", fields=miss), 400
    if j["mode"] not in ("feedback", "assessment"): return jsonify(error="mode must be feedback or assessment"), 400
    try:
        for k in NUM: float(j[k])
    except (TypeError, ValueError): return jsonify(error="numeric fields must be numbers"), 400
    outcome = clean_outcome(j.get("outcome"))
    if outcome is None: return jsonify(error="outcome must be success, fail or not recorded"), 400
    code = str(j["learner_code"]).strip()
    if not code: return jsonify(error="learner_code is empty"), 400
    d = db()
    cfg = (get_config(j.get("config_version")) if j.get("config_version") else None) or get_config()
    d.execute("INSERT OR IGNORE INTO learners(learner_code) VALUES(?)", (code,))
    lid = d.execute("SELECT id FROM learners WHERE learner_code=?", (code,)).fetchone()["id"]
    d.execute("INSERT OR IGNORE INTO sessions(session_ref,learner_id,mode,config_version,started_at) VALUES(?,?,?,?,?)",
              (str(j["session_id"]), lid, j["mode"], cfg["version"], now()))
    sid = d.execute("SELECT id FROM sessions WHERE session_ref=? AND learner_id=? AND mode=?", (str(j["session_id"]), lid, j["mode"])).fetchone()["id"]
    peak_tube_N = float(j.get("peak_tube_N", 0.0))
    tube_delivered = 1 if (j.get("tube_delivered") or peak_tube_N >= 0.25) else 0
    cur = d.execute("""INSERT INTO attempts(session_id,device_id,attempt_number,mode,config_version,start_time,duration_ms,peak_tip_N,peak_gum_N,
        peak_tube_N,tube_delivered,time_over_amber_ms,time_over_red_ms,lever_ms,peak_angle_deg,outcome) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (sid, j["device_id"], j["attempt_number"], j["mode"], cfg["version"], now(), j["duration_ms"], j["peak_tip_N"], j["peak_gum_N"],
         peak_tube_N, tube_delivered, j["time_over_amber_ms"], j["time_over_red_ms"], j["lever_ms"], j["peak_angle_deg"], outcome))
    aid = cur.lastrowid
    rows = [(aid, s["t_ms"], s["tip_N"], s["gum_N"], s.get("tube_N", 0.0), s["angle_deg"]) for s in (j.get("samples") or [])]
    d.executemany("INSERT INTO samples VALUES(?,?,?,?,?,?)", rows)
    s = rescore(aid); d.commit()
    return jsonify(id=aid, config_version=cfg["version"], tube_delivered=bool(tube_delivered), **s), 201

ATT_SQL = """SELECT a.*, l.learner_code, l.full_name, s.session_ref FROM attempts a JOIN sessions s ON s.id=a.session_id
             JOIN learners l ON l.id=s.learner_id"""

@app.get("/api/attempts")
def list_attempts():
    w, p = [], []
    for col, arg in (("l.learner_code", "learner"), ("s.session_ref", "session"), ("a.mode", "mode")):
        if request.args.get(arg): w.append(f"{col}=?"); p.append(request.args[arg])
    q = ATT_SQL + (" WHERE " + " AND ".join(w) if w else "") + " ORDER BY a.id DESC LIMIT ?"
    p.append(min(int(request.args.get("limit", 100)), 1000))
    return jsonify([dict(r) for r in db().execute(q, p)])

@app.get("/api/attempts/<int:aid>")
def get_attempt(aid):
    r = db().execute(ATT_SQL + " WHERE a.id=?", (aid,)).fetchone()
    if not r: return jsonify(error="not found"), 404
    smp = [dict(x) for x in db().execute("SELECT t_ms,tip_N,gum_N,tube_N,angle_deg FROM samples WHERE attempt_id=? ORDER BY t_ms", (aid,))]
    return jsonify(**dict(r), samples=smp, config=get_config(r["config_version"]))

@app.patch("/api/attempts/<int:aid>/outcome")
def set_outcome(aid):
    if not (device_ok() or instructor_ok()): return jsonify(error="not allowed"), 401
    o = clean_outcome((request.get_json(silent=True) or {}).get("outcome"))
    if o is None: return jsonify(error="outcome must be success, fail or not recorded"), 400
    if not db().execute("SELECT 1 FROM attempts WHERE id=?", (aid,)).fetchone(): return jsonify(error="not found"), 404
    db().execute("UPDATE attempts SET outcome=? WHERE id=?", (o, aid)); s = rescore(aid); db().commit()
    return jsonify(id=aid, outcome=o, **s)

@app.get("/api/config")
def read_config():
    if request.args.get("all"):
        return jsonify([{"version": r["version"], "created_at": r["created_at"]} for r in db().execute("SELECT * FROM configs ORDER BY version DESC")])
    return jsonify(get_config(request.args.get("version", type=int)))

@app.post("/api/config")
@need_instructor
def new_config():
    j = request.get_json(silent=True) or {}; cur = get_config()
    t, w = {**cur["thresholds"], **j.get("thresholds", {})}, {**cur["weights"], **j.get("weights", {})}
    try:
        t = {k: float(v) for k, v in t.items()}; w = {k: float(v) for k, v in w.items()}
    except (TypeError, ValueError): return jsonify(error="all values must be numbers"), 400
    if t["amber_N"] >= t["red_N"] or sum(w.values()) <= 0 or min(w.values()) < 0: return jsonify(error="need amber_N < red_N and weights >= 0"), 400
    v = cur["version"] + 1
    db().execute("INSERT INTO configs VALUES(?,?,?,?)", (v, json.dumps(t), json.dumps(w), now())); db().commit()
    return jsonify(get_config(v)), 201

@app.get("/api/learners")
def learners():
    return jsonify([dict(r) for r in db().execute("""SELECT l.learner_code, l.full_name, COUNT(a.id) attempts, MAX(a.start_time) last_attempt
        FROM learners l LEFT JOIN sessions s ON s.learner_id=l.id LEFT JOIN attempts a ON a.session_id=s.id GROUP BY l.id ORDER BY last_attempt DESC""")])

@app.get("/api/learners/<code>/summary")
def summary(code):
    rows = db().execute("""SELECT a.mode, COUNT(*) n, AVG(a.total_score) avg_total FROM attempts a JOIN sessions s ON s.id=a.session_id
        JOIN learners l ON l.id=s.learner_id WHERE l.learner_code=? GROUP BY a.mode""", (code,)).fetchall()
    m = {r["mode"]: {"attempts": r["n"], "avg_total": round(r["avg_total"], 1)} for r in rows}
    gap = round(m["feedback"]["avg_total"] - m["assessment"]["avg_total"], 1) if "feedback" in m and "assessment" in m else None
    return jsonify(modes=m, feedback_minus_assessment=gap)  # large positive gap = dependence on feedback

@app.get("/api/export.csv")
@need_instructor
def export():
    rows = db().execute(ATT_SQL + " ORDER BY a.id").fetchall(); out = io.StringIO()
    if rows:
        w = csv.writer(out); w.writerow(rows[0].keys()); [w.writerow(list(r)) for r in rows]
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=attempts.csv"})

@app.post("/api/live")          # device posts current readings while an attempt is running (feedback mode only)
@need_device
def post_live():
    j = request.get_json(silent=True) or {}
    LIVE.update(
        t=time.time(),
        mode=j.get("mode"),
        tip_N=float(j.get("tip_N", 0.0)),
        gum_N=float(j.get("gum_N", 0.0)),
        tube_N=float(j.get("tube_N", 0.0)),
        angle_deg=float(j.get("angle_deg", 0.0))
    )
    return jsonify(ok=True)

@app.get("/api/live")
def get_live():
    if not LIVE or time.time() - LIVE["t"] > 3 or LIVE.get("mode") != "feedback": return jsonify(active=False)
    return jsonify(
        active=True,
        tip_N=LIVE["tip_N"],
        gum_N=LIVE["gum_N"],
        tube_N=LIVE.get("tube_N", 0.0),
        angle_deg=LIVE["angle_deg"],
        config=get_config()
    )

def broadcast_to_viewers(payload_dict: dict):
    msg = json.dumps(payload_dict)
    dead_clients = set()
    for client in viewer_clients:
        try:
            client.send(msg)
        except Exception:
            dead_clients.add(client)
    viewer_clients.difference_update(dead_clients)

@app.get("/api/active-trainee")
def get_active_trainee():
    return jsonify(ACTIVE_TRAINEE)

@app.post("/api/active-trainee")
def set_active_trainee():
    j = request.get_json(silent=True) or {}
    name = str(j.get("name", "")).strip()
    reg_number = str(j.get("reg_number", "")).strip()
    ACTIVE_TRAINEE["name"] = name
    ACTIVE_TRAINEE["reg_number"] = reg_number

    if reg_number:
        d = db()
        d.execute("INSERT OR IGNORE INTO learners(learner_code, full_name) VALUES(?, ?)", (reg_number, name))
        if name:
            d.execute("UPDATE learners SET full_name=? WHERE learner_code=?", (name, reg_number))
        d.commit()

    broadcast_to_viewers({"type": "trainee_update", "trainee": ACTIVE_TRAINEE})
    return jsonify(ok=True, trainee=ACTIVE_TRAINEE)

@sock.route("/ws/sensor")
def sensor_stream(ws):
    """Receives live ESP32 telemetry and broadcasts orientation, intubation state, and trainee info."""
    while True:
        raw_msg = ws.receive()
        if raw_msg is None:
            break

        try:
            data = json.loads(raw_msg)
            result = evaluate_frame(data)
            data["score"] = result["score"]
            data["feedback"] = result["feedback"]
            data["trainee"] = ACTIVE_TRAINEE

            is_active = bool(data.get("attempt_active", False))
            now_mono = time.time()

            # Detect intubation START and END transitions from ESP32 buttons
            if is_active and not INTUBATION_STATUS["active"]:
                INTUBATION_STATUS["active"] = True
                INTUBATION_STATUS["event"] = "STARTED"
                INTUBATION_STATUS["started_at"] = datetime.now().strftime("%H:%M:%S")
                INTUBATION_STATUS["ended_at"] = None
                INTUBATION_STATUS["start_monotonic"] = now_mono
                INTUBATION_STATUS["duration_s"] = 0.0
            elif is_active and INTUBATION_STATUS["active"]:
                INTUBATION_STATUS["event"] = "ACTIVE"
                if INTUBATION_STATUS["start_monotonic"]:
                    INTUBATION_STATUS["duration_s"] = round(now_mono - INTUBATION_STATUS["start_monotonic"], 1)
            elif not is_active and INTUBATION_STATUS["active"]:
                INTUBATION_STATUS["active"] = False
                INTUBATION_STATUS["event"] = "ENDED"
                INTUBATION_STATUS["ended_at"] = datetime.now().strftime("%H:%M:%S")
                if INTUBATION_STATUS["start_monotonic"]:
                    INTUBATION_STATUS["duration_s"] = round(now_mono - INTUBATION_STATUS["start_monotonic"], 1)

            data["intubation"] = {
                "active": INTUBATION_STATUS["active"],
                "event": INTUBATION_STATUS["event"],
                "started_at": INTUBATION_STATUS["started_at"],
                "ended_at": INTUBATION_STATUS["ended_at"],
                "duration_s": INTUBATION_STATUS["duration_s"],
            }

            if is_active:
                LIVE.update(
                    t=now_mono,
                    mode="feedback",
                    tip_N=float(data.get("tip_force_N", 0.0)),
                    gum_N=float(data.get("gum_force_N", 0.0)),
                    tube_N=0.0,
                    angle_deg=float(data.get("handle_angle_deg", 0.0)),
                )

            broadcast_to_viewers(data)

        except Exception as e:
            print(f"[WS /ws/sensor error] {e}")

@sock.route("/ws/viewer")
def viewer_stream(ws):
    """Streams scored 3D orientation data to static/imu-3d/imu-3d.js."""
    viewer_clients.add(ws)
    try:
        while True:
            if ws.receive() is None:
                break
    finally:
        viewer_clients.discard(ws)

@app.get("/")
def home(): return app.send_static_file("index.html")

init_db()
if __name__ == "__main__":
    if not DEVICE_KEY: print("WARNING: set DEVICE_KEY or the device cannot post.")
    if not INSTRUCTOR_KEY: print("WARNING: INSTRUCTOR_KEY not set: config/export/outcome edits are open.")
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))