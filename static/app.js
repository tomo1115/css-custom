/* ガントチャート フロントエンド */
"use strict";

const SCALE = { day: 32, week: 14, month: 6 };
const ROW_H = 34;
const BAR_H = 20;
const DOW = ["日", "月", "火", "水", "木", "金", "土"];

const state = {
  projectId: null,
  projects: [],
  tasks: [],
  holidays: {},
  scale: "day",
  dayWidth: SCALE.day,
  rangeStart: null, // Date
  rangeEnd: null,
  flat: [],         // 表示順に並べたタスク（depth付き）
  byId: {},
  selectedId: null,
  editingId: null,
};

/* ------------------------- 日付ユーティリティ ------------------------- */
const fmt = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const parse = (s) => { if (!s) return null; const [y, m, d] = s.slice(0, 10).split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const dayDiff = (a, b) => Math.round((a - b) / 86400000);
const isWeekend = (d) => d.getDay() === 0 || d.getDay() === 6;
const toShort = (s) => (s ? s.slice(5).replace("-", "/") : "");

/* ------------------------- API ------------------------- */
const api = {
  async get(url) { const r = await fetch(url); return r.json(); },
  async send(method, url, body) {
    const r = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    return r.json();
  },
};

function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), 1800);
}

/* ------------------------- 初期化 ------------------------- */
async function boot() {
  bindToolbar();
  bindModal();
  bindSplitter();
  bindScrollSync();
  state.projects = await api.get("/api/projects");
  if (state.projects.length === 0) {
    const p = await api.send("POST", "/api/projects", { name: "新規プロジェクト" });
    state.projects = [p];
  }
  fillProjectSelect();
  state.projectId = state.projects[0].id;
  await loadProject();
}

function fillProjectSelect() {
  const sel = document.getElementById("projectSelect");
  sel.innerHTML = "";
  for (const p of state.projects) {
    const o = document.createElement("option");
    o.value = p.id; o.textContent = p.name;
    sel.appendChild(o);
  }
  if (state.projectId) sel.value = state.projectId;
}

async function loadProject() {
  state.tasks = await api.get(`/api/projects/${state.projectId}/tasks`);
  computeRange();
  state.holidays = await api.get(
    `/api/holidays?project_id=${state.projectId}&start=${fmt(state.rangeStart)}&end=${fmt(state.rangeEnd)}`
  );
  render();
}

/* ------------------------- ツリー構築 ------------------------- */
function buildTree() {
  state.byId = {};
  for (const t of state.tasks) { t.children = []; state.byId[t.id] = t; }
  const roots = [];
  for (const t of state.tasks) {
    if (t.parent_id && state.byId[t.parent_id]) state.byId[t.parent_id].children.push(t);
    else roots.push(t);
  }
  const sortRec = (arr) => { arr.sort((a, b) => a.sort_order - b.sort_order || a.id - b.id); arr.forEach((c) => sortRec(c.children)); };
  sortRec(roots);

  const flat = [];
  const walk = (arr, depth) => {
    for (const t of arr) {
      t.depth = depth;
      t.hasChildren = t.children.length > 0;
      flat.push(t);
      if (t.hasChildren && !t.collapsed) walk(t.children, depth + 1);
    }
  };
  walk(roots, 0);
  state.flat = flat;
}

// 親（サマリー）タスクの期間と進捗を子から算出
function rollup(t) {
  if (!t.hasChildren) {
    return { start: parse(t.start_date), end: parse(t.end_date), prog: t.progress, dur: leafDuration(t) };
  }
  let start = null, end = null, totDur = 0, totProg = 0;
  for (const c of t.children) {
    const r = rollup(c);
    if (r.start && (!start || r.start < start)) start = r.start;
    if (r.end && (!end || r.end > end)) end = r.end;
    totDur += r.dur;
    totProg += r.prog * r.dur;
  }
  return { start, end, prog: totDur ? Math.round(totProg / totDur) : 0, dur: totDur };
}
function leafDuration(t) {
  const s = parse(t.start_date), e = parse(t.end_date);
  if (!s || !e) return 1;
  return Math.max(1, dayDiff(e, s) + 1);
}

/* ------------------------- 期間計算 ------------------------- */
function computeRange() {
  let min = null, max = null;
  for (const t of state.tasks) {
    const s = parse(t.start_date), e = parse(t.end_date);
    if (s && (!min || s < min)) min = s;
    if (e && (!max || e > max)) max = e;
  }
  const today = new Date(); today.setHours(0, 0, 0, 0);
  if (!min) min = today;
  if (!max) max = addDays(today, 30);
  if (today < min) min = today;
  if (today > max) max = today;
  state.rangeStart = addDays(min, -7);
  state.rangeEnd = addDays(max, 14);
}

/* ------------------------- 描画 ------------------------- */
function render() {
  buildTree();
  state.dayWidth = SCALE[state.scale];
  document.documentElement.style.setProperty("--day-w", state.dayWidth + "px");
  renderGrid();
  renderTimeline();
  renderBars();
  renderToday();
  positionAfterLayout();
}

function ensureInner(host, cls) {
  let inner = host.querySelector("." + cls);
  if (!inner) { inner = document.createElement("div"); inner.className = cls; host.appendChild(inner); }
  return inner;
}

function renderGrid() {
  const body = document.getElementById("gridBody");
  const rows = ensureInner(body, "grid-rows");
  rows.innerHTML = "";
  for (const t of state.flat) {
    const r = rollup(t);
    const row = document.createElement("div");
    row.className = "grid-row" + (t.id === state.selectedId ? " selected" : "");
    row.dataset.id = t.id;
    row.draggable = true;

    const indent = "&nbsp;".repeat(t.depth * 2);
    const twisty = t.hasChildren
      ? `<span class="twisty" data-twisty="${t.id}">${t.collapsed ? "▶" : "▼"}</span>`
      : `<span class="twisty"></span>`;
    const msIco = t.is_milestone ? `<span class="ms-ico">◆</span>` : "";
    row.innerHTML = `
      <div class="cell cell-name">${indent}${twisty}${msIco}<span class="drag-handle">⋮⋮</span>${escapeHtml(t.name)}</div>
      <div class="cell cell-assignee">${escapeHtml(t.assignee || "")}</div>
      <div class="cell cell-start">${toShort(t.is_milestone ? t.start_date : (r.start && fmt(r.start)))}</div>
      <div class="cell cell-end">${t.is_milestone ? "" : toShort(r.end && fmt(r.end))}</div>
      <div class="cell cell-prog">${t.is_milestone ? "" : r.prog + "%"}</div>`;
    rows.appendChild(row);
  }
  bindGridEvents(rows);
}

function renderTimeline() {
  const head = document.getElementById("chartHeader");
  const inner = ensureInner(head, "tl-inner");
  inner.innerHTML = "";
  const total = dayDiff(state.rangeEnd, state.rangeStart) + 1;
  const dw = state.dayWidth;

  // 月行
  const months = document.createElement("div");
  months.className = "tl-months";
  let i = 0;
  while (i < total) {
    const d = addDays(state.rangeStart, i);
    let span = 0;
    while (i + span < total && addDays(state.rangeStart, i + span).getMonth() === d.getMonth()) span++;
    const m = document.createElement("div");
    m.className = "tl-month";
    m.style.width = span * dw + "px";
    m.textContent = `${d.getFullYear()}年${d.getMonth() + 1}月`;
    months.appendChild(m);
    i += span;
  }
  inner.appendChild(months);

  // 日行
  const days = document.createElement("div");
  days.className = "tl-days";
  for (let k = 0; k < total; k++) {
    const d = addDays(state.rangeStart, k);
    const hol = state.holidays[fmt(d)];
    const cell = document.createElement("div");
    cell.className = "tl-day" + (hol ? " holiday" : isWeekend(d) ? " weekend" : "");
    cell.title = hol || "";
    if (state.scale === "month") {
      cell.innerHTML = d.getDate() === 1 || d.getDate() % 10 === 0 ? `<span>${d.getDate()}</span>` : "";
    } else if (state.scale === "week") {
      cell.innerHTML = `<span>${d.getDate()}</span>`;
    } else {
      cell.innerHTML = `<span>${d.getDate()}</span><span class="dow">${DOW[d.getDay()]}</span>`;
    }
    days.appendChild(cell);
  }
  inner.appendChild(days);
  inner.style.width = total * dw + "px";
}

function renderBars() {
  const layer = document.getElementById("barLayer");
  layer.innerHTML = "";
  const total = dayDiff(state.rangeEnd, state.rangeStart) + 1;
  const dw = state.dayWidth;
  layer.style.width = total * dw + "px";
  layer.style.height = state.flat.length * ROW_H + "px";

  // 縦の日付グリッド（土日祝の塗り）
  for (let k = 0; k < total; k++) {
    const d = addDays(state.rangeStart, k);
    const hol = state.holidays[fmt(d)];
    if (hol || isWeekend(d)) {
      const col = document.createElement("div");
      col.className = "day-col " + (hol ? "grid-col-holiday" : "grid-col-weekend");
      col.style.left = k * dw + "px";
      col.style.width = dw + "px";
      layer.appendChild(col);
    }
  }

  // 行の背景 & バー
  state.flat.forEach((t, idx) => {
    const rowBg = document.createElement("div");
    rowBg.className = "chart-grid-row" + (t.id === state.selectedId ? " selected" : "");
    rowBg.style.top = idx * ROW_H + "px";
    layer.appendChild(rowBg);

    const r = rollup(t);
    const top = idx * ROW_H + (ROW_H - BAR_H) / 2;

    if (t.is_milestone) {
      const s = parse(t.start_date);
      if (!s) return;
      const x = dayDiff(s, state.rangeStart) * dw + dw / 2 - 8;
      const ms = document.createElement("div");
      ms.className = "milestone";
      ms.style.left = x + "px";
      ms.style.top = idx * ROW_H + (ROW_H - 16) / 2 + "px";
      ms.dataset.id = t.id;
      ms.title = `${t.name} (${toShort(t.start_date)})`;
      layer.appendChild(ms);
      return;
    }

    if (!r.start || !r.end) return;
    const x = dayDiff(r.start, state.rangeStart) * dw;
    const w = (dayDiff(r.end, r.start) + 1) * dw;
    const bar = document.createElement("div");
    bar.className = "bar" + (t.hasChildren ? " summary" : "");
    bar.style.left = x + "px";
    bar.style.width = Math.max(4, w) + "px";
    bar.style.top = (t.hasChildren ? idx * ROW_H + (ROW_H - 12) / 2 : top) + "px";
    bar.style.background = t.color;
    bar.dataset.id = t.id;
    bar.title = `${t.name}\n${toShort(fmt(r.start))} 〜 ${toShort(fmt(r.end))} / ${r.prog}%`;
    if (!t.hasChildren) {
      bar.innerHTML =
        `<div class="fill" style="width:${r.prog}%"></div>` +
        `<span class="bar-label">${escapeHtml(t.name)} ${r.prog}%</span>` +
        `<div class="resize left"></div><div class="resize right"></div>`;
    }
    layer.appendChild(bar);
  });

  bindBarEvents(layer);
}

function renderToday() {
  const line = document.getElementById("todayLine");
  const today = new Date(); today.setHours(0, 0, 0, 0);
  if (today < state.rangeStart || today > state.rangeEnd) { line.style.display = "none"; return; }
  line.style.display = "block";
  line.style.left = (dayDiff(today, state.rangeStart) * state.dayWidth + state.dayWidth / 2) + "px";
  line.style.height = state.flat.length * ROW_H + "px";
}

// 依存（先行→後続）の矢印
function positionAfterLayout() {
  const svg = document.getElementById("depLayer");
  svg.innerHTML = "";
  const dw = state.dayWidth;
  const idxOf = {};
  state.flat.forEach((t, i) => (idxOf[t.id] = i));
  svg.style.height = state.flat.length * ROW_H + "px";
  const total = dayDiff(state.rangeEnd, state.rangeStart) + 1;
  svg.style.width = total * dw + "px";

  for (const t of state.flat) {
    if (!t.predecessor_id || idxOf[t.predecessor_id] === undefined) continue;
    const pre = state.byId[t.predecessor_id];
    const rp = rollup(pre), rt = rollup(t);
    if (!rp.end || !rt.start) continue;
    const x1 = (dayDiff(rp.end, state.rangeStart) + 1) * dw;
    const y1 = idxOf[pre.id] * ROW_H + ROW_H / 2;
    const x2 = dayDiff(rt.start, state.rangeStart) * dw;
    const y2 = idxOf[t.id] * ROW_H + ROW_H / 2;
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
    const midX = Math.max(x1 + 10, x2 - 10);
    p.setAttribute("d", `M${x1},${y1} H${midX} V${y2} H${x2}`);
    p.setAttribute("marker-end", "url(#arrow)");
    svg.appendChild(p);
  }
  if (!svg.querySelector("defs")) {
    const defs = document.createElementNS("http://www.w3.org/2000/svg", "defs");
    defs.innerHTML =
      `<marker id="arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
         <path d="M0,0 L6,3 L0,6 Z" fill="#94a3b8" stroke="none"/></marker>`;
    svg.appendChild(defs);
  }
}

/* ------------------------- バーのドラッグ（移動・リサイズ） ------------------------- */
function bindBarEvents(layer) {
  layer.querySelectorAll(".bar:not(.summary), .milestone").forEach((el) => {
    el.addEventListener("mousedown", (e) => startBarDrag(e, el));
    el.addEventListener("dblclick", () => openModal(Number(el.dataset.id)));
  });
}

function startBarDrag(e, el) {
  e.preventDefault();
  const id = Number(el.dataset.id);
  const t = state.byId[id];
  const dw = state.dayWidth;
  const isMs = el.classList.contains("milestone");
  const mode = e.target.classList.contains("resize")
    ? (e.target.classList.contains("left") ? "resize-l" : "resize-r")
    : "move";
  const startX = e.clientX;
  const origStart = parse(t.start_date);
  const origEnd = parse(t.end_date);
  let deltaDays = 0;

  const onMove = (ev) => {
    deltaDays = Math.round((ev.clientX - startX) / dw);
    let ns = origStart, ne = origEnd;
    if (mode === "move") { ns = addDays(origStart, deltaDays); ne = isMs ? ns : addDays(origEnd, deltaDays); }
    else if (mode === "resize-l") { ns = addDays(origStart, deltaDays); if (ns > origEnd) ns = origEnd; }
    else { ne = addDays(origEnd, deltaDays); if (ne < origStart) ne = origStart; }
    // 仮表示
    if (isMs) {
      el.style.left = dayDiff(ns, state.rangeStart) * dw + dw / 2 - 8 + "px";
    } else {
      el.style.left = dayDiff(ns, state.rangeStart) * dw + "px";
      el.style.width = Math.max(4, (dayDiff(ne, ns) + 1) * dw) + "px";
    }
    t._tmpStart = ns; t._tmpEnd = ne;
  };

  const onUp = async () => {
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    if (t._tmpStart) {
      t.start_date = fmt(t._tmpStart);
      t.end_date = fmt(isMs ? t._tmpStart : t._tmpEnd);
      delete t._tmpStart; delete t._tmpEnd;
      await api.send("PUT", `/api/tasks/${id}`, { start_date: t.start_date, end_date: t.end_date });
      await loadProject();
    }
  };
  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
}

/* ------------------------- グリッドの操作（選択・並び替え・折りたたみ） ------------------------- */
function bindGridEvents(rows) {
  rows.querySelectorAll(".grid-row").forEach((row) => {
    const id = Number(row.dataset.id);
    row.addEventListener("click", (e) => {
      if (e.target.dataset.twisty) { toggleCollapse(Number(e.target.dataset.twisty)); return; }
      selectTask(id);
    });
    row.addEventListener("dblclick", () => openModal(id));

    row.addEventListener("dragstart", (e) => {
      row.classList.add("dragging");
      e.dataTransfer.setData("text/plain", id);
    });
    row.addEventListener("dragend", () => row.classList.remove("dragging"));
    row.addEventListener("dragover", (e) => { e.preventDefault(); row.classList.add("drop-target"); });
    row.addEventListener("dragleave", () => row.classList.remove("drop-target"));
    row.addEventListener("drop", (e) => {
      e.preventDefault();
      row.classList.remove("drop-target");
      const dragId = Number(e.dataTransfer.getData("text/plain"));
      if (dragId !== id) reorder(dragId, id);
    });
  });
}

function selectTask(id) {
  state.selectedId = id;
  document.querySelectorAll(".grid-row").forEach((r) =>
    r.classList.toggle("selected", Number(r.dataset.id) === id));
  document.querySelectorAll(".chart-grid-row").forEach((r) => r.classList.remove("selected"));
  const idx = state.flat.findIndex((t) => t.id === id);
  const rows = document.querySelectorAll(".chart-grid-row");
  if (rows[idx]) rows[idx].classList.add("selected");
}

async function toggleCollapse(id) {
  const t = state.byId[id];
  t.collapsed = !t.collapsed;
  await api.send("PUT", `/api/tasks/${id}`, { collapsed: t.collapsed });
  render();
}

// ドロップ先の直後に移動（同じ親レベルへ）
async function reorder(dragId, targetId) {
  const target = state.byId[targetId];
  const drag = state.byId[dragId];
  drag.parent_id = target.parent_id;
  // sort_order を振り直す：対象の直後
  const siblings = state.flat.filter((t) => t.parent_id === target.parent_id && t.id !== dragId);
  const items = [];
  let order = 0;
  for (const s of siblings) {
    order++; items.push({ id: s.id, sort_order: order, parent_id: s.parent_id });
    if (s.id === targetId) { order++; items.push({ id: dragId, sort_order: order, parent_id: target.parent_id }); }
  }
  await api.send("POST", "/api/tasks/reorder", { items });
  await loadProject();
}

async function indentTask() {
  if (!state.selectedId) return toast("タスクを選択してください");
  const idx = state.flat.findIndex((t) => t.id === state.selectedId);
  if (idx <= 0) return;
  // 直前の同階層以上のタスクを親にする
  const cur = state.flat[idx];
  for (let i = idx - 1; i >= 0; i--) {
    if (state.flat[i].depth === cur.depth) {
      await api.send("PUT", `/api/tasks/${cur.id}`, { parent_id: state.flat[i].id });
      await loadProject();
      return;
    }
  }
}

async function outdentTask() {
  if (!state.selectedId) return toast("タスクを選択してください");
  const cur = state.byId[state.selectedId];
  if (!cur.parent_id) return;
  const parent = state.byId[cur.parent_id];
  await api.send("PUT", `/api/tasks/${cur.id}`, { parent_id: parent.parent_id });
  await loadProject();
}

/* ------------------------- タスク追加 ------------------------- */
async function addTask(isMilestone) {
  const today = fmt(new Date());
  const body = {
    name: isMilestone ? "新しいマイルストーン" : "新しいタスク",
    start_date: today, end_date: today,
    is_milestone: isMilestone, progress: 0,
    color: isMilestone ? "#9b59b6" : "#4f86c6",
  };
  const t = await api.send("POST", `/api/projects/${state.projectId}/tasks`, body);
  await loadProject();
  selectTask(t.id);
  openModal(t.id);
}

/* ------------------------- モーダル ------------------------- */
function openModal(id) {
  const t = state.byId[id];
  if (!t) return;
  state.editingId = id;
  document.getElementById("f_name").value = t.name;
  document.getElementById("f_assignee").value = t.assignee || "";
  document.getElementById("f_start").value = t.start_date || "";
  document.getElementById("f_end").value = t.end_date || "";
  document.getElementById("f_progress").value = t.progress;
  document.getElementById("f_prog_val").textContent = t.progress;
  document.getElementById("f_color").value = t.color || "#4f86c6";
  document.getElementById("f_milestone").checked = t.is_milestone;
  document.getElementById("f_notes").value = t.notes || "";

  const pre = document.getElementById("f_predecessor");
  pre.innerHTML = '<option value="">なし</option>';
  for (const o of state.tasks) {
    if (o.id === id) continue;
    const opt = document.createElement("option");
    opt.value = o.id; opt.textContent = o.name;
    if (o.id === t.predecessor_id) opt.selected = true;
    pre.appendChild(opt);
  }
  document.getElementById("modal").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modal").classList.add("hidden");
  state.editingId = null;
}

async function saveModal() {
  const id = state.editingId;
  const body = {
    name: document.getElementById("f_name").value,
    assignee: document.getElementById("f_assignee").value,
    start_date: document.getElementById("f_start").value,
    end_date: document.getElementById("f_end").value,
    progress: Number(document.getElementById("f_progress").value),
    color: document.getElementById("f_color").value,
    is_milestone: document.getElementById("f_milestone").checked,
    notes: document.getElementById("f_notes").value,
    predecessor_id: document.getElementById("f_predecessor").value || null,
  };
  await api.send("PUT", `/api/tasks/${id}`, body);
  closeModal();
  await loadProject();
}

async function deleteFromModal() {
  if (!confirm("このタスクを削除しますか？（子タスクも削除されます）")) return;
  await api.send("DELETE", `/api/tasks/${state.editingId}`);
  closeModal();
  state.selectedId = null;
  await loadProject();
}

function bindModal() {
  document.getElementById("modalSave").onclick = saveModal;
  document.getElementById("modalCancel").onclick = closeModal;
  document.getElementById("modalDelete").onclick = deleteFromModal;
  document.getElementById("f_progress").oninput = (e) =>
    (document.getElementById("f_prog_val").textContent = e.target.value);
  document.getElementById("modal").addEventListener("click", (e) => {
    if (e.target.id === "modal") closeModal();
  });
}

/* ------------------------- ツールバー ------------------------- */
function bindToolbar() {
  document.getElementById("projectSelect").onchange = async (e) => {
    state.projectId = Number(e.target.value);
    state.selectedId = null;
    await loadProject();
  };
  document.getElementById("newProjectBtn").onclick = async () => {
    const name = prompt("プロジェクト名", "新規プロジェクト");
    if (name === null) return;
    const p = await api.send("POST", "/api/projects", { name });
    state.projects.push(p);
    state.projectId = p.id;
    fillProjectSelect();
    await loadProject();
  };
  document.getElementById("renameProjectBtn").onclick = async () => {
    const cur = state.projects.find((p) => p.id === state.projectId);
    const name = prompt("新しいプロジェクト名", cur ? cur.name : "");
    if (!name) return;
    await api.send("PUT", `/api/projects/${state.projectId}`, { name });
    cur.name = name;
    fillProjectSelect();
  };
  document.getElementById("deleteProjectBtn").onclick = async () => {
    if (state.projects.length <= 1) return toast("最後のプロジェクトは削除できません");
    if (!confirm("このプロジェクトを削除しますか？")) return;
    await api.send("DELETE", `/api/projects/${state.projectId}`);
    state.projects = state.projects.filter((p) => p.id !== state.projectId);
    state.projectId = state.projects[0].id;
    fillProjectSelect();
    await loadProject();
  };

  document.getElementById("addTaskBtn").onclick = () => addTask(false);
  document.getElementById("addMilestoneBtn").onclick = () => addTask(true);
  document.getElementById("indentBtn").onclick = indentTask;
  document.getElementById("outdentBtn").onclick = outdentTask;

  document.getElementById("scaleSelect").onchange = (e) => {
    state.scale = e.target.value;
    render();
  };
  document.getElementById("todayBtn").onclick = () => {
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const x = dayDiff(today, state.rangeStart) * state.dayWidth;
    document.getElementById("chartBody").scrollLeft = x - 200;
  };

  document.getElementById("exportCsvBtn").onclick = () =>
    (window.location = `/api/projects/${state.projectId}/export.csv`);
  document.getElementById("exportJsonBtn").onclick = async () => {
    const data = await api.get(`/api/projects/${state.projectId}/export.json`);
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `gantt_${state.projectId}.json`;
    a.click();
  };
  document.getElementById("importBtn").onclick = () =>
    document.getElementById("importFile").click();
  document.getElementById("importFile").onchange = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const text = await file.text();
    const data = JSON.parse(text);
    const res = await api.send("POST", "/api/projects/import", data);
    state.projects = await api.get("/api/projects");
    state.projectId = res.id;
    fillProjectSelect();
    await loadProject();
    toast("インポートしました");
    e.target.value = "";
  };
}

/* ------------------------- スプリッター ------------------------- */
function bindSplitter() {
  const sp = document.getElementById("splitter");
  sp.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = parseInt(getComputedStyle(document.documentElement).getPropertyValue("--grid-w"));
    const onMove = (ev) => {
      const w = Math.max(240, Math.min(900, startW + (ev.clientX - startX)));
      document.documentElement.style.setProperty("--grid-w", w + "px");
    };
    const onUp = () => {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
    };
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}

/* ------------------------- スクロール同期 ------------------------- */
function bindScrollSync() {
  const chartBody = document.getElementById("chartBody");
  const header = document.getElementById("chartHeader");
  const gridBody = document.getElementById("gridBody");
  chartBody.addEventListener("scroll", () => {
    const inner = header.querySelector(".tl-inner");
    if (inner) inner.style.transform = `translateX(${-chartBody.scrollLeft}px)`;
    const rows = gridBody.querySelector(".grid-rows");
    if (rows) rows.style.transform = `translateY(${-chartBody.scrollTop}px)`;
  });
}

/* ------------------------- ユーティリティ ------------------------- */
function escapeHtml(s) {
  return String(s || "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

document.addEventListener("DOMContentLoaded", boot);
