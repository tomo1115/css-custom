"""
検査結果・ログ管理ツール - バックエンド (Flask + SQLite)

- 検査装置がCSV/テキストを自動出力するログを、
  1) 共有フォルダの自動監視 (watcher.py)
  2) 画面からの手動アップロード
  の両方で取り込む。
- CSVの列構成は装置・工程ごとに異なる前提のため、「取込プロファイル」で
  列名 -> 項目名/単位/規格値(上下限) のマッピングを画面から登録できるようにする。
- 装置はシリアル番号単位でトレースし、検査結果を蓄積する。
- 規格値超過・必須項目の検査漏れを検知した場合はアラートを起票し、
  ダッシュボードで一覧できるようにする（メール通知等は拡張ポイントとして
  importer.notify_alert() に集約してある）。
"""

import io
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from flask import Flask, g, jsonify, request, render_template, send_file

import importer
import watcher

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("INSPECTION_DB", os.path.join(BASE_DIR, "inspection.db"))
WATCH_DIR = os.environ.get("INSPECTION_WATCH_DIR", os.path.join(BASE_DIR, "inbox"))
WATCH_INTERVAL = int(os.environ.get("INSPECTION_WATCH_INTERVAL", "20"))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024  # 取込ファイルは32MBまで


# --------------------------------------------------------------------------- #
# データベース
# --------------------------------------------------------------------------- #
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    serial_number     TEXT NOT NULL UNIQUE,
    model             TEXT NOT NULL DEFAULT '',
    first_seen_at     TEXT NOT NULL,
    last_inspected_at TEXT
);

CREATE TABLE IF NOT EXISTS import_profiles (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    name                  TEXT NOT NULL,
    description           TEXT NOT NULL DEFAULT '',
    filename_pattern      TEXT NOT NULL DEFAULT '*.csv',
    encoding              TEXT NOT NULL DEFAULT 'utf-8',
    delimiter             TEXT NOT NULL DEFAULT ',',
    serial_column         TEXT NOT NULL,
    model_column          TEXT NOT NULL DEFAULT '',
    datetime_column       TEXT NOT NULL DEFAULT '',
    datetime_format       TEXT NOT NULL DEFAULT '',
    operator_column       TEXT NOT NULL DEFAULT '',
    overall_result_column TEXT NOT NULL DEFAULT '',
    ok_values             TEXT NOT NULL DEFAULT 'OK,合格,PASS',
    ng_values             TEXT NOT NULL DEFAULT 'NG,不合格,FAIL',
    items_json            TEXT NOT NULL DEFAULT '[]',
    created_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inspection_runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id      INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    profile_id     INTEGER REFERENCES import_profiles(id) ON DELETE SET NULL,
    performed_at   TEXT NOT NULL,
    operator       TEXT NOT NULL DEFAULT '',
    source_file    TEXT NOT NULL DEFAULT '',
    row_number     INTEGER NOT NULL DEFAULT 0,
    overall_result TEXT NOT NULL DEFAULT 'OK',
    imported_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inspection_items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id         INTEGER NOT NULL REFERENCES inspection_runs(id) ON DELETE CASCADE,
    item_name      TEXT NOT NULL,
    measured_value TEXT NOT NULL DEFAULT '',
    unit           TEXT NOT NULL DEFAULT '',
    lower_limit    REAL,
    upper_limit    REAL,
    judgement      TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id     INTEGER REFERENCES devices(id) ON DELETE CASCADE,
    run_id        INTEGER REFERENCES inspection_runs(id) ON DELETE CASCADE,
    alert_type    TEXT NOT NULL,
    item_name     TEXT NOT NULL DEFAULT '',
    message       TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    acknowledged  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS import_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filename    TEXT NOT NULL,
    profile_id  INTEGER REFERENCES import_profiles(id) ON DELETE SET NULL,
    imported_at TEXT NOT NULL,
    row_count   INTEGER NOT NULL DEFAULT 0,
    ok_count    INTEGER NOT NULL DEFAULT 0,
    ng_count    INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'ok',
    message     TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_runs_device ON inspection_runs(device_id);
CREATE INDEX IF NOT EXISTS idx_runs_performed ON inspection_runs(performed_at);
CREATE INDEX IF NOT EXISTS idx_items_run ON inspection_items(run_id);
CREATE INDEX IF NOT EXISTS idx_alerts_ack ON alerts(acknowledged);
"""


def init_db():
    with closing(sqlite3.connect(DB_PATH)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        cur = db.execute("SELECT COUNT(*) AS c FROM import_profiles")
        if cur.fetchone()["c"] == 0:
            _seed_sample(db)
        db.commit()


def _seed_sample(db):
    """初回起動時にサンプルの取込プロファイルとデモデータを投入する。
    実運用では削除してよい。"""
    now = datetime.now().isoformat(timespec="seconds")
    items = [
        {"column": "電圧(V)", "item_name": "電圧", "unit": "V", "lower": 4.5, "upper": 5.5, "required": True},
        {"column": "電流(A)", "item_name": "電流", "unit": "A", "lower": 0.1, "upper": 2.0, "required": True},
        {"column": "絶縁抵抗(MΩ)", "item_name": "絶縁抵抗", "unit": "MΩ", "lower": 10, "upper": None, "required": True},
    ]
    cur = db.execute(
        """INSERT INTO import_profiles
           (name, description, filename_pattern, encoding, delimiter,
            serial_column, model_column, datetime_column, datetime_format,
            operator_column, overall_result_column, ok_values, ng_values,
            items_json, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            "サンプル(標準フォーマット)",
            "検査装置の出力例に合わせたサンプルです。実際の装置のCSV列名に合わせて編集するか、"
            "複製して新しいプロファイルを作成してください。",
            "*.csv", "utf-8", ",",
            "シリアル番号", "型式", "検査日時", "%Y-%m-%d %H:%M:%S",
            "担当者", "総合判定", "OK,合格,PASS", "NG,不合格,FAIL",
            json.dumps(items, ensure_ascii=False), now,
        ),
    )
    profile_id = cur.lastrowid

    # デモ用の検査記録（NGとしきい値超過を1件含める）
    today = datetime.now()
    demo_rows = []
    for day_offset in range(9, -1, -1):
        dt = today - timedelta(days=day_offset)
        for n, serial in enumerate(["DEMO-0001", "DEMO-0002"]):
            ng = (day_offset == 3 and n == 1)
            demo_rows.append({
                "シリアル番号": serial,
                "型式": "XM-200",
                "検査日時": dt.strftime(f"%Y-%m-%d {10 + n * 5:02d}:00:00"),
                "担当者": "サンプル太郎",
                "総合判定": "",
                "電圧(V)": "4.2" if ng else "5.0",
                "電流(A)": "1.0",
                "絶縁抵抗(MΩ)": "50",
            })
    importer.import_rows(db, dict_row(db, profile_id), demo_rows, "sample_seed.csv")


def dict_row(db, profile_id):
    row = db.execute("SELECT * FROM import_profiles WHERE id = ?", (profile_id,)).fetchone()
    return dict(row)


# --------------------------------------------------------------------------- #
# ルート: 画面
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    return render_template("index.html")


# --------------------------------------------------------------------------- #
# ダッシュボード
# --------------------------------------------------------------------------- #
@app.get("/api/dashboard")
def dashboard():
    db = get_db()
    device_count = db.execute("SELECT COUNT(*) AS c FROM devices").fetchone()["c"]

    today = datetime.now().date().isoformat()
    today_total = db.execute(
        "SELECT COUNT(*) AS c FROM inspection_runs WHERE substr(performed_at,1,10) = ?", (today,)
    ).fetchone()["c"]
    today_ng = db.execute(
        "SELECT COUNT(*) AS c FROM inspection_runs WHERE substr(performed_at,1,10) = ? AND overall_result = 'NG'",
        (today,),
    ).fetchone()["c"]

    since = (datetime.now() - timedelta(days=29)).date().isoformat()
    rows = db.execute(
        """SELECT substr(performed_at,1,10) AS d,
                  COUNT(*) AS total,
                  SUM(CASE WHEN overall_result = 'NG' THEN 1 ELSE 0 END) AS ng
           FROM inspection_runs
           WHERE substr(performed_at,1,10) >= ?
           GROUP BY d ORDER BY d""",
        (since,),
    ).fetchall()
    daily = [{"date": r["d"], "total": r["total"], "ng": r["ng"]} for r in rows]

    alerts = db.execute(
        """SELECT a.*, d.serial_number FROM alerts a
           LEFT JOIN devices d ON d.id = a.device_id
           WHERE a.acknowledged = 0
           ORDER BY a.created_at DESC LIMIT 20"""
    ).fetchall()

    logs = db.execute(
        "SELECT * FROM import_logs ORDER BY imported_at DESC LIMIT 10"
    ).fetchall()

    week_total = sum(d["total"] for d in daily[-7:]) if daily else 0
    week_ng = sum(d["ng"] for d in daily[-7:]) if daily else 0

    return jsonify({
        "device_count": device_count,
        "today_total": today_total,
        "today_ng": today_ng,
        "week_ng_rate": round(100 * week_ng / week_total, 1) if week_total else 0.0,
        "daily": daily,
        "unacked_alert_count": db.execute(
            "SELECT COUNT(*) AS c FROM alerts WHERE acknowledged = 0"
        ).fetchone()["c"],
        "recent_alerts": [dict(a) for a in alerts],
        "recent_imports": [dict(l) for l in logs],
        "watch_dir": WATCH_DIR,
    })


# --------------------------------------------------------------------------- #
# 装置 / 検査履歴
# --------------------------------------------------------------------------- #
@app.get("/api/devices")
def list_devices():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    result_filter = request.args.get("result", "")

    sql = """
        SELECT d.*,
               (SELECT COUNT(*) FROM inspection_runs r WHERE r.device_id = d.id) AS run_count,
               (SELECT overall_result FROM inspection_runs r
                  WHERE r.device_id = d.id ORDER BY performed_at DESC LIMIT 1) AS last_result
        FROM devices d
        WHERE 1=1
    """
    params = []
    if q:
        sql += " AND (d.serial_number LIKE ? OR d.model LIKE ?)"
        params += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY d.last_inspected_at DESC LIMIT 300"
    rows = db.execute(sql, params).fetchall()
    devices = [dict(r) for r in rows]
    if result_filter in ("OK", "NG"):
        devices = [d for d in devices if d["last_result"] == result_filter]
    return jsonify(devices)


@app.get("/api/devices/<int:device_id>")
def device_detail(device_id):
    db = get_db()
    device = db.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
    if not device:
        return jsonify({"error": "not found"}), 404
    runs = db.execute(
        "SELECT * FROM inspection_runs WHERE device_id = ? ORDER BY performed_at DESC LIMIT 200",
        (device_id,),
    ).fetchall()
    run_list = []
    for r in runs:
        items = db.execute(
            "SELECT * FROM inspection_items WHERE run_id = ? ORDER BY id", (r["id"],)
        ).fetchall()
        run_dict = dict(r)
        run_dict["items"] = [dict(i) for i in items]
        run_list.append(run_dict)
    return jsonify({"device": dict(device), "runs": run_list})


# --------------------------------------------------------------------------- #
# 取込プロファイル
# --------------------------------------------------------------------------- #
def profile_to_dict(row):
    d = dict(row)
    d["items"] = json.loads(d.pop("items_json") or "[]")
    return d


@app.get("/api/profiles")
def list_profiles():
    db = get_db()
    rows = db.execute("SELECT * FROM import_profiles ORDER BY id").fetchall()
    return jsonify([profile_to_dict(r) for r in rows])


_PROFILE_FIELDS = [
    "name", "description", "filename_pattern", "encoding", "delimiter",
    "serial_column", "model_column", "datetime_column", "datetime_format",
    "operator_column", "overall_result_column", "ok_values", "ng_values",
]


@app.post("/api/profiles")
def create_profile():
    data = request.get_json(force=True) or {}
    db = get_db()
    now = datetime.now().isoformat(timespec="seconds")
    values = [data.get(f, "") for f in _PROFILE_FIELDS]
    cur = db.execute(
        f"""INSERT INTO import_profiles
            ({', '.join(_PROFILE_FIELDS)}, items_json, created_at)
            VALUES ({', '.join(['?'] * len(_PROFILE_FIELDS))}, ?, ?)""",
        values + [json.dumps(data.get("items", []), ensure_ascii=False), now],
    )
    db.commit()
    row = db.execute("SELECT * FROM import_profiles WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(profile_to_dict(row)), 201


@app.put("/api/profiles/<int:pid>")
def update_profile(pid):
    data = request.get_json(force=True) or {}
    db = get_db()
    fields, values = [], []
    for f in _PROFILE_FIELDS:
        if f in data:
            fields.append(f"{f} = ?")
            values.append(data[f])
    if "items" in data:
        fields.append("items_json = ?")
        values.append(json.dumps(data["items"], ensure_ascii=False))
    if not fields:
        return jsonify({"ok": True})
    values.append(pid)
    db.execute(f"UPDATE import_profiles SET {', '.join(fields)} WHERE id = ?", values)
    db.commit()
    row = db.execute("SELECT * FROM import_profiles WHERE id = ?", (pid,)).fetchone()
    return jsonify(profile_to_dict(row))


@app.delete("/api/profiles/<int:pid>")
def delete_profile(pid):
    db = get_db()
    db.execute("DELETE FROM import_profiles WHERE id = ?", (pid,))
    db.commit()
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- #
# 取込（手動アップロード）
# --------------------------------------------------------------------------- #
@app.post("/api/import/upload")
def upload_import():
    db = get_db()
    file = request.files.get("file")
    profile_id = request.form.get("profile_id", type=int)
    if not file or not profile_id:
        return jsonify({"error": "file と profile_id は必須です"}), 400
    profile_row = db.execute(
        "SELECT * FROM import_profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    if not profile_row:
        return jsonify({"error": "指定されたプロファイルが見つかりません"}), 404

    profile = dict(profile_row)
    raw = file.read()
    try:
        result = importer.import_bytes(db, profile, raw, file.filename)
    except importer.ImportError_ as e:
        importer.log_import(db, file.filename, profile_id, 0, 0, 0, "error", str(e))
        db.commit()
        return jsonify({"error": str(e)}), 400

    importer.log_import(
        db, file.filename, profile_id,
        result["row_count"], result["ok_count"], result["ng_count"], "ok", "",
    )
    db.commit()
    return jsonify(result), 201


@app.get("/api/import/logs")
def import_logs():
    db = get_db()
    rows = db.execute(
        "SELECT * FROM import_logs ORDER BY imported_at DESC LIMIT 100"
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/api/watcher/status")
def watcher_status():
    return jsonify({
        "watch_dir": WATCH_DIR,
        "interval_seconds": WATCH_INTERVAL,
        "running": watcher.is_running(),
    })


# --------------------------------------------------------------------------- #
# アラート
# --------------------------------------------------------------------------- #
@app.get("/api/alerts")
def list_alerts():
    db = get_db()
    ack = request.args.get("ack")
    sql = """SELECT a.*, d.serial_number FROM alerts a
             LEFT JOIN devices d ON d.id = a.device_id"""
    params = []
    if ack in ("0", "1"):
        sql += " WHERE a.acknowledged = ?"
        params.append(int(ack))
    sql += " ORDER BY a.created_at DESC LIMIT 300"
    rows = db.execute(sql, params).fetchall()
    return jsonify([dict(r) for r in rows])


@app.put("/api/alerts/<int:alert_id>/ack")
def ack_alert(alert_id):
    db = get_db()
    db.execute("UPDATE alerts SET acknowledged = 1 WHERE id = ?", (alert_id,))
    db.commit()
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- #
# エクスポート（監査・報告用）
# --------------------------------------------------------------------------- #
@app.get("/api/export/runs.csv")
def export_runs_csv():
    import csv

    db = get_db()
    rows = db.execute(
        """SELECT r.*, d.serial_number, d.model FROM inspection_runs r
           JOIN devices d ON d.id = r.device_id
           ORDER BY r.performed_at DESC LIMIT 5000"""
    ).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["シリアル番号", "型式", "検査日時", "担当者", "総合判定", "取込元ファイル"])
    for r in rows:
        writer.writerow([
            r["serial_number"], r["model"], r["performed_at"], r["operator"],
            r["overall_result"], r["source_file"],
        ])
    out = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
    return send_file(
        out, mimetype="text/csv", as_attachment=True, download_name="inspection_runs.csv"
    )


if __name__ == "__main__":
    init_db()
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug:
        watcher.start(DB_PATH, WATCH_DIR, WATCH_INTERVAL)
    port = int(os.environ.get("PORT", 5000))
    app.run(host="127.0.0.1", port=port, debug=True)
