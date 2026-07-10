/* 検査結果・ログ管理ツール フロントエンド */
"use strict";

const state = {
  tab: "dashboard",
  profiles: [],
  selectedDeviceId: null,
  editingProfileId: null,
};

/* ------------------------- API ------------------------- */
const api = {
  async get(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
    return r.json();
  },
  async send(method, url, body) {
    const r = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
    return r.json();
  },
};

function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), 2400);
}

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function resultBadge(v) {
  if (v === "OK") return '<span class="result-ok">OK</span>';
  if (v === "NG") return '<span class="result-ng">NG</span>';
  return "-";
}

/* ------------------------- タブ切替 ------------------------- */
function bindTabs() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
}

async function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  if (tab === "dashboard") await loadDashboard();
  else if (tab === "devices") await loadDevices();
  else if (tab === "alerts") await loadAlerts();
  else if (tab === "import") await loadImportTab();
  else if (tab === "logs") await loadLogs();
}

/* ------------------------- ダッシュボード ------------------------- */
async function loadDashboard() {
  const d = await api.get("/api/dashboard");
  document.getElementById("stDevices").textContent = d.device_count;
  document.getElementById("stToday").textContent = d.today_total;
  document.getElementById("stTodayNg").textContent = d.today_ng;
  document.getElementById("stWeekRate").textContent = d.week_ng_rate + "%";
  document.getElementById("stAlerts").textContent = d.unacked_alert_count;

  updateAlertBadge(d.unacked_alert_count);
  renderDailyChart(d.daily);
  renderDashAlerts(d.recent_alerts);
  renderDashImports(d.recent_imports);
}

function updateAlertBadge(count) {
  const badge = document.getElementById("alertBadge");
  badge.textContent = count;
  badge.classList.toggle("hidden", !count);
}

function renderDailyChart(daily) {
  const el = document.getElementById("dailyChart");
  el.innerHTML = "";
  if (!daily.length) {
    el.innerHTML = '<div class="empty-note">データがありません</div>';
    return;
  }
  const max = Math.max(1, ...daily.map((d) => d.total));
  for (const d of daily) {
    const wrap = document.createElement("div");
    wrap.className = "chart-bar-wrap";
    const bar = document.createElement("div");
    bar.className = "chart-bar";
    const h = Math.round((d.total / max) * 100);
    bar.style.height = h + "px";
    bar.title = `${d.date}: ${d.total}件 (NG ${d.ng}件)`;
    if (d.total > 0 && d.ng > 0) {
      const ngPart = document.createElement("div");
      ngPart.className = "ng-part";
      ngPart.style.height = Math.round((d.ng / d.total) * h) + "px";
      bar.appendChild(ngPart);
    }
    wrap.appendChild(bar);
    const label = document.createElement("div");
    label.className = "day-label";
    label.textContent = d.date.slice(5);
    wrap.appendChild(label);
    el.appendChild(wrap);
  }
}

function renderDashAlerts(alerts) {
  const tbody = document.querySelector("#dashAlertsTbl tbody");
  tbody.innerHTML = "";
  document.getElementById("dashAlertsEmpty").classList.toggle("hidden", alerts.length > 0);
  for (const a of alerts) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${escapeHtml(a.created_at)}</td>
      <td>${escapeHtml(a.serial_number || "-")}</td>
      <td>${alertTypeLabel(a.alert_type)}</td>
      <td>${escapeHtml(a.message)}</td>
      <td><button data-ack="${a.id}">確認</button></td>`;
    tbody.appendChild(tr);
  }
  tbody.querySelectorAll("[data-ack]").forEach((btn) => {
    btn.onclick = async () => {
      await api.send("PUT", `/api/alerts/${btn.dataset.ack}/ack`, {});
      await loadDashboard();
      toast("確認済みにしました");
    };
  });
}

function renderDashImports(logs) {
  const tbody = document.querySelector("#dashImportsTbl tbody");
  tbody.innerHTML = logs.map((l) => `
    <tr>
      <td>${escapeHtml(l.imported_at)}</td>
      <td>${escapeHtml(l.filename)}</td>
      <td>${l.row_count}</td>
      <td>${l.status === "ok" ? "成功" : `<span class="result-ng">失敗</span>`}</td>
    </tr>`).join("") || '<tr><td colspan="4" class="empty-note">取込履歴はありません</td></tr>';
}

function alertTypeLabel(t) {
  if (t === "threshold") return "しきい値超過";
  if (t === "missing_item") return "検査漏れ";
  return escapeHtml(t);
}

/* ------------------------- 装置検索 ------------------------- */
async function loadDevices() {
  const q = document.getElementById("deviceSearch").value.trim();
  const result = document.getElementById("deviceResultFilter").value;
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (result) params.set("result", result);
  const devices = await api.get("/api/devices?" + params.toString());
  const tbody = document.querySelector("#deviceTbl tbody");
  tbody.innerHTML = devices.map((d) => `
    <tr class="clickable" data-id="${d.id}">
      <td>${escapeHtml(d.serial_number)}</td>
      <td>${escapeHtml(d.model)}</td>
      <td>${d.run_count}</td>
      <td>${resultBadge(d.last_result)}</td>
      <td>${escapeHtml(d.last_inspected_at || "-")}</td>
    </tr>`).join("") || '<tr><td colspan="5" class="empty-note">該当する装置がありません</td></tr>';
  tbody.querySelectorAll("tr[data-id]").forEach((tr) => {
    tr.onclick = () => openDeviceDetail(Number(tr.dataset.id));
  });
}

async function openDeviceDetail(deviceId) {
  state.selectedDeviceId = deviceId;
  const { device, runs } = await api.get(`/api/devices/${deviceId}`);
  document.getElementById("deviceDetailTitle").textContent =
    `${device.serial_number}（${device.model || "型式不明"}）`;
  const body = document.getElementById("deviceDetailBody");
  if (!runs.length) {
    body.innerHTML = '<div class="empty-note">検査履歴がありません</div>';
    return;
  }
  body.innerHTML = runs.map((r, i) => `
    <div class="run-block" style="margin-bottom:10px;border:1px solid var(--c-border);border-radius:8px;padding:8px 10px;">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <strong>${escapeHtml(r.performed_at)}</strong>
        <span>${resultBadge(r.overall_result)}</span>
      </div>
      <div class="hint" style="margin:4px 0;">担当: ${escapeHtml(r.operator || "-")} / 取込元: ${escapeHtml(r.source_file)}</div>
      ${r.items.length ? `
      <table class="tbl small">
        <thead><tr><th>項目</th><th>測定値</th><th>単位</th><th>規格</th><th>判定</th></tr></thead>
        <tbody>
          ${r.items.map((it) => `
            <tr>
              <td>${escapeHtml(it.item_name)}</td>
              <td>${escapeHtml(it.measured_value)}</td>
              <td>${escapeHtml(it.unit)}</td>
              <td>${it.lower_limit ?? ""}${it.lower_limit != null || it.upper_limit != null ? " ~ " : ""}${it.upper_limit ?? ""}</td>
              <td>${resultBadge(it.judgement)}</td>
            </tr>`).join("")}
        </tbody>
      </table>` : '<div class="hint">個別項目データはありません</div>'}
    </div>`).join("");
}

/* ------------------------- アラート ------------------------- */
async function loadAlerts() {
  const ack = document.getElementById("alertFilter").value;
  const params = new URLSearchParams();
  if (ack !== "") params.set("ack", ack);
  const alerts = await api.get("/api/alerts?" + params.toString());
  const tbody = document.querySelector("#alertTbl tbody");
  tbody.innerHTML = alerts.map((a) => `
    <tr>
      <td>${escapeHtml(a.created_at)}</td>
      <td>${escapeHtml(a.serial_number || "-")}</td>
      <td>${alertTypeLabel(a.alert_type)}</td>
      <td>${escapeHtml(a.item_name)}</td>
      <td>${escapeHtml(a.message)}</td>
      <td>${a.acknowledged ? "確認済み" : '<span class="result-ng">未確認</span>'}</td>
      <td>${a.acknowledged ? "" : `<button data-ack="${a.id}">確認</button>`}</td>
    </tr>`).join("") || '<tr><td colspan="7" class="empty-note">アラートはありません</td></tr>';
  tbody.querySelectorAll("[data-ack]").forEach((btn) => {
    btn.onclick = async () => {
      await api.send("PUT", `/api/alerts/${btn.dataset.ack}/ack`, {});
      await loadAlerts();
      toast("確認済みにしました");
    };
  });
}

/* ------------------------- 取込設定 ------------------------- */
async function loadImportTab() {
  await loadProfiles();
  const w = await api.get("/api/watcher/status");
  document.getElementById("watcherInfo").innerHTML = `
    監視フォルダ: <code>${escapeHtml(w.watch_dir)}</code>（${w.interval_seconds}秒間隔で自動スキャン）<br>
    状態: ${w.running ? "稼働中" : "停止中"}<br>
    ここにCSV/テキストファイルを置くと、ファイル名パターンに一致するプロファイルで自動取込されます。
    取込済みファイルは <code>processed/</code>、失敗したファイルは <code>error/</code> フォルダへ移動します。`;
}

async function loadProfiles() {
  state.profiles = await api.get("/api/profiles");
  const tbody = document.querySelector("#profileTbl tbody");
  tbody.innerHTML = state.profiles.map((p) => `
    <tr class="clickable" data-id="${p.id}">
      <td>${escapeHtml(p.name)}</td>
      <td>${escapeHtml(p.filename_pattern)}</td>
      <td>${escapeHtml(p.serial_column)}</td>
      <td>${p.items.length}</td>
      <td></td>
    </tr>`).join("") || '<tr><td colspan="5" class="empty-note">プロファイルがありません</td></tr>';
  tbody.querySelectorAll("tr[data-id]").forEach((tr) => {
    tr.onclick = () => openProfileModal(Number(tr.dataset.id));
  });

  const sel = document.getElementById("uploadProfileSelect");
  sel.innerHTML = state.profiles.map((p) => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("");
}

function itemRowHtml(item) {
  item = item || { column: "", item_name: "", unit: "", lower: "", upper: "", required: false };
  return `
    <tr>
      <td><input type="text" class="it-column" value="${escapeHtml(item.column)}"></td>
      <td><input type="text" class="it-name" value="${escapeHtml(item.item_name)}"></td>
      <td><input type="text" class="it-unit" value="${escapeHtml(item.unit)}"></td>
      <td><input type="number" step="any" class="it-lower" value="${item.lower ?? ""}"></td>
      <td><input type="number" step="any" class="it-upper" value="${item.upper ?? ""}"></td>
      <td style="text-align:center"><input type="checkbox" class="it-required" ${item.required ? "checked" : ""}></td>
      <td><button type="button" class="it-remove">×</button></td>
    </tr>`;
}

function bindItemRow(tr) {
  tr.querySelector(".it-remove").onclick = () => tr.remove();
}

function openProfileModal(id) {
  state.editingProfileId = id || null;
  const p = id ? state.profiles.find((x) => x.id === id) : null;
  document.getElementById("profileModalTitle").textContent = id ? "プロファイル編集" : "新規プロファイル";
  document.getElementById("pf_name").value = p ? p.name : "";
  document.getElementById("pf_description").value = p ? p.description : "";
  document.getElementById("pf_filename_pattern").value = p ? p.filename_pattern : "*.csv";
  document.getElementById("pf_encoding").value = p ? p.encoding : "utf-8";
  document.getElementById("pf_delimiter").value = p ? p.delimiter : ",";
  document.getElementById("pf_serial_column").value = p ? p.serial_column : "";
  document.getElementById("pf_model_column").value = p ? p.model_column : "";
  document.getElementById("pf_datetime_column").value = p ? p.datetime_column : "";
  document.getElementById("pf_datetime_format").value = p ? p.datetime_format : "";
  document.getElementById("pf_operator_column").value = p ? p.operator_column : "";
  document.getElementById("pf_overall_result_column").value = p ? p.overall_result_column : "";
  document.getElementById("pf_ok_values").value = p ? p.ok_values : "OK,合格,PASS";
  document.getElementById("pf_ng_values").value = p ? p.ng_values : "NG,不合格,FAIL";

  const body = document.getElementById("itemsTblBody");
  body.innerHTML = "";
  const items = p ? p.items : [];
  if (items.length === 0) {
    body.insertAdjacentHTML("beforeend", itemRowHtml());
  } else {
    for (const it of items) body.insertAdjacentHTML("beforeend", itemRowHtml(it));
  }
  body.querySelectorAll("tr").forEach(bindItemRow);

  document.getElementById("profileDelete").style.display = id ? "" : "none";
  document.getElementById("profileModal").classList.remove("hidden");
}

function closeProfileModal() {
  document.getElementById("profileModal").classList.add("hidden");
  state.editingProfileId = null;
}

function collectItems() {
  const rows = document.querySelectorAll("#itemsTblBody tr");
  const items = [];
  for (const row of rows) {
    const column = row.querySelector(".it-column").value.trim();
    if (!column) continue;
    const lowerRaw = row.querySelector(".it-lower").value;
    const upperRaw = row.querySelector(".it-upper").value;
    items.push({
      column,
      item_name: row.querySelector(".it-name").value.trim() || column,
      unit: row.querySelector(".it-unit").value.trim(),
      lower: lowerRaw === "" ? null : Number(lowerRaw),
      upper: upperRaw === "" ? null : Number(upperRaw),
      required: row.querySelector(".it-required").checked,
    });
  }
  return items;
}

async function saveProfile() {
  const body = {
    name: document.getElementById("pf_name").value.trim(),
    description: document.getElementById("pf_description").value.trim(),
    filename_pattern: document.getElementById("pf_filename_pattern").value.trim() || "*.csv",
    encoding: document.getElementById("pf_encoding").value,
    delimiter: document.getElementById("pf_delimiter").value,
    serial_column: document.getElementById("pf_serial_column").value.trim(),
    model_column: document.getElementById("pf_model_column").value.trim(),
    datetime_column: document.getElementById("pf_datetime_column").value.trim(),
    datetime_format: document.getElementById("pf_datetime_format").value.trim(),
    operator_column: document.getElementById("pf_operator_column").value.trim(),
    overall_result_column: document.getElementById("pf_overall_result_column").value.trim(),
    ok_values: document.getElementById("pf_ok_values").value.trim() || "OK,合格,PASS",
    ng_values: document.getElementById("pf_ng_values").value.trim() || "NG,不合格,FAIL",
    items: collectItems(),
  };
  if (!body.name || !body.serial_column) {
    toast("名前とシリアル番号列名は必須です");
    return;
  }
  if (state.editingProfileId) {
    await api.send("PUT", `/api/profiles/${state.editingProfileId}`, body);
  } else {
    await api.send("POST", "/api/profiles", body);
  }
  closeProfileModal();
  await loadProfiles();
  toast("保存しました");
}

async function deleteProfile() {
  if (!state.editingProfileId) return;
  if (!confirm("このプロファイルを削除しますか？")) return;
  await api.send("DELETE", `/api/profiles/${state.editingProfileId}`, {});
  closeProfileModal();
  await loadProfiles();
  toast("削除しました");
}

function bindProfileModal() {
  document.getElementById("newProfileBtn").onclick = () => openProfileModal(null);
  document.getElementById("profileCancel").onclick = closeProfileModal;
  document.getElementById("profileSave").onclick = saveProfile;
  document.getElementById("profileDelete").onclick = deleteProfile;
  document.getElementById("addItemRowBtn").onclick = () => {
    const body = document.getElementById("itemsTblBody");
    body.insertAdjacentHTML("beforeend", itemRowHtml());
    bindItemRow(body.lastElementChild);
  };
  document.getElementById("profileModal").addEventListener("click", (e) => {
    if (e.target.id === "profileModal") closeProfileModal();
  });
}

async function doUpload() {
  const profileId = document.getElementById("uploadProfileSelect").value;
  const fileInput = document.getElementById("uploadFile");
  const resultEl = document.getElementById("uploadResult");
  if (!profileId) { toast("プロファイルを選択してください"); return; }
  if (!fileInput.files[0]) { toast("ファイルを選択してください"); return; }

  const form = new FormData();
  form.append("profile_id", profileId);
  form.append("file", fileInput.files[0]);
  resultEl.innerHTML = '<div class="hint">取込中...</div>';
  try {
    const r = await fetch("/api/import/upload", { method: "POST", body: form });
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || "取込に失敗しました");
    resultEl.innerHTML = `<div class="hint">取込完了: ${data.row_count}件（OK ${data.ok_count} / NG ${data.ng_count}、アラート ${data.alert_count}件）</div>`;
    fileInput.value = "";
    toast("取込みました");
  } catch (e) {
    resultEl.innerHTML = `<div class="hint result-ng">${escapeHtml(e.message)}</div>`;
  }
}

/* ------------------------- 取込ログ ------------------------- */
async function loadLogs() {
  const logs = await api.get("/api/import/logs");
  const tbody = document.querySelector("#logTbl tbody");
  tbody.innerHTML = logs.map((l) => `
    <tr>
      <td>${escapeHtml(l.imported_at)}</td>
      <td>${escapeHtml(l.filename)}</td>
      <td>${l.row_count}</td>
      <td>${l.ok_count}</td>
      <td>${l.ng_count}</td>
      <td>${l.status === "ok" ? "成功" : '<span class="result-ng">失敗</span>'}</td>
      <td>${escapeHtml(l.message)}</td>
    </tr>`).join("") || '<tr><td colspan="7" class="empty-note">取込履歴はありません</td></tr>';
}

/* ------------------------- 初期化 ------------------------- */
function bindStatic() {
  document.getElementById("deviceSearchBtn").onclick = loadDevices;
  document.getElementById("deviceSearch").addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadDevices();
  });
  document.getElementById("deviceResultFilter").onchange = loadDevices;
  document.getElementById("alertFilter").onchange = loadAlerts;
  document.getElementById("uploadBtn").onclick = doUpload;
  document.getElementById("exportCsvBtn").onclick = () => (window.location = "/api/export/runs.csv");
}

async function boot() {
  bindTabs();
  bindStatic();
  bindProfileModal();
  await loadDashboard();
  setInterval(() => {
    if (state.tab === "dashboard") loadDashboard();
  }, 30000);
}

document.addEventListener("DOMContentLoaded", boot);
