"""
レシピカードアプリ — Recipe Scrapbook

写真やウェブ上のレシピを、フォーマットの揃った「レシピカード」に落とし込み、
昔の切り抜きで作った自作レシピブックのように整理・閲覧できるアプリ。

- 📷 写真アップロード      … 料理／レシピの写真をカードの主役として取り込み
- 🔗 URL 取り込み          … レシピページの構造化データ(JSON-LD)から材料・手順・写真を自動抽出
- 🗂 整理・検索            … カテゴリ／タグ／お気に入り／全文検索でいつでも閲覧
- 📐 フォーマット統一       … すべてのレシピを同じ項目（材料・手順・時間・人数…）で管理
"""

import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

from flask import (
    Flask,
    g,
    jsonify,
    request,
    send_from_directory,
    render_template,
    abort,
)

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "recipes.db")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic"}
MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # 12MB

os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES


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


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS recipes (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            title        TEXT    NOT NULL DEFAULT '無題のレシピ',
            category     TEXT    NOT NULL DEFAULT '',
            image        TEXT    NOT NULL DEFAULT '',
            servings     TEXT    NOT NULL DEFAULT '',
            prep_time    TEXT    NOT NULL DEFAULT '',
            cook_time    TEXT    NOT NULL DEFAULT '',
            ingredients  TEXT    NOT NULL DEFAULT '[]',   -- JSON: [{"item": "...", "amount": "..."}]
            steps        TEXT    NOT NULL DEFAULT '[]',   -- JSON: ["手順1", "手順2", ...]
            tags         TEXT    NOT NULL DEFAULT '[]',   -- JSON: ["和食", ...]
            notes        TEXT    NOT NULL DEFAULT '',
            source_url   TEXT    NOT NULL DEFAULT '',
            source_name  TEXT    NOT NULL DEFAULT '',
            favorite     INTEGER NOT NULL DEFAULT 0,
            created_at   TEXT    NOT NULL,
            updated_at   TEXT    NOT NULL
        );
        """
    )
    db.commit()

    # 初回起動時はサンプルレシピを1枚用意して、空っぽの画面を避ける
    count = db.execute("SELECT COUNT(*) AS n FROM recipes").fetchone()[0]
    if count == 0:
        now = _now()
        db.execute(
            """INSERT INTO recipes
               (title, category, servings, prep_time, cook_time,
                ingredients, steps, tags, notes, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "基本の肉じゃが",
                "和食",
                "2人分",
                "10分",
                "25分",
                json.dumps(
                    [
                        {"item": "牛こま切れ肉", "amount": "150g"},
                        {"item": "じゃがいも", "amount": "3個"},
                        {"item": "玉ねぎ", "amount": "1個"},
                        {"item": "にんじん", "amount": "1/2本"},
                        {"item": "だし汁", "amount": "300ml"},
                        {"item": "醤油・みりん・砂糖", "amount": "各大さじ2"},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps(
                    [
                        "じゃがいも・にんじんを乱切り、玉ねぎはくし切りにする。",
                        "鍋で牛肉を炒め、色が変わったら野菜を加えてさっと炒める。",
                        "だし汁と調味料を加え、落としぶたをして中火で15分煮る。",
                        "煮汁が1/3ほどになるまで煮詰めて、味を含ませたら完成。",
                    ],
                    ensure_ascii=False,
                ),
                json.dumps(["定番", "おふくろの味"], ensure_ascii=False),
                "祖母のノートから書き起こした一枚。",
                now,
                now,
            ),
        )
        db.commit()
    db.close()


# --------------------------------------------------------------------------- #
# ヘルパー
# --------------------------------------------------------------------------- #
def _now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _json_field(value, default):
    """DB に格納された JSON 文字列を Python オブジェクトに戻す。"""
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def row_to_recipe(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "category": row["category"],
        "image": row["image"],
        "servings": row["servings"],
        "prep_time": row["prep_time"],
        "cook_time": row["cook_time"],
        "ingredients": _json_field(row["ingredients"], []),
        "steps": _json_field(row["steps"], []),
        "tags": _json_field(row["tags"], []),
        "notes": row["notes"],
        "source_url": row["source_url"],
        "source_name": row["source_name"],
        "favorite": bool(row["favorite"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _norm_ingredients(value):
    """材料を [{"item","amount"}] の形に正規化する。文字列リストも許容。"""
    out = []
    if not isinstance(value, list):
        return out
    for it in value:
        if isinstance(it, dict):
            item = str(it.get("item", "")).strip()
            amount = str(it.get("amount", "")).strip()
        else:
            item, amount = str(it).strip(), ""
        if item or amount:
            out.append({"item": item, "amount": amount})
    return out


def _norm_steps(value):
    out = []
    if not isinstance(value, list):
        return out
    for s in value:
        text = str(s).strip()
        if text:
            out.append(text)
    return out


def _norm_tags(value):
    out = []
    if isinstance(value, str):
        value = [t for t in re.split(r"[,、\s]+", value) if t]
    if not isinstance(value, list):
        return out
    for t in value:
        text = str(t).strip()
        if text and text not in out:
            out.append(text)
    return out


def payload_to_columns(data, *, partial=False):
    """リクエストボディ -> DB カラムの dict。partial=True で渡された項目だけ更新。"""
    cols = {}

    def setif(key, transform=lambda x: x):
        if key in data:
            cols[key] = transform(data[key])

    setif("title", lambda v: (str(v).strip() or "無題のレシピ"))
    setif("category", lambda v: str(v).strip())
    setif("image", lambda v: str(v).strip())
    setif("servings", lambda v: str(v).strip())
    setif("prep_time", lambda v: str(v).strip())
    setif("cook_time", lambda v: str(v).strip())
    setif("notes", lambda v: str(v).strip())
    setif("source_url", lambda v: str(v).strip())
    setif("source_name", lambda v: str(v).strip())
    setif("ingredients", lambda v: json.dumps(_norm_ingredients(v), ensure_ascii=False))
    setif("steps", lambda v: json.dumps(_norm_steps(v), ensure_ascii=False))
    setif("tags", lambda v: json.dumps(_norm_tags(v), ensure_ascii=False))
    setif("favorite", lambda v: 1 if v else 0)

    if not partial:
        # 新規作成時は欠けている項目をデフォルトで埋める
        defaults = {
            "title": "無題のレシピ",
            "category": "",
            "image": "",
            "servings": "",
            "prep_time": "",
            "cook_time": "",
            "notes": "",
            "source_url": "",
            "source_name": "",
            "ingredients": "[]",
            "steps": "[]",
            "tags": "[]",
            "favorite": 0,
        }
        for k, v in defaults.items():
            cols.setdefault(k, v)
    return cols


# --------------------------------------------------------------------------- #
# 画面
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


# --------------------------------------------------------------------------- #
# レシピ API
# --------------------------------------------------------------------------- #
@app.route("/api/recipes", methods=["GET"])
def list_recipes():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    category = (request.args.get("category") or "").strip()
    tag = (request.args.get("tag") or "").strip()
    favorite = request.args.get("favorite")
    sort = request.args.get("sort") or "updated"

    rows = db.execute("SELECT * FROM recipes").fetchall()
    recipes = [row_to_recipe(r) for r in rows]

    if q:
        ql = q.lower()

        def matches(r):
            hay = " ".join(
                [
                    r["title"],
                    r["category"],
                    r["notes"],
                    " ".join(r["tags"]),
                    " ".join(i["item"] for i in r["ingredients"]),
                    " ".join(r["steps"]),
                ]
            ).lower()
            return ql in hay

        recipes = [r for r in recipes if matches(r)]

    if category:
        recipes = [r for r in recipes if r["category"] == category]
    if tag:
        recipes = [r for r in recipes if tag in r["tags"]]
    if favorite in ("1", "true", "yes"):
        recipes = [r for r in recipes if r["favorite"]]

    if sort == "title":
        recipes.sort(key=lambda r: r["title"])
    elif sort == "created":
        recipes.sort(key=lambda r: r["created_at"], reverse=True)
    else:  # updated
        recipes.sort(key=lambda r: r["updated_at"], reverse=True)

    # 画面のフィルタ用に、全カテゴリ・全タグも返す
    all_recipes = [row_to_recipe(x) for x in rows]
    all_categories = sorted({r["category"] for r in all_recipes if r["category"]})
    all_tags = sorted({t for r in all_recipes for t in r["tags"]})

    return jsonify(
        {
            "recipes": recipes,
            "categories": all_categories,
            "tags": all_tags,
            "total": len(rows),
        }
    )


@app.route("/api/recipes/<int:recipe_id>", methods=["GET"])
def get_recipe(recipe_id):
    db = get_db()
    row = db.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if row is None:
        abort(404)
    return jsonify(row_to_recipe(row))


@app.route("/api/recipes", methods=["POST"])
def create_recipe():
    data = request.get_json(silent=True) or {}
    cols = payload_to_columns(data, partial=False)
    now = _now()
    cols["created_at"] = now
    cols["updated_at"] = now

    keys = ", ".join(cols.keys())
    placeholders = ", ".join("?" for _ in cols)
    db = get_db()
    cur = db.execute(
        f"INSERT INTO recipes ({keys}) VALUES ({placeholders})", list(cols.values())
    )
    db.commit()
    row = db.execute("SELECT * FROM recipes WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(row_to_recipe(row)), 201


@app.route("/api/recipes/<int:recipe_id>", methods=["PUT", "PATCH"])
def update_recipe(recipe_id):
    db = get_db()
    row = db.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if row is None:
        abort(404)

    data = request.get_json(silent=True) or {}
    cols = payload_to_columns(data, partial=True)
    if not cols:
        return jsonify(row_to_recipe(row))

    cols["updated_at"] = _now()
    assignments = ", ".join(f"{k} = ?" for k in cols)
    db.execute(
        f"UPDATE recipes SET {assignments} WHERE id = ?",
        list(cols.values()) + [recipe_id],
    )
    db.commit()
    row = db.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    return jsonify(row_to_recipe(row))


@app.route("/api/recipes/<int:recipe_id>", methods=["DELETE"])
def delete_recipe(recipe_id):
    db = get_db()
    row = db.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if row is None:
        abort(404)
    image = row["image"] or ""
    db.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
    db.commit()
    _maybe_remove_upload(image)  # 紐づくアップロード画像も掃除
    return jsonify({"ok": True})


def _maybe_remove_upload(image_path):
    if not image_path.startswith("/uploads/"):
        return
    name = os.path.basename(image_path)
    target = os.path.join(UPLOAD_DIR, name)
    try:
        if os.path.isfile(target):
            os.remove(target)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# 画像アップロード
# --------------------------------------------------------------------------- #
@app.route("/api/upload", methods=["POST"])
def upload_image():
    if "file" not in request.files:
        return jsonify({"error": "ファイルがありません"}), 400
    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "ファイル名が空です"}), 400

    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ALLOWED_EXT:
        return jsonify({"error": f"未対応の形式です ({ext})"}), 400

    name = f"{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}{ext}"
    f.save(os.path.join(UPLOAD_DIR, name))
    return jsonify({"image": f"/uploads/{name}"}), 201


# --------------------------------------------------------------------------- #
# URL 取り込み（schema.org/Recipe の JSON-LD を解析）
# --------------------------------------------------------------------------- #
class _JsonLdExtractor(HTMLParser):
    """<script type="application/ld+json"> の中身と <title>, og:image を拾う。"""

    def __init__(self):
        super().__init__()
        self._in_ld = False
        self._buf = []
        self.ld_blocks = []
        self._in_title = False
        self.page_title = ""
        self.og_image = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._in_ld = True
            self._buf = []
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            prop = (a.get("property") or a.get("name") or "").lower()
            if prop in ("og:image", "twitter:image") and not self.og_image:
                self.og_image = a.get("content", "")

    def handle_endtag(self, tag):
        if tag == "script" and self._in_ld:
            self._in_ld = False
            self.ld_blocks.append("".join(self._buf))
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_ld:
            self._buf.append(data)
        elif self._in_title:
            self.page_title += data


def _walk_for_recipe(node):
    """JSON-LD ツリーを辿って @type=Recipe のオブジェクトを探す。"""
    if isinstance(node, list):
        for item in node:
            found = _walk_for_recipe(item)
            if found:
                return found
    elif isinstance(node, dict):
        t = node.get("@type")
        types = t if isinstance(t, list) else [t]
        if any(str(x).lower() == "recipe" for x in types if x):
            return node
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in node:
                found = _walk_for_recipe(node[key])
                if found:
                    return found
    return None


def _as_text(value):
    if isinstance(value, str):
        return unescape(value).strip()
    if isinstance(value, dict):
        return _as_text(value.get("text") or value.get("name") or "")
    if isinstance(value, list):
        return " ".join(_as_text(v) for v in value).strip()
    return ""


def _extract_image_url(image):
    if isinstance(image, str):
        return image
    if isinstance(image, dict):
        return image.get("url", "")
    if isinstance(image, list) and image:
        return _extract_image_url(image[0])
    return ""


def _extract_instructions(instr):
    """recipeInstructions を手順テキストのリストに変換。"""
    steps = []

    def add(text):
        text = _as_text(text)
        if text:
            steps.append(text)

    if isinstance(instr, str):
        for part in re.split(r"(?:\r?\n)+", instr):
            add(part)
    elif isinstance(instr, list):
        for it in instr:
            if isinstance(it, dict):
                itype = str(it.get("@type", "")).lower()
                if itype == "howtosection":
                    steps.extend(_extract_instructions(it.get("itemListElement", [])))
                else:
                    add(it.get("text") or it.get("name") or it)
            else:
                add(it)
    elif isinstance(instr, dict):
        steps.extend(_extract_instructions(instr.get("itemListElement", [])))
    return steps


def _extract_ingredients(ing):
    out = []
    if isinstance(ing, list):
        for it in ing:
            text = _as_text(it)
            if text:
                out.append({"item": text, "amount": ""})
    elif isinstance(ing, str):
        for line in re.split(r"(?:\r?\n)+", ing):
            text = _as_text(line)
            if text:
                out.append({"item": text, "amount": ""})
    return out


def _iso_duration_to_jp(value):
    """ISO8601 duration (PT30M, PT1H20M) を「30分」「1時間20分」に。"""
    if not isinstance(value, str):
        return ""
    m = re.match(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?", value)
    if not m:
        return ""
    hours, minutes = m.group(1), m.group(2)
    parts = []
    if hours:
        parts.append(f"{int(hours)}時間")
    if minutes:
        parts.append(f"{int(minutes)}分")
    return "".join(parts)


def _recipe_from_jsonld(node, fallback_title="", fallback_image=""):
    title = _as_text(node.get("name")) or fallback_title
    image = _extract_image_url(node.get("image")) or fallback_image
    ingredients = _extract_ingredients(
        node.get("recipeIngredient") or node.get("ingredients")
    )
    steps = _extract_instructions(node.get("recipeInstructions"))

    category = node.get("recipeCategory")
    if isinstance(category, list) and category:
        category = _as_text(category[0])
    else:
        category = _as_text(category)

    keywords = node.get("keywords")
    tags = []
    if isinstance(keywords, str):
        tags = [t for t in re.split(r"[,、]", keywords) if t.strip()]
    elif isinstance(keywords, list):
        tags = [_as_text(t) for t in keywords if _as_text(t)]

    servings = node.get("recipeYield")
    if isinstance(servings, list) and servings:
        servings = _as_text(servings[0])
    else:
        servings = _as_text(servings)

    return {
        "title": title,
        "image": image,
        "category": category,
        "tags": [t.strip() for t in tags if t.strip()][:8],
        "servings": servings,
        "prep_time": _iso_duration_to_jp(node.get("prepTime")),
        "cook_time": _iso_duration_to_jp(node.get("cookTime"))
        or _iso_duration_to_jp(node.get("totalTime")),
        "ingredients": ingredients,
        "steps": steps,
        "notes": _as_text(node.get("description")),
    }


@app.route("/api/import-url", methods=["POST"])
def import_url():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"error": "URL を入力してください"}), 400
    if not re.match(r"^https?://", url):
        return jsonify({"error": "http(s):// から始まる URL を入力してください"}), 400

    try:
        req = Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (RecipeScrapbook/1.0; +https://example.invalid)",
                "Accept-Language": "ja,en;q=0.8",
            },
        )
        with urlopen(req, timeout=15) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            raw = resp.read(3_000_000)  # 最大3MBまで
        html = raw.decode(charset, errors="replace")
    except HTTPError as e:
        return jsonify({"error": f"ページの取得に失敗しました (HTTP {e.code})"}), 502
    except URLError as e:
        return jsonify({"error": f"ページに接続できませんでした ({e.reason})"}), 502
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": f"取得時にエラーが発生しました ({e})"}), 502

    parser = _JsonLdExtractor()
    try:
        parser.feed(html)
    except Exception:  # noqa: BLE001 — 壊れた HTML でも拾える範囲で続行
        pass

    recipe_node = None
    for block in parser.ld_blocks:
        try:
            parsed = json.loads(block)
        except ValueError:
            try:
                parsed = json.loads(block.strip().rstrip(";"))
            except ValueError:
                continue
        recipe_node = _walk_for_recipe(parsed)
        if recipe_node:
            break

    source_name = _domain_of(url)

    if recipe_node:
        recipe = _recipe_from_jsonld(
            recipe_node,
            fallback_title=parser.page_title.strip(),
            fallback_image=parser.og_image,
        )
        recipe["found"] = True
    else:
        # 構造化データが無いページ。最低限タイトルと写真だけ拾って下書きにする
        recipe = {
            "title": (parser.page_title or "").strip(),
            "image": parser.og_image,
            "category": "",
            "tags": [],
            "servings": "",
            "prep_time": "",
            "cook_time": "",
            "ingredients": [],
            "steps": [],
            "notes": "",
            "found": False,
        }

    recipe["source_url"] = url
    recipe["source_name"] = source_name
    return jsonify(recipe)


def _domain_of(url):
    m = re.match(r"^https?://([^/]+)", url)
    if not m:
        return ""
    host = m.group(1)
    return host[4:] if host.startswith("www.") else host


# --------------------------------------------------------------------------- #
# エクスポート / インポート（バックアップ用 JSON）
# --------------------------------------------------------------------------- #
@app.route("/api/export.json", methods=["GET"])
def export_json():
    db = get_db()
    rows = db.execute("SELECT * FROM recipes ORDER BY id").fetchall()
    payload = {
        "app": "recipe-scrapbook",
        "version": 1,
        "exported_at": _now(),
        "recipes": [row_to_recipe(r) for r in rows],
    }
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return app.response_class(
        body,
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=recipe-scrapbook.json"},
    )


@app.route("/api/import.json", methods=["POST"])
def import_json():
    data = request.get_json(silent=True) or {}
    recipes = data.get("recipes")
    if not isinstance(recipes, list):
        return jsonify({"error": "recipes 配列が見つかりません"}), 400

    db = get_db()
    now = _now()
    added = 0
    for r in recipes:
        if not isinstance(r, dict):
            continue
        cols = payload_to_columns(r, partial=False)
        cols["created_at"] = r.get("created_at") or now
        cols["updated_at"] = now
        keys = ", ".join(cols.keys())
        placeholders = ", ".join("?" for _ in cols)
        db.execute(
            f"INSERT INTO recipes ({keys}) VALUES ({placeholders})",
            list(cols.values()),
        )
        added += 1
    db.commit()
    return jsonify({"added": added})


# --------------------------------------------------------------------------- #
# 起動
# --------------------------------------------------------------------------- #
init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="127.0.0.1", port=port, debug=True)
