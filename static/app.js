/* レシピのスクラップブック — フロントエンド */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  recipes: [],
  categories: [],
  tags: [],
  total: 0,
  filter: "all", // all | favorite
  category: "",
  tag: "",
  q: "",
  sort: "updated",
  editingId: null,
  pendingImage: "", // フォームで選択中の画像パス
};

/* ----------------------------- API ----------------------------- */
async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let msg = `エラー (${res.status})`;
    try {
      const j = await res.json();
      if (j.error) msg = j.error;
    } catch (_) {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

function loadRecipes() {
  const params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.category) params.set("category", state.category);
  if (state.tag) params.set("tag", state.tag);
  if (state.filter === "favorite") params.set("favorite", "1");
  params.set("sort", state.sort);

  return api(`/api/recipes?${params.toString()}`).then((data) => {
    state.recipes = data.recipes;
    state.categories = data.categories;
    state.tags = data.tags;
    state.total = data.total;
    render();
  });
}

/* ----------------------------- 描画 ----------------------------- */
function render() {
  renderSidebar();
  renderBoard();
}

function renderSidebar() {
  $$(".filter-item").forEach((b) =>
    b.classList.toggle("is-active", b.dataset.filter === state.filter)
  );

  const catList = $("#category-list");
  if (state.categories.length === 0) {
    catList.innerHTML = `<span class="chip-empty">まだありません</span>`;
  } else {
    catList.innerHTML = state.categories
      .map(
        (c) =>
          `<button class="chip ${c === state.category ? "is-active" : ""}" data-cat="${esc(
            c
          )}">${esc(c)}</button>`
      )
      .join("");
  }

  const tagList = $("#tag-list");
  if (state.tags.length === 0) {
    tagList.innerHTML = `<span class="chip-empty">まだありません</span>`;
  } else {
    tagList.innerHTML = state.tags
      .map(
        (t) =>
          `<button class="chip ${t === state.tag ? "is-active" : ""}" data-tag="${esc(
            t
          )}">#${esc(t)}</button>`
      )
      .join("");
  }

  // フォームのカテゴリ補完候補
  $("#category-options").innerHTML = state.categories
    .map((c) => `<option value="${esc(c)}"></option>`)
    .join("");
}

function renderBoard() {
  let title = "すべてのレシピ";
  if (state.filter === "favorite") title = "⭐ お気に入り";
  if (state.category) title = state.category;
  if (state.tag) title = `#${state.tag}`;
  if (state.q) title = `「${state.q}」の検索結果`;
  $("#board-title").textContent = title;
  $("#board-count").textContent = `${state.recipes.length} / ${state.total} 件`;

  const cards = $("#cards");
  const empty = $("#empty");
  if (state.recipes.length === 0) {
    cards.innerHTML = "";
    empty.hidden = false;
    return;
  }
  empty.hidden = true;

  cards.innerHTML = state.recipes.map(cardHtml).join("");
  $$(".card", cards).forEach((el) => {
    el.addEventListener("click", () => openDetail(Number(el.dataset.id)));
  });
}

function cardHtml(r) {
  const photo = r.image
    ? `<img src="${esc(r.image)}" alt="${esc(r.title)}" loading="lazy" />`
    : `<span class="no-photo">🍳</span>`;
  const meta = [];
  if (r.servings) meta.push(`<span>👥 ${esc(r.servings)}</span>`);
  const time = r.cook_time || r.prep_time;
  if (time) meta.push(`<span>⏱ ${esc(time)}</span>`);
  const ingCount = (r.ingredients || []).length;
  if (ingCount) meta.push(`<span>🧂 ${ingCount}品</span>`);

  const tags = (r.tags || [])
    .slice(0, 3)
    .map((t) => `<span class="t">#${esc(t)}</span>`)
    .join("");

  return `
    <article class="card" data-id="${r.id}">
      ${r.favorite ? `<div class="card-fav">⭐</div>` : ""}
      ${r.category ? `<div class="card-cat">${esc(r.category)}</div>` : ""}
      <div class="card-photo">${photo}</div>
      <div class="card-body">
        <h3 class="card-title">${esc(r.title)}</h3>
        <div class="card-meta">${meta.join("")}</div>
        ${tags ? `<div class="card-tags">${tags}</div>` : ""}
      </div>
    </article>`;
}

/* ----------------------------- 詳細表示 ----------------------------- */
async function openDetail(id) {
  let r;
  try {
    r = await api(`/api/recipes/${id}`);
  } catch (e) {
    return toast(e.message);
  }
  const el = $("#card-detail");

  const hero = r.image
    ? `<img src="${esc(r.image)}" alt="${esc(r.title)}" />`
    : `<div class="no-photo">🍽</div>`;

  const meta = [];
  if (r.servings) meta.push(`<span class="pill">👥 ${esc(r.servings)}</span>`);
  if (r.prep_time) meta.push(`<span class="pill">下ごしらえ ${esc(r.prep_time)}</span>`);
  if (r.cook_time) meta.push(`<span class="pill">調理 ${esc(r.cook_time)}</span>`);
  if (r.category) meta.push(`<span class="pill">📁 ${esc(r.category)}</span>`);

  const ingredients = (r.ingredients || []).length
    ? `<div class="detail-section">
         <h3>材料</h3>
         <ul class="ing-list">${r.ingredients
           .map(
             (i) =>
               `<li><span>${esc(i.item)}</span><span class="amt">${esc(
                 i.amount || ""
               )}</span></li>`
           )
           .join("")}</ul>
       </div>`
    : "";

  const steps = (r.steps || []).length
    ? `<div class="detail-section">
         <h3>作り方</h3>
         <ol class="step-list">${r.steps
           .map((s) => `<li><div>${esc(s)}</div></li>`)
           .join("")}</ol>
       </div>`
    : "";

  const notes = r.notes
    ? `<div class="detail-section"><h3>メモ</h3><div class="detail-notes">${esc(
        r.notes
      )}</div></div>`
    : "";

  const tags = (r.tags || []).length
    ? `<div class="detail-section"><div class="detail-tags">${r.tags
        .map((t) => `<span class="t">#${esc(t)}</span>`)
        .join("")}</div></div>`
    : "";

  let source = "";
  if (r.source_url || r.source_name) {
    const label = r.source_name || r.source_url;
    source = r.source_url
      ? `<div class="detail-source">出典：<a href="${esc(
          r.source_url
        )}" target="_blank" rel="noopener">${esc(label)}</a></div>`
      : `<div class="detail-source">出典：${esc(label)}</div>`;
  }

  el.innerHTML = `
    <div class="detail-hero">
      ${hero}
      <button class="btn btn-icon detail-close" data-close>✕</button>
    </div>
    <div class="detail-body">
      <h2 class="detail-title">${esc(r.title)}</h2>
      <div class="detail-meta">${meta.join("")}</div>
      ${ingredients}
      ${steps}
      ${notes}
      ${tags}
      ${source}
    </div>
    <div class="detail-foot">
      <button class="btn btn-ghost" id="detail-fav">${
        r.favorite ? "⭐ お気に入り解除" : "☆ お気に入りに追加"
      }</button>
      <div class="spacer"></div>
      <button class="btn btn-ghost" id="detail-delete">🗑 削除</button>
      <button class="btn btn-primary" id="detail-edit">✏ 編集</button>
    </div>`;

  $("#detail-fav").addEventListener("click", async () => {
    await api(`/api/recipes/${r.id}`, {
      method: "PATCH",
      body: JSON.stringify({ favorite: !r.favorite }),
    });
    closeOverlays();
    await loadRecipes();
    toast(r.favorite ? "お気に入りを解除しました" : "お気に入りに追加しました");
  });
  $("#detail-edit").addEventListener("click", () => {
    closeOverlays();
    openForm(r);
  });
  $("#detail-delete").addEventListener("click", async () => {
    if (!confirm(`「${r.title}」を削除しますか？`)) return;
    await api(`/api/recipes/${r.id}`, { method: "DELETE" });
    closeOverlays();
    await loadRecipes();
    toast("カードを削除しました");
  });

  show("#detail-overlay");
}

/* ----------------------------- フォーム ----------------------------- */
function blankRecipe() {
  return {
    id: null,
    title: "",
    category: "",
    image: "",
    servings: "",
    prep_time: "",
    cook_time: "",
    ingredients: [],
    steps: [],
    tags: [],
    notes: "",
    source_url: "",
    source_name: "",
    favorite: false,
  };
}

function openForm(recipe) {
  const r = recipe || blankRecipe();
  state.editingId = r.id;
  state.pendingImage = r.image || "";

  $("#form-title").textContent = r.id ? "レシピカードを編集" : "新しいレシピカード";
  $("#f-title").value = r.title || "";
  $("#f-category").value = r.category || "";
  $("#f-servings").value = r.servings || "";
  $("#f-prep").value = r.prep_time || "";
  $("#f-cook").value = r.cook_time || "";
  $("#f-tags").value = (r.tags || []).join(", ");
  $("#f-notes").value = r.notes || "";
  $("#f-source-name").value = r.source_name || "";
  $("#f-source-url").value = r.source_url || "";
  $("#f-favorite").checked = !!r.favorite;

  setPhoto(r.image || "");

  renderIngredientRows(r.ingredients && r.ingredients.length ? r.ingredients : [{ item: "", amount: "" }]);
  renderStepRows(r.steps && r.steps.length ? r.steps : [""]);

  show("#form-overlay");
  $("#f-title").focus();
}

function setPhoto(path) {
  state.pendingImage = path || "";
  const img = $("#photo-preview");
  const ph = $("#photo-placeholder");
  if (path) {
    img.src = path;
    img.hidden = false;
    ph.hidden = true;
  } else {
    img.hidden = true;
    img.removeAttribute("src");
    ph.hidden = false;
  }
}

function renderIngredientRows(items) {
  const wrap = $("#ingredient-rows");
  wrap.innerHTML = "";
  items.forEach((it) => wrap.appendChild(ingredientRow(it.item, it.amount)));
}

function ingredientRow(item = "", amount = "") {
  const row = document.createElement("div");
  row.className = "ing-row";
  row.innerHTML = `
    <input type="text" class="ing-item" placeholder="材料名" value="${escAttr(item)}" />
    <input type="text" class="ing-amount" placeholder="分量" value="${escAttr(amount)}" />
    <button type="button" class="row-del" title="削除">✕</button>`;
  row.querySelector(".row-del").addEventListener("click", () => row.remove());
  return row;
}

function renderStepRows(steps) {
  const wrap = $("#step-rows");
  wrap.innerHTML = "";
  steps.forEach((s) => wrap.appendChild(stepRow(s)));
  renumberSteps();
}

function stepRow(text = "") {
  const row = document.createElement("div");
  row.className = "step-row";
  row.innerHTML = `
    <div class="num"></div>
    <textarea class="step-text" rows="1" placeholder="手順を入力">${escText(text)}</textarea>
    <button type="button" class="row-del" title="削除">✕</button>`;
  row.querySelector(".row-del").addEventListener("click", () => {
    row.remove();
    renumberSteps();
  });
  return row;
}

function renumberSteps() {
  $$("#step-rows .step-row .num").forEach((n, i) => (n.textContent = i + 1));
}

function collectForm() {
  const ingredients = $$("#ingredient-rows .ing-row").map((row) => ({
    item: row.querySelector(".ing-item").value.trim(),
    amount: row.querySelector(".ing-amount").value.trim(),
  }));
  const steps = $$("#step-rows .step-text").map((t) => t.value.trim());

  return {
    title: $("#f-title").value.trim(),
    category: $("#f-category").value.trim(),
    image: state.pendingImage,
    servings: $("#f-servings").value.trim(),
    prep_time: $("#f-prep").value.trim(),
    cook_time: $("#f-cook").value.trim(),
    ingredients,
    steps,
    tags: $("#f-tags").value,
    notes: $("#f-notes").value.trim(),
    source_name: $("#f-source-name").value.trim(),
    source_url: $("#f-source-url").value.trim(),
    favorite: $("#f-favorite").checked,
  };
}

async function submitForm(e) {
  e.preventDefault();
  const payload = collectForm();
  if (!payload.title) payload.title = "無題のレシピ";

  try {
    if (state.editingId) {
      await api(`/api/recipes/${state.editingId}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      toast("カードを更新しました");
    } else {
      await api("/api/recipes", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      toast("カードを保存しました");
    }
    closeOverlays();
    await loadRecipes();
  } catch (err) {
    toast(err.message);
  }
}

/* ----------------------------- 写真アップロード ----------------------------- */
async function uploadFile(file) {
  if (!file || !file.type.startsWith("image/")) {
    return toast("画像ファイルを選んでください");
  }
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/upload", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "アップロードに失敗しました");
    setPhoto(data.image);
  } catch (e) {
    toast(e.message);
  }
}

/* ----------------------------- URL 取り込み ----------------------------- */
async function fetchFromUrl() {
  const url = $("#url-input").value.trim();
  const status = $("#url-status");
  if (!url) {
    status.className = "url-status error";
    status.textContent = "URL を入力してください";
    return;
  }
  status.className = "url-status loading";
  status.textContent = "読み取り中… しばらくお待ちください";

  try {
    const data = await api("/api/import-url", {
      method: "POST",
      body: JSON.stringify({ url }),
    });
    hide("#url-overlay");
    // 取り込んだ内容をフォームに展開（保存は確認後）
    openForm({
      id: null,
      title: data.title || "",
      category: data.category || "",
      image: data.image || "",
      servings: data.servings || "",
      prep_time: data.prep_time || "",
      cook_time: data.cook_time || "",
      ingredients: data.ingredients || [],
      steps: data.steps || [],
      tags: data.tags || [],
      notes: data.notes || "",
      source_name: data.source_name || "",
      source_url: data.source_url || "",
      favorite: false,
    });
    if (data.found) {
      toast("レシピを読み取りました。内容を確認して保存してください");
    } else {
      toast("構造化データが見つかりませんでした。タイトルと写真だけ取り込みました");
    }
  } catch (e) {
    status.className = "url-status error";
    status.textContent = e.message;
  }
}

/* ----------------------------- バックアップ取り込み ----------------------------- */
async function importJsonFile(file) {
  try {
    const text = await file.text();
    const data = JSON.parse(text);
    const res = await api("/api/import.json", {
      method: "POST",
      body: JSON.stringify(data),
    });
    await loadRecipes();
    toast(`${res.added} 件のレシピを取り込みました`);
  } catch (e) {
    toast("取り込みに失敗しました：" + e.message);
  }
}

/* ----------------------------- オーバーレイ制御 ----------------------------- */
function show(sel) {
  $(sel).hidden = false;
}
function hide(sel) {
  $(sel).hidden = true;
}
function closeOverlays() {
  $$(".overlay").forEach((o) => (o.hidden = true));
}

/* ----------------------------- ユーティリティ ----------------------------- */
function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}
function escAttr(s) {
  return esc(s).replace(/"/g, "&quot;");
}
function escText(s) {
  return esc(s);
}

let toastTimer = null;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 3000);
}

/* ----------------------------- イベント配線 ----------------------------- */
function wire() {
  // トップバー
  $("#btn-new").addEventListener("click", () => openForm(null));
  $("#btn-photo").addEventListener("click", () => {
    openForm(null);
    $("#photo-input").click();
  });
  $("#btn-import-url").addEventListener("click", () => {
    $("#url-input").value = "";
    $("#url-status").textContent = "";
    show("#url-overlay");
    $("#url-input").focus();
  });

  // メニュー
  $("#btn-menu").addEventListener("click", (e) => {
    e.stopPropagation();
    $("#menu-list").hidden = !$("#menu-list").hidden;
  });
  document.addEventListener("click", () => ($("#menu-list").hidden = true));
  $("#menu-list").addEventListener("click", (e) => e.stopPropagation());
  $("#btn-import-json").addEventListener("click", () => $("#json-import-input").click());
  $("#json-import-input").addEventListener("change", (e) => {
    if (e.target.files[0]) importJsonFile(e.target.files[0]);
    e.target.value = "";
  });

  // サイドバー：フィルタ
  $$(".filter-item").forEach((b) =>
    b.addEventListener("click", () => {
      state.filter = b.dataset.filter;
      state.category = "";
      state.tag = "";
      loadRecipes();
    })
  );
  $("#category-list").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-cat]");
    if (!chip) return;
    state.category = chip.dataset.cat === state.category ? "" : chip.dataset.cat;
    state.tag = "";
    state.filter = "all";
    loadRecipes();
  });
  $("#tag-list").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-tag]");
    if (!chip) return;
    state.tag = chip.dataset.tag === state.tag ? "" : chip.dataset.tag;
    state.category = "";
    state.filter = "all";
    loadRecipes();
  });

  // 検索
  let searchTimer = null;
  $("#search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.q = e.target.value.trim();
      loadRecipes();
    }, 250);
  });
  $("#sort").addEventListener("change", (e) => {
    state.sort = e.target.value;
    loadRecipes();
  });

  // フォーム
  $("#recipe-form").addEventListener("submit", submitForm);
  $("#add-ingredient").addEventListener("click", () =>
    $("#ingredient-rows").appendChild(ingredientRow())
  );
  $("#add-step").addEventListener("click", () => {
    $("#step-rows").appendChild(stepRow());
    renumberSteps();
  });

  // 写真欄
  const frame = $("#photo-frame");
  frame.addEventListener("click", () => $("#photo-input").click());
  $("#photo-pick").addEventListener("click", () => $("#photo-input").click());
  $("#photo-clear").addEventListener("click", () => setPhoto(""));
  $("#photo-input").addEventListener("change", (e) => {
    if (e.target.files[0]) uploadFile(e.target.files[0]);
    e.target.value = "";
  });
  ["dragenter", "dragover"].forEach((ev) =>
    frame.addEventListener(ev, (e) => {
      e.preventDefault();
      frame.classList.add("dragover");
    })
  );
  ["dragleave", "drop"].forEach((ev) =>
    frame.addEventListener(ev, (e) => {
      e.preventDefault();
      frame.classList.remove("dragover");
    })
  );
  frame.addEventListener("drop", (e) => {
    const file = e.dataTransfer.files[0];
    if (file) uploadFile(file);
  });

  // URL 取り込みダイアログ
  $("#url-fetch").addEventListener("click", fetchFromUrl);
  $("#url-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      fetchFromUrl();
    }
  });

  // オーバーレイの閉じる操作
  $$(".overlay").forEach((o) => {
    o.addEventListener("click", (e) => {
      if (e.target === o || e.target.closest("[data-close]")) closeOverlays();
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeOverlays();
  });
}

/* ----------------------------- 起動 ----------------------------- */
wire();
loadRecipes().catch((e) => toast(e.message));
