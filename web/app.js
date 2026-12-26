/* ForgeCorp mobile PWA — Live Board, Approvals, Diffs, Meet Room. */
const $ = (selector) => document.querySelector(selector);
const state = { tab: "board", ws: null };

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[ch]);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }
  return response.json();
}

function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".tab").forEach((el) => el.classList.remove("active"));
  $(`#tab-${tab}`)?.classList.add("active");
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tab);
  });
  if (tab === "board") loadBoard();
  if (tab === "approvals") loadApprovals();
  if (tab === "diffs") loadDiffs();
}

async function loadStatus() {
  try {
    const status = await api("/api/status");
    const counts = status.tasks_by_status || {};
    const summary = Object.entries(counts).map(([k, v]) => `${k}: ${v}`).join(" · ") || "no tasks yet";
    $("#status-line").textContent = `${status.profile || "minimal-vps"} · ${summary}`;
  } catch (error) {
    $("#status-line").textContent = "Offline — retrying";
  }
}

async function loadBoard() {
  await loadStatus();
  try {
    const data = await api("/api/tasks");
    const counts = {};
    data.tasks.forEach((task) => { counts[task.status] = (counts[task.status] || 0) + 1; });
    $("#board-summary").innerHTML = Object.entries(counts)
      .map(([status, count]) => `<span class="chip">${escapeHtml(status)} ${count}</span>`).join("");
    $("#task-list").innerHTML = data.tasks.length
      ? data.tasks.map((task) => `
        <li class="card">
          <h3>${escapeHtml(task.title)}</h3>
          <p class="muted small">${escapeHtml(task.id)} · ${escapeHtml(task.role)} · ${escapeHtml(task.branch || "no branch")}</p>
          <div class="meta">
            <span class="badge status-${escapeHtml(task.status)}">${escapeHtml(task.status)}</span>
            ${task.depends_on.length ? `<span class="badge">after ${escapeHtml(task.depends_on.join(", "))}</span>` : ""}
          </div>
        </li>`).join("")
      : `<li class="card muted">No tasks yet. Assign work in the Meet tab.</li>`;
  } catch (error) {
    $("#task-list").innerHTML = `<li class="card">Failed to load board: ${escapeHtml(error.message)}</li>`;
  }
}

function renderCard(card) {
  const plan = card.plan || card.payload || {};
  const tasks = plan.tasks || [];
  const pending = card.status === "pending";
  const items = tasks.map((task) => `
    <li class="card">
      <h3>${escapeHtml(task.task_id)} · ${escapeHtml(task.role)}</h3>
      <p class="small">${escapeHtml(task.title)}</p>
      <div class="meta">
        <span class="badge">${escapeHtml(task.action)}</span>
        ${(task.depends_on || []).length ? `<span class="badge">after ${escapeHtml(task.depends_on.join(", "))}</span>` : ""}
      </div>
    </li>`).join("");
  return `
    <div class="card" data-card="${escapeHtml(card.card_id)}">
      <h3>${escapeHtml(card.title)}</h3>
      <p class="muted small">${escapeHtml(plan.summary || "")}</p>
      <span class="badge">${escapeHtml(card.status)}</span>
      <div class="cards" style="margin-top:10px">${items}</div>
      ${pending ? `<div class="actions">
        <button class="approve" data-approve="${escapeHtml(card.card_id)}">✅ Approve &amp; Launch</button>
        <button class="reject" data-reject="${escapeHtml(card.card_id)}">❌ Reject</button>
      </div>` : ""}
    </div>`;
}

async function loadApprovals() {
  try {
    const data = await api("/api/approvals");
    const cards = data.cards || [];
    const pending = cards.filter((card) => card.status === "pending").length;
    const badge = $("#approval-count");
    badge.textContent = String(pending);
    badge.classList.toggle("hidden", pending === 0);
    $("#approval-list").innerHTML = cards.length
      ? cards.map(renderCard).join("")
      : `<div class="card muted">No approval cards yet. Compile a meeting to create one.</div>`;
  } catch (error) {
    $("#approval-list").innerHTML = `<div class="card">Failed to load approvals: ${escapeHtml(error.message)}</div>`;
  }
}

async function decide(cardId, action) {
  const buttons = document.querySelectorAll(`[data-card="${CSS.escape(cardId)}"] button`);
  buttons.forEach((btn) => { btn.disabled = true; });
  try {
    await api(`/api/approvals/${encodeURIComponent(cardId)}/${action}`, { method: "POST", body: "{}" });
  } catch (error) {
    alert(`Could not ${action} card: ${error.message}`);
  }
  await loadApprovals();
  await loadBoard();
}

async function loadDiffs() {
  try {
    const data = await api("/api/diffs");
    $("#diff-status").textContent = data.status || "working tree clean";
    $("#diff-view").textContent = data.diff || "No diff yet.";
  } catch (error) {
    $("#diff-status").textContent = `Failed: ${error.message}`;
  }
}

async function compileMeeting() {
  const transcript = $("#transcript").value.trim();
  const result = $("#meet-result");
  if (!transcript) { result.textContent = "Add a transcript first."; return; }
  result.textContent = "Compiling…";
  const button = $("#compile-meeting");
  button.disabled = true;
  try {
    const data = await api("/api/meeting/compile", {
      method: "POST",
      body: JSON.stringify({ transcript }),
    });
    const count = data.card?.plan?.tasks?.length || 0;
    result.textContent = `Approval card ${data.card.card_id} created with ${count} tasks. Open Approvals for 1-tap launch.`;
    await loadApprovals();
    setTab("approvals");
  } catch (error) {
    result.textContent = `Compile failed: ${error.message}`;
  } finally {
    button.disabled = false;
  }
}

function connectEvents() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  try {
    const ws = new WebSocket(`${scheme}://${location.host}/ws/events`);
    state.ws = ws;
    ws.onopen = () => $("#live-dot").classList.add("live");
    ws.onclose = () => {
      $("#live-dot").classList.remove("live");
      setTimeout(connectEvents, 4000);
    };
    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === "task.created" || data.type === "meeting.approved") {
          if (state.tab === "board") loadBoard();
          if (state.tab === "approvals") loadApprovals();
        }
      } catch (_) { /* ignore malformed event */ }
    };
  } catch (_) {
    $("#live-dot").classList.remove("live");
  }
}

function initChrome() {
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => setTab(btn.dataset.tab));
  });
  $("#refresh-board").addEventListener("click", loadBoard);
  $("#refresh-approvals").addEventListener("click", loadApprovals);
  $("#refresh-diffs").addEventListener("click", loadDiffs);
  $("#compile-meeting").addEventListener("click", compileMeeting);

  $("#approval-list").addEventListener("click", (event) => {
    const target = event.target.closest("button");
    if (!target) return;
    if (target.dataset.approve) decide(target.dataset.approve, "approve");
    if (target.dataset.reject) decide(target.dataset.reject, "reject");
  });

  // Voice note is transcribed locally when SpeechRecognition is available.
  const mic = $("#mic-toggle");
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  mic.addEventListener("click", () => {
    if (!Recognition) {
      $("#meet-result").textContent = "Speech recognition is not available in this browser. Type the transcript instead.";
      return;
    }
    const recognition = new Recognition();
    recognition.lang = "ar-SA";
    recognition.interimResults = false;
    recognition.onresult = (event) => {
      const text = Array.from(event.results).map((result) => result[0].transcript).join(" ");
      $("#transcript").value = `${$("#transcript").value} ${text}`.trim();
    };
    recognition.onerror = () => {
      $("#meet-result").textContent = "Voice note failed. Type the transcript instead.";
    };
    recognition.start();
  });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  connectEvents();
  loadBoard();
  loadApprovals();
}

document.addEventListener("DOMContentLoaded", initChrome);
