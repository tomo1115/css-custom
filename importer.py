"""
CSVインポート共通ロジック。

手動アップロード (app.py) とフォルダ監視 (watcher.py) の両方から呼ばれる。
「取込プロファイル」の列マッピングに従って、装置(シリアル番号) / 検査実施記録 /
検査項目 を作成し、規格値超過・必須項目欠落を検知したらアラートを起票する。

しきい値超過やアラート発生時の通知先を増やしたい場合(メール送信等)は、
notify_alert() にフックを追加する。既定ではダッシュボード表示のみ。
"""

import csv
import io
import json
from datetime import datetime


class ImportError_(Exception):
    """取込に失敗した場合の例外(ファイル形式不正・必須列欠落など)。"""


DATETIME_FALLBACK_FORMATS = [
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%Y%m%d%H%M%S",
    "%Y%m%d",
]


def _split_list(s):
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def _parse_datetime(value, fmt):
    if not value:
        return None
    value = value.strip()
    formats = [fmt] if fmt else []
    formats += DATETIME_FALLBACK_FORMATS
    for f in formats:
        if not f:
            continue
        try:
            return datetime.strptime(value, f).isoformat(timespec="seconds")
        except ValueError:
            continue
    return None


def _judge_from_values(raw, ok_values, ng_values):
    v = (raw or "").strip()
    if v in ok_values:
        return "OK"
    if v in ng_values:
        return "NG"
    return ""


def notify_alert(alert_type, item_name, message, serial_number):
    """アラート発生時のフック。既定ではダッシュボード表示のみで何もしない。
    メール等を追加する場合はここで smtplib 等を呼び出す。"""
    return


def decode_bytes(raw, encoding):
    for enc in [encoding, "utf-8-sig", "cp932", "shift_jis", "utf-8"]:
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    raise ImportError_("ファイルの文字コードを判別できませんでした")


def read_rows(text, delimiter):
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter or ",")
    if not reader.fieldnames:
        raise ImportError_("ヘッダー行が見つかりません(1行目に列名が必要です)")
    return list(reader)


def import_bytes(db, profile, raw_bytes, filename):
    text = decode_bytes(raw_bytes, profile.get("encoding", "utf-8"))
    rows = read_rows(text, profile.get("delimiter", ","))
    return import_rows(db, profile, rows, filename)


def get_or_create_device(db, serial_number, model, performed_at):
    row = db.execute(
        "SELECT * FROM devices WHERE serial_number = ?", (serial_number,)
    ).fetchone()
    now = datetime.now().isoformat(timespec="seconds")
    if row is None:
        cur = db.execute(
            "INSERT INTO devices (serial_number, model, first_seen_at, last_inspected_at) "
            "VALUES (?, ?, ?, ?)",
            (serial_number, model or "", now, performed_at),
        )
        return cur.lastrowid
    device_id = row["id"]
    if model and model != row["model"]:
        db.execute("UPDATE devices SET model = ? WHERE id = ?", (model, device_id))
    if not row["last_inspected_at"] or performed_at > row["last_inspected_at"]:
        db.execute(
            "UPDATE devices SET last_inspected_at = ? WHERE id = ?", (performed_at, device_id)
        )
    return device_id


def import_rows(db, profile, rows, filename):
    """rows: list[dict] (CSVの1行 = 列名->値)。
    戻り値: {"row_count", "ok_count", "ng_count", "alert_count"}
    """
    serial_column = profile.get("serial_column")
    if not serial_column:
        raise ImportError_("プロファイルにシリアル番号列が設定されていません")

    items_cfg = profile.get("items") if "items" in profile else json.loads(profile.get("items_json") or "[]")
    ok_values = _split_list(profile.get("ok_values"))
    ng_values = _split_list(profile.get("ng_values"))
    model_column = profile.get("model_column") or ""
    datetime_column = profile.get("datetime_column") or ""
    datetime_format = profile.get("datetime_format") or ""
    operator_column = profile.get("operator_column") or ""
    overall_column = profile.get("overall_result_column") or ""
    profile_id = profile.get("id")

    now = datetime.now().isoformat(timespec="seconds")
    imported = ok_count = ng_count = alert_count = 0

    if not rows:
        raise ImportError_("データ行がありません")

    for i, row in enumerate(rows, start=1):
        serial = (row.get(serial_column) or "").strip()
        if not serial:
            continue

        performed_at = _parse_datetime(row.get(datetime_column), datetime_format) or now
        operator = (row.get(operator_column) or "").strip() if operator_column else ""
        model = (row.get(model_column) or "").strip() if model_column else ""

        device_id = get_or_create_device(db, serial, model, performed_at)

        item_results = []
        missing_required = []
        any_ng = False
        for cfg in items_cfg:
            col = cfg.get("column")
            raw = row.get(col)
            if raw is None or str(raw).strip() == "":
                if cfg.get("required"):
                    missing_required.append(cfg.get("item_name") or col)
                continue
            raw = str(raw).strip()
            lower = cfg.get("lower")
            upper = cfg.get("upper")
            judgement = ""
            try:
                numeric = float(raw)
                if lower is not None and numeric < float(lower):
                    judgement = "NG"
                elif upper is not None and numeric > float(upper):
                    judgement = "NG"
                elif lower is not None or upper is not None:
                    judgement = "OK"
            except (TypeError, ValueError):
                pass
            if judgement == "NG":
                any_ng = True
            item_results.append({
                "item_name": cfg.get("item_name") or col,
                "raw": raw,
                "unit": cfg.get("unit") or "",
                "lower": lower,
                "upper": upper,
                "judgement": judgement,
            })

        overall = ""
        if overall_column:
            overall = _judge_from_values(row.get(overall_column), ok_values, ng_values)
        if not overall:
            overall = "NG" if any_ng else "OK"

        cur = db.execute(
            """INSERT INTO inspection_runs
               (device_id, profile_id, performed_at, operator, source_file,
                row_number, overall_result, imported_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (device_id, profile_id, performed_at, operator, filename, i, overall, now),
        )
        run_id = cur.lastrowid

        for item in item_results:
            db.execute(
                """INSERT INTO inspection_items
                   (run_id, item_name, measured_value, unit, lower_limit, upper_limit, judgement)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (run_id, item["item_name"], item["raw"], item["unit"],
                 item["lower"], item["upper"], item["judgement"]),
            )
            if item["judgement"] == "NG":
                message = f"{item['item_name']} が規格値を外れています(測定値: {item['raw']}{item['unit']})"
                db.execute(
                    """INSERT INTO alerts
                       (device_id, run_id, alert_type, item_name, message, created_at)
                       VALUES (?, ?, 'threshold', ?, ?, ?)""",
                    (device_id, run_id, item["item_name"], message, now),
                )
                notify_alert("threshold", item["item_name"], message, serial)
                alert_count += 1

        for name in missing_required:
            message = f"必須項目「{name}」が検査結果に含まれていません"
            db.execute(
                """INSERT INTO alerts
                   (device_id, run_id, alert_type, item_name, message, created_at)
                   VALUES (?, ?, 'missing_item', ?, ?, ?)""",
                (device_id, run_id, name, message, now),
            )
            notify_alert("missing_item", name, message, serial)
            alert_count += 1

        imported += 1
        if overall == "NG":
            ng_count += 1
        else:
            ok_count += 1

    if imported == 0:
        raise ImportError_("シリアル番号列が空のため、取込めるデータ行がありませんでした")

    db.commit()
    return {
        "row_count": imported,
        "ok_count": ok_count,
        "ng_count": ng_count,
        "alert_count": alert_count,
    }


def log_import(db, filename, profile_id, row_count, ok_count, ng_count, status, message):
    now = datetime.now().isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO import_logs
           (filename, profile_id, imported_at, row_count, ok_count, ng_count, status, message)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (filename, profile_id, now, row_count, ok_count, ng_count, status, message),
    )
