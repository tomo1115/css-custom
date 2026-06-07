"""
ガントチャートアプリ - バックエンド (Flask + SQLite)

「やまガントチャート」相当の機能を、エクセルより手軽に使えるWebアプリとして提供する。
- プロジェクト / タスクの管理（階層・並び替え対応）
- 進捗、担当者、色、マイルストーン、先行タスク（依存）
- 土日・日本の祝日を考慮した稼働日計算
- JSON / CSV エクスポート、JSON インポート
- SQLite への自動保存
"""

import csv
import io
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta

from flask import Flask, g, jsonify, request, send_file, render_template

try:
    import jpholiday  # 日本の祝日（任意。未インストールでも動作する）
    _HAS_JPHOLIDAY = True
except Exception:  # pragma: no cover - 任意依存
    _HAS_JPHOLIDAY = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("GANTT_DB", os.path.join(BASE_DIR, "gantt.db"))

app = Flask(__name__)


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
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id    INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name          TEXT NOT NULL DEFAULT '新しいタスク',
    start_date    TEXT,
    end_date      TEXT,
    progress      INTEGER NOT NULL DEFAULT 0,
    assignee      TEXT NOT NULL DEFAULT '',
    color         TEXT NOT NULL DEFAULT '#4f86c6',
    parent_id     INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    predecessor_id INTEGER,
    is_milestone  INTEGER NOT NULL DEFAULT 0,
    collapsed     INTEGER NOT NULL DEFAULT 0,
    notes         TEXT NOT NULL DEFAULT '',
    sort_order    REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS holidays (
    project_id  INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    name        TEXT NOT NULL DEFAULT '休日',
    PRIMARY KEY (project_id, day)
);
"""


def init_db():
    with closing(sqlite3.connect(DB_PATH)) as db:
        db.executescript(SCHEMA)
        # 初回起動時はサンプルプロジェクトを用意する
        cur = db.execute("SELECT COUNT(*) AS c FROM projects")
        if cur.fetchone()[0] == 0:
            _seed_sample(db)
        db.commit()


def _seed_sample(db):
    now = datetime.now().isoformat(timespec="seconds")
    db.execute(
        "INSERT INTO projects (name, created_at) VALUES (?, ?)",
        ("サンプルプロジェクト", now),
    )
    pid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    today = date.today()

    def d(offset):
        return (today + timedelta(days=offset)).isoformat()

    rows = [
        # name, start, end, progress, assignee, color, parent, milestone, order
        ("要件定義", d(0), d(6), 100, "佐藤", "#4f86c6", None, 0, 1),
        ("ヒアリング", d(0), d(2), 100, "佐藤", "#4f86c6", 1, 0, 2),
        ("要件書作成", d(3), d(6), 80, "鈴木", "#4f86c6", 1, 0, 3),
        ("設計", d(7), d(16), 40, "鈴木", "#5cb85c", None, 0, 4),
        ("基本設計", d(7), d(11), 60, "鈴木", "#5cb85c", 4, 0, 5),
        ("詳細設計", d(12), d(16), 10, "高橋", "#5cb85c", 4, 0, 6),
        ("実装", d(17), d(30), 0, "高橋", "#f0ad4e", None, 0, 7),
        ("テスト", d(31), d(38), 0, "田中", "#d9534f", None, 0, 8),
        ("リリース", d(39), d(39), 0, "田中", "#9b59b6", None, 1, 9),
    ]
    id_map = {}
    for i, (name, s, e, prog, asg, color, parent_order, ms, order) in enumerate(rows, 1):
        parent_id = id_map.get(parent_order)
        db.execute(
            """INSERT INTO tasks
               (project_id, name, start_date, end_date, progress, assignee,
                color, parent_id, is_milestone, sort_order)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (pid, name, s, e, prog, asg, color, parent_id, ms, order),
        )
        id_map[order] = db.execute("SELECT last_insert_rowid()").fetchone()[0]


# --------------------------------------------------------------------------- #
# ヘルパー
# --------------------------------------------------------------------------- #
def task_to_dict(row):
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "name": row["name"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "progress": row["progress"],
        "assignee": row["assignee"],
        "color": row["color"],
        "parent_id": row["parent_id"],
        "predecessor_id": row["predecessor_id"],
        "is_milestone": bool(row["is_milestone"]),
        "collapsed": bool(row["collapsed"]),
        "notes": row["notes"],
        "sort_order": row["sort_order"],
    }


def _parse_date(value):
    if not value:
        return None
    return datetime.strptime(value[:10], "%Y-%m-%d").date()


# --------------------------------------------------------------------------- #
# ルート
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    return render_template("index.html")


@app.get("/api/projects")
def list_projects():
    db = get_db()
    rows = db.execute("SELECT * FROM projects ORDER BY id").fetchall()
    return jsonify([dict(r) for r in rows])


@app.post("/api/projects")
def create_project():
    data = request.get_json(force=True) or {}
    name = (data.get("name") or "新規プロジェクト").strip()
    db = get_db()
    now = datetime.now().isoformat(timespec="seconds")
    cur = db.execute(
        "INSERT INTO projects (name, created_at) VALUES (?, ?)", (name, now)
    )
    db.commit()
    return jsonify({"id": cur.lastrowid, "name": name, "created_at": now}), 201


@app.put("/api/projects/<int:pid>")
def update_project(pid):
    data = request.get_json(force=True) or {}
    db = get_db()
    db.execute(
        "UPDATE projects SET name = ? WHERE id = ?",
        ((data.get("name") or "").strip(), pid),
    )
    db.commit()
    return jsonify({"ok": True})


@app.delete("/api/projects/<int:pid>")
def delete_project(pid):
    db = get_db()
    db.execute("DELETE FROM projects WHERE id = ?", (pid,))
    db.commit()
    return jsonify({"ok": True})


@app.get("/api/projects/<int:pid>/tasks")
def list_tasks(pid):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM tasks WHERE project_id = ? ORDER BY sort_order, id", (pid,)
    ).fetchall()
    return jsonify([task_to_dict(r) for r in rows])


@app.post("/api/projects/<int:pid>/tasks")
def create_task(pid):
    data = request.get_json(force=True) or {}
    db = get_db()
    max_order = db.execute(
        "SELECT COALESCE(MAX(sort_order), 0) AS m FROM tasks WHERE project_id = ?", (pid,)
    ).fetchone()["m"]
    today = date.today().isoformat()
    cur = db.execute(
        """INSERT INTO tasks
           (project_id, name, start_date, end_date, progress, assignee, color,
            parent_id, predecessor_id, is_milestone, notes, sort_order)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            pid,
            data.get("name", "新しいタスク"),
            data.get("start_date", today),
            data.get("end_date", today),
            int(data.get("progress", 0)),
            data.get("assignee", ""),
            data.get("color", "#4f86c6"),
            data.get("parent_id"),
            data.get("predecessor_id"),
            1 if data.get("is_milestone") else 0,
            data.get("notes", ""),
            max_order + 1,
        ),
    )
    db.commit()
    row = db.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(task_to_dict(row)), 201


_EDITABLE = {
    "name", "start_date", "end_date", "progress", "assignee", "color",
    "parent_id", "predecessor_id", "is_milestone", "collapsed", "notes",
    "sort_order",
}


@app.put("/api/tasks/<int:tid>")
def update_task(tid):
    data = request.get_json(force=True) or {}
    fields, values = [], []
    for key in _EDITABLE:
        if key in data:
            val = data[key]
            if key in ("is_milestone", "collapsed"):
                val = 1 if val else 0
            fields.append(f"{key} = ?")
            values.append(val)
    if not fields:
        return jsonify({"ok": True})
    values.append(tid)
    db = get_db()
    db.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?", values)
    db.commit()
    row = db.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
    return jsonify(task_to_dict(row))


@app.delete("/api/tasks/<int:tid>")
def delete_task(tid):
    db = get_db()
    db.execute("DELETE FROM tasks WHERE id = ?", (tid,))
    db.commit()
    return jsonify({"ok": True})


@app.post("/api/tasks/reorder")
def reorder_tasks():
    """[{id, sort_order, parent_id}, ...] の一括更新で並び替え・階層変更を反映する。"""
    data = request.get_json(force=True) or {}
    items = data.get("items", [])
    db = get_db()
    for it in items:
        db.execute(
            "UPDATE tasks SET sort_order = ?, parent_id = ? WHERE id = ?",
            (it.get("sort_order", 0), it.get("parent_id"), it["id"]),
        )
    db.commit()
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- #
# 休日
# --------------------------------------------------------------------------- #
@app.get("/api/holidays")
def get_holidays():
    """指定期間の休日（祝日 + ユーザー定義）を返す。"""
    start = _parse_date(request.args.get("start"))
    end = _parse_date(request.args.get("end"))
    pid = request.args.get("project_id", type=int)
    result = {}

    if start and end and _HAS_JPHOLIDAY:
        cur = start
        while cur <= end:
            name = jpholiday.is_holiday_name(cur)
            if name:
                result[cur.isoformat()] = name
            cur += timedelta(days=1)

    if pid:
        db = get_db()
        for r in db.execute(
            "SELECT day, name FROM holidays WHERE project_id = ?", (pid,)
        ).fetchall():
            result[r["day"]] = r["name"]

    return jsonify(result)


@app.post("/api/projects/<int:pid>/holidays")
def add_holiday(pid):
    data = request.get_json(force=True) or {}
    db = get_db()
    db.execute(
        "INSERT OR REPLACE INTO holidays (project_id, day, name) VALUES (?, ?, ?)",
        (pid, data["day"], data.get("name", "休日")),
    )
    db.commit()
    return jsonify({"ok": True})


@app.delete("/api/projects/<int:pid>/holidays/<day>")
def remove_holiday(pid, day):
    db = get_db()
    db.execute(
        "DELETE FROM holidays WHERE project_id = ? AND day = ?", (pid, day)
    )
    db.commit()
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- #
# エクスポート / インポート
# --------------------------------------------------------------------------- #
@app.get("/api/projects/<int:pid>/export.csv")
def export_csv(pid):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM tasks WHERE project_id = ? ORDER BY sort_order, id", (pid,)
    ).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["ID", "タスク名", "開始日", "終了日", "進捗(%)", "担当者", "マイルストーン", "メモ"]
    )
    for r in rows:
        writer.writerow(
            [
                r["id"], r["name"], r["start_date"] or "", r["end_date"] or "",
                r["progress"], r["assignee"], "○" if r["is_milestone"] else "",
                r["notes"],
            ]
        )
    out = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
    return send_file(
        out, mimetype="text/csv", as_attachment=True,
        download_name=f"gantt_{pid}.csv",
    )


@app.get("/api/projects/<int:pid>/export.json")
def export_json(pid):
    db = get_db()
    proj = db.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    tasks = db.execute(
        "SELECT * FROM tasks WHERE project_id = ? ORDER BY sort_order, id", (pid,)
    ).fetchall()
    holidays = db.execute(
        "SELECT day, name FROM holidays WHERE project_id = ?", (pid,)
    ).fetchall()
    payload = {
        "project": dict(proj) if proj else None,
        "tasks": [task_to_dict(t) for t in tasks],
        "holidays": [dict(h) for h in holidays],
    }
    return jsonify(payload)


@app.post("/api/projects/import")
def import_json():
    data = request.get_json(force=True) or {}
    tasks = data.get("tasks", [])
    name = (data.get("project") or {}).get("name") or "インポート"
    db = get_db()
    now = datetime.now().isoformat(timespec="seconds")
    cur = db.execute(
        "INSERT INTO projects (name, created_at) VALUES (?, ?)", (name, now)
    )
    pid = cur.lastrowid

    # 旧ID -> 新ID のマップを作りながら挿入（親・先行関係を保つため2パス）
    id_map = {}
    for t in tasks:
        c = db.execute(
            """INSERT INTO tasks
               (project_id, name, start_date, end_date, progress, assignee, color,
                is_milestone, notes, sort_order)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pid, t.get("name", ""), t.get("start_date"), t.get("end_date"),
                int(t.get("progress", 0)), t.get("assignee", ""),
                t.get("color", "#4f86c6"), 1 if t.get("is_milestone") else 0,
                t.get("notes", ""), t.get("sort_order", 0),
            ),
        )
        id_map[t.get("id")] = c.lastrowid
    for t in tasks:
        new_id = id_map.get(t.get("id"))
        parent = id_map.get(t.get("parent_id"))
        pred = id_map.get(t.get("predecessor_id"))
        db.execute(
            "UPDATE tasks SET parent_id = ?, predecessor_id = ? WHERE id = ?",
            (parent, pred, new_id),
        )
    for h in data.get("holidays", []):
        db.execute(
            "INSERT OR REPLACE INTO holidays (project_id, day, name) VALUES (?, ?, ?)",
            (pid, h["day"], h.get("name", "休日")),
        )
    db.commit()
    return jsonify({"id": pid}), 201


if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="127.0.0.1", port=port, debug=True)
