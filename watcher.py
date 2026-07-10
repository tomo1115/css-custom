"""
共有フォルダの自動監視。

検査装置がCSV/テキストを書き出す共有フォルダ(既定: ./inbox)を定期的にスキャンし、
ファイル名がプロファイルの filename_pattern に一致した最初のプロファイルで自動取込を行う。
取込んだファイルは inbox/processed/ へ、対応するプロファイルが見つからない・
取込に失敗したファイルは inbox/error/ へ移動する(誤って上書き・消失しないよう削除はしない)。
"""

import fnmatch
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime

import importer

_state = {"running": False}
_lock = threading.Lock()


def is_running():
    return _state["running"]


def _connect(db_path):
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def _pick_profile(db, filename):
    rows = db.execute("SELECT * FROM import_profiles ORDER BY id").fetchall()
    for row in rows:
        pattern = row["filename_pattern"] or "*.csv"
        if fnmatch.fnmatch(filename.lower(), pattern.lower()):
            return dict(row)
    return None


def _scan_once(db_path, watch_dir, processed_dir, error_dir):
    try:
        names = sorted(
            n for n in os.listdir(watch_dir)
            if os.path.isfile(os.path.join(watch_dir, n)) and not n.startswith(".")
        )
    except FileNotFoundError:
        return

    if not names:
        return

    db = _connect(db_path)
    try:
        for name in names:
            path = os.path.join(watch_dir, name)
            profile = _pick_profile(db, name)
            if profile is None:
                importer.log_import(db, name, None, 0, 0, 0, "error", "対応する取込プロファイルが見つかりません")
                db.commit()
                shutil.move(path, os.path.join(error_dir, name))
                continue
            try:
                with open(path, "rb") as f:
                    raw = f.read()
                result = importer.import_bytes(db, profile, raw, name)
                importer.log_import(
                    db, name, profile["id"], result["row_count"],
                    result["ok_count"], result["ng_count"], "ok", "",
                )
                db.commit()
                shutil.move(path, os.path.join(processed_dir, name))
            except Exception as e:  # 1ファイルの失敗で監視ループ全体を止めない
                db.rollback()
                importer.log_import(db, name, profile["id"], 0, 0, 0, "error", str(e))
                db.commit()
                shutil.move(path, os.path.join(error_dir, name))
    finally:
        db.close()


def _loop(db_path, watch_dir, interval):
    processed_dir = os.path.join(watch_dir, "processed")
    error_dir = os.path.join(watch_dir, "error")
    os.makedirs(watch_dir, exist_ok=True)
    os.makedirs(processed_dir, exist_ok=True)
    os.makedirs(error_dir, exist_ok=True)
    _state["running"] = True
    while True:
        try:
            _scan_once(db_path, watch_dir, processed_dir, error_dir)
        except Exception:
            pass
        time.sleep(interval)


def start(db_path, watch_dir, interval):
    with _lock:
        if _state["running"]:
            return
        t = threading.Thread(
            target=_loop, args=(db_path, watch_dir, interval), daemon=True,
        )
        t.start()
