/* ForgeCorp mobile PWA — Board & Approvals, Boardroom, Fleet & Memory. */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const ARABIC_RE = /[\u0600-\u06FF]/;

const state = {
  view: "board",
  ws: null,
  wsReconnect: null,
  boardWs: null,
  boardWsReconnect: null,
  roles: [],
  feed: [],
  transcript: [],
  floor: [],
  speaking: null,
  audioQueue: [],
  playing: false,
  recorder: null,
  recording: false,
  mediaStream: null,
  lastSprint: null,
  pcmChunks: [],
};

const KANBAN_COLUMNS = [
  { key: "ready", label: "READY", aliases: ["ready", "queued"] },
  { key: "running", label: "RUNNING", aliases: ["in_progress", "running"] },
  { key: "verifying", label: "VERIFYING", aliases: ["verifying"] },
  { key: "needs_human", label: "NEEDS HUMAN", aliases: ["needs_human", "blocked", "failed"] },
  { key: "done", label: "DONE", aliases: ["done"] },
];

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[ch]);
}

function isArabic(text) {
  return ARABIC_RE.test(String(text || ""));
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (!(options.body instanceof Blob)) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const data = await response.json();
      detail = data.detail || detail;
    } catch (_) { /* not JSON */ }
    throw new Error(detail);
  }
  return response.json();
}

function statusBadge(status) {
  return `<span class="badge st-${escapeHtml(status)}">${escapeHtml(String(status).replace(/_/g, " "))}</span>`;
}

/* ------------------------------------------------------------ navigation */
function setView(view) {
  state.view = view;
  $$(".view").forEach((el) => el.classList.toggle("active", el.id === `view-${view}`));
  $$(".nav-btn").forEach((btn) => btn.classList.toggle("active", btn.dataset.view === view));
  window.scrollTo({ top: 0, behavior: "instant" });
  if (view === "board") loadBoard();
  if (view === "boardroom") {
    connectBoardroom();
    loadVoiceStack();
  }
  if (view === "fleet") loadFleet();
}

/* --------------------------------------------------------------- status */
async function loadStatus() {
  try {
    const status = await api("/api/status");
    const counts = status.tasks_by_status || {};
    const summary = Object.entries(counts).map(([k, v]) => `${k} ${v}`).join(" · ") || "no tasks yet";
    const text = `${status.profile || "minimal-vps"} · ${summary}`;
    $("#status-line").textContent = text;
    $("#side-status").textContent = text;
  } catch (_) {
    const text = "Offline — retrying";
    $("#status-line").textContent = text;
    $("#side-status").textContent = text;
  }
}

async function loadRoles() {
  if (state.roles.length) return state.roles;
  try {
    const data = await api("/api/roles");
    state.roles = data.roles || [];
  } catch (_) {
    state.roles = [];
  }
  return state.roles;
}

/* ------------------------------------------------------------- board view */
function renderActivePill() {
  const target = $("#active-pill");
  if (!state.roles.length) { target.innerHTML = ""; return; }
  target.innerHTML = state.roles.map((role) => {
    const top = (role.ladder || [])[0] || {};
    const model = top.model ? String(top.model).split("/").pop() : "idle";
    return `<span class="badge ice">${escapeHtml(role.display_name)} · ${escapeHtml(top.harness || "no harness")} · ${escapeHtml(model)}</span>`;
  }).join("");
}

function renderApprovals(cards) {
  const pending = cards.filter((card) => card.status === "pending");
  const badge = $("#approval-count");
  badge.textContent = String(pending.length);
  badge.classList.toggle("hidden", pending.length === 0);
  const container = $("#approval-list");
  if (!cards.length) {
    container.innerHTML = `<div class="card muted small">No sprint contracts yet. Open the Boardroom to compile one.</div>`;
    return;
  }
  container.innerHTML = cards.slice().reverse().map((card) => {
    const plan = card.plan || card.payload || {};
    const tasks = plan.tasks || [];
    const pendingCard = card.status === "pending";
    const taskItems = tasks.map((task) => `
      <li>
        <span class="badge">${escapeHtml(task.role)}</span>
        <strong>${escapeHtml(task.title || task.goal)}</strong>
        <span class="muted tiny">${escapeHtml(task.task_id)}${(task.depends_on || []).length ? ` · after ${escapeHtml(task.depends_on.length)}` : ""}</span>
      </li>`).join("");
    return `
      <article class="card approval ${pendingCard ? "pending" : ""}" data-card="${escapeHtml(card.card_id)}">
        <div class="block-head" style="margin-bottom:4px">
          <h3>${escapeHtml(card.title || plan.title || "Sprint Contract")}</h3>
          ${statusBadge(card.status)}
        </div>
        <p class="muted small">${escapeHtml(plan.summary || `${tasks.length} tasks`)}</p>
        ${plan.compiled_by ? `<p class="muted tiny mono">compiled_by: ${escapeHtml(plan.compiled_by)}</p>` : ""}
        <ul class="plan-tasks">${taskItems}</ul>
        ${pendingCard ? `<div class="actions">
          <button class="approve" data-approve="${escapeHtml(card.card_id)}" type="button">Approve &amp; launch</button>
          <button class="reject" data-reject="${escapeHtml(card.card_id)}" type="button">Reject</button>
        </div>` : ""}
      </article>`;
  }).join("");
}

function renderKanban(tasks) {
  const container = $("#kanban");
  const columns = KANBAN_COLUMNS.map((col) => {
    const items = tasks.filter((task) => col.aliases.includes(task.status));
    const cards = items.length
      ? items.map((task) => `
        <div class="kcard">
          <strong>${escapeHtml(task.title)}</strong>
          <div class="meta">
            <span class="badge">${escapeHtml(task.role)}</span>
            <span class="badge mono">${escapeHtml(task.id)}</span>
            ${(task.depends_on || []).length ? `<span class="badge muted">after ${task.depends_on.length}</span>` : ""}
          </div>
        </div>`).join("")
      : `<div class="kempty">—</div>`;
    return `
      <div class="kcol" data-status="${col.key}">
        <div class="kcol-head"><span>${col.label}</span><span class="count">${items.length}</span></div>
        ${cards}
      </div>`;
  }).join("");
  container.innerHTML = columns || `<div class="kempty">No columns</div>`;
}

async function loadBoard() {
  await Promise.all([loadStatus(), loadRoles()]);
  renderActivePill();
  try {
    const [taskData, approvalData] = await Promise.all([
      api("/api/tasks"),
      api("/api/approvals"),
    ]);
    const tasks = taskData.tasks || [];
    const counts = {};
    tasks.forEach((task) => { counts[task.status] = (counts[task.status] || 0) + 1; });
    $("#board-summary").innerHTML = Object.keys(counts).length
      ? Object.entries(counts).map(([status, count]) => `<span class="chip">${escapeHtml(status)} <strong>${count}</strong></span>`).join("")
      : `<span class="chip muted">0 tasks</span>`;
    renderApprovals(approvalData.cards || []);
    renderKanban(tasks);
  } catch (error) {
    $("#kanban").innerHTML = `<div class="card">Board failed to load: ${escapeHtml(error.message)}</div>`;
  }
  loadAuditFeed();
}

async function decide(cardId, action) {
  const buttons = $$(`[data-card="${CSS.escape(cardId)}"] button`);
  buttons.forEach((btn) => { btn.disabled = true; });
  try {
    await api(`/api/approvals/${encodeURIComponent(cardId)}/${action}`, { method: "POST", body: "{}" });
  } catch (error) {
    pushFeed("bad", `Approval failed: ${error.message}`);
  }
  await loadBoard();
}

/* -------------------------------------------------------------- event feed */
function pushFeed(tone, text) {
  const stamp = new Date().toLocaleTimeString([], { hour12: false });
  state.feed.push({ tone, text, stamp });
  if (state.feed.length > 90) state.feed = state.feed.slice(-90);
  renderFeed();
}

function renderFeed() {
  const el = $("#event-feed");
  if (!el) return;
  if (!state.feed.length) {
    el.innerHTML = `<span class="t-dim">waiting for live events…</span>`;
    return;
  }
  el.innerHTML = state.feed.map((entry) => {
    const line = `${entry.stamp}  ${entry.text}`;
    if (entry.tone === "raw") return escapeHtml(line);
    return `<span class="t-${entry.tone}">${escapeHtml(line)}</span>`;
  }).join("\n");
  el.scrollTop = el.scrollHeight;
}

async function loadAuditFeed() {
  if (state.feed.length) return;
  try {
    const data = await api("/api/audit?limit=30");
    (data.entries || []).forEach((entry) => {
      const tone = entry.action.includes("fail") || entry.action.includes("needs_human") || entry.action.includes("rejected") ? "warn" : "raw";
      pushFeed(tone, `${entry.action} ${entry.target || ""}`.trim());
    });
  } catch (_) { /* the websocket will fill the feed */ }
}

function connectEvents() {
  if (state.ws) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  try {
    const ws = new WebSocket(`${scheme}://${location.host}/ws/events`);
    state.ws = ws;
    ws.onopen = () => {
      $("#live-dot").classList.add("live");
      $("#side-dot").classList.add("live");
      pushFeed("ok", "websocket /ws/events connected");
    };
    ws.onclose = () => {
      state.ws = null;
      $("#live-dot").classList.remove("live");
      $("#side-dot").classList.remove("live");
      clearTimeout(state.wsReconnect);
      state.wsReconnect = setTimeout(connectEvents, 3000);
    };
    ws.onerror = () => { try { ws.close(); } catch (_) { /* ignore */ } };
    ws.onmessage = (event) => {
      let data;
      try { data = JSON.parse(event.data); } catch (_) { return; }
      if (data.type === "hello") {
        pushFeed("ice", `connected · ${data.board?.tasks_total ?? 0} tasks · v${data.version}`);
        loadBoard();
      } else if (data.type === "audit") {
        const tone = /fail|needs_human|rejected/.test(data.action || "") ? "warn" : /done|approved/.test(data.action || "") ? "ok" : "raw";
        pushFeed(tone, `${data.action} ${data.target || ""}`.trim());
        if (state.view === "board" && /task\.|meeting\./.test(data.action || "")) loadBoard();
      } else if (data.type === "approval_card" || data.type === "meeting.approved" || data.type === "task.created") {
        if (state.view === "board") loadBoard();
      }
    };
  } catch (_) {
    $("#live-dot").classList.remove("live");
  }
}

/* --------------------------------------------------------------- boardroom */
function renderFloor() {
  const container = $("#persona-floor");
  if (!state.floor.length) {
    container.innerHTML = `<div class="card muted small">Loading personas…</div>`;
    return;
  }
  container.innerHTML = state.floor.map((persona) => {
    const initials = (persona.display_name || persona.name || "?").replace(/[@]/g, "").slice(0, 2).toUpperCase();
    return `
      <div class="persona ${state.speaking === persona.name ? "speaking" : ""}" data-persona="${escapeHtml(persona.name)}">
        <span class="wave" aria-hidden="true"></span>
        <div class="avatar">${escapeHtml(initials)}</div>
        <span class="name">${escapeHtml(persona.display_name || persona.name)}</span>
        <span class="role">${escapeHtml(persona.name)}</span>
      </div>`;
  }).join("");
}

function renderTranscript() {
  const container = $("#transcript-feed");
  $("#transcript-count").textContent = String(state.transcript.length);
  if (!state.transcript.length) {
    container.innerHTML = `<p class="muted small">No speech yet. Push-to-talk, or type a command below.</p>`;
    return;
  }
  container.innerHTML = state.transcript.map((item) => {
    const rtl = isArabic(item.text) ? ' dir="rtl" lang="ar"' : ' dir="ltr"';
    const kind = item.kind === "human" ? "human" : "persona";
    return `
      <div class="bubble ${kind}">
        <div class="who">${escapeHtml(item.speaker)}<span class="muted">${escapeHtml(item.stamp)}</span></div>
        <div class="text"${rtl}>${escapeHtml(item.text)}</div>
      </div>`;
  }).join("");
  container.scrollTop = container.scrollHeight;
}

function addTranscript(kind, speaker, text) {
  const clean = String(text || "").trim();
  if (!clean) return;
  const last = state.transcript[state.transcript.length - 2];
  if (kind === "agent" && last && last.kind === "agent" && last.speaker === speaker) {
    last.text = `${last.text} ${clean}`;
  } else {
    state.transcript.push({
      kind,
      speaker,
      text: clean,
      stamp: new Date().toLocaleTimeString([], { hour12: false }),
    });
  }
  renderTranscript();
}

function setSpeaking(persona) {
  state.speaking = persona;
  renderFloor();
}

async function loadVoiceStack() {
  try {
    const data = await api("/api/voice/stack");
    state.floor = data.personas || [];
    $("#voice-mode").textContent = `${data.stack?.mode || "floor-control"} · ${data.stack?.tts || "tts"}`;
    renderFloor();
  } catch (error) {
    $("#voice-hint").textContent = `Voice stack unavailable: ${error.message}`;
  }
}

function base64ToBytes(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

function pcm16ToWav(pcmBytes, sampleRate) {
  const dataLength = pcmBytes.length;
  const buffer = new ArrayBuffer(44 + dataLength);
  const view = new DataView(buffer);
  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i += 1) view.setUint8(offset + i, str.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataLength, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, dataLength, true);
  new Uint8Array(buffer, 44).set(pcmBytes);
  return new Blob([buffer], { type: "audio/wav" });
}

function enqueueAudio(message) {
  if (!message.audio) return;
  try {
    let blob;
    if ((message.mime || "").includes("wav")) {
      blob = new Blob([base64ToBytes(message.audio)], { type: "audio/wav" });
    } else {
      blob = pcm16ToWav(base64ToBytes(message.audio), Number(message.sample_rate) || 24000);
    }
    state.audioQueue.push({ blob, persona: message.persona || "cto" });
    playNextAudio();
  } catch (error) {
    $("#voice-hint").textContent = `Audio playback failed: ${error.message}`;
  }
}

function playNextAudio() {
  if (state.playing) return;
  const next = state.audioQueue.shift();
  if (!next) {
    setSpeaking(null);
    return;
  }
  state.playing = true;
  setSpeaking(next.persona);
  const url = URL.createObjectURL(next.blob);
  const audio = new Audio(url);
  const finish = () => {
    URL.revokeObjectURL(url);
    state.playing = false;
    playNextAudio();
  };
  audio.onended = finish;
  audio.onerror = finish;
  audio.play().catch(finish);
}

function stopAudioPlayback() {
  state.audioQueue = [];
  state.playing = false;
  setSpeaking(null);
}

function connectBoardroom() {
  if (state.boardWs && state.boardWs.readyState <= 1) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${scheme}://${location.host}/ws/boardroom`);
  state.boardWs = ws;
  ws.onopen = () => {
    $("#ptt-label").textContent = "Push to talk";
    $("#ptt-button").setAttribute("aria-pressed", "false");
  };
  ws.onclose = () => {
    state.boardWs = null;
    clearTimeout(state.boardWsReconnect);
    if (state.view === "boardroom") state.boardWsReconnect = setTimeout(connectBoardroom, 2500);
  };
  ws.onerror = () => { try { ws.close(); } catch (_) { /* ignore */ } };
  ws.onmessage = (event) => {
    let data;
    try { data = JSON.parse(event.data); } catch (_) { return; }
    if (data.type === "boardroom.hello") {
      state.floor = data.personas || [];
      state.mode = data.mode;
      $("#voice-mode").textContent = `${data.mode || "floor-control"} · floor control`;
      renderFloor();
    } else if (data.type === "boardroom.event") {
      const kind = data.kind || "";
      const info = data.data || {};
      if (kind === "ingress.transcript") {
        addTranscript("human", "You", info.text);
      } else if (kind === "coordinator.replies") {
        (info.personas || []).forEach((persona) => {
          const display = (state.floor.find((p) => p.name === persona) || {}).display_name || persona;
          setSpeaking(persona);
          const replies = state.pendingReplies || [];
          if (replies.length) addTranscript("agent", display, replies.shift());
        });
      } else if (kind === "tts.start") {
        const display = (state.floor.find((p) => p.name === info.persona) || {}).display_name || info.persona;
        if (info.text) addTranscript("agent", display, info.text);
        setSpeaking(info.persona);
      } else if (kind === "tts.end") {
        setSpeaking(null);
      } else if (kind === "tts.error") {
        pushFeed("warn", `tts: ${info.error || "unavailable"}`);
      } else if (kind === "barge_in" || kind === "state.idle") {
        setSpeaking(null);
      } else if (kind === "gemini.ready") {
        pushFeed("ok", "Gemini Live ready");
      } else if (kind === "gemini.turn_complete") {
        setSpeaking(null);
      }
    } else if (data.type === "boardroom.transcript") {
      const isHuman = data.speaker === "human";
      addTranscript(isHuman ? "human" : "agent", isHuman ? "You" : "@CTO", data.text);
      if (!isHuman) setSpeaking("cto");
    } else if (data.type === "tts.audio") {
      enqueueAudio(data);
    } else if (data.type === "boardroom.sprint") {
      state.lastSprint = data.card;
      const count = data.card?.plan?.tasks?.length || 0;
      $("#meet-result").textContent = `Sprint contract ${data.card.card_id} compiled (${count} tasks). Opening approvals…`;
      loadBoard();
      setTimeout(() => setView("board"), 700);
    } else if (data.type === "boardroom.error") {
      $("#meet-result").textContent = data.error || "Boardroom error";
    }
  };
}

function sendBoardroom(payload) {
  const ws = state.boardWs;
  if (!ws || ws.readyState !== 1) {
    $("#meet-result").textContent = "Boardroom socket is not connected yet.";
    return false;
  }
  ws.send(JSON.stringify(payload));
  return true;
}

/* ---------------------------------------------------------- push to talk */
function pickRecorderMime() {
  if (typeof MediaRecorder === "undefined") return "";
  const options = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
  return options.find((mime) => MediaRecorder.isTypeSupported(mime)) || "";
}

async function startRecording() {
  try {
    state.mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (error) {
    $("#voice-hint").textContent = "Microphone permission denied. Type your command instead.";
    return;
  }
  const mime = pickRecorderMime();
  if (!mime) {
    $("#voice-hint").textContent = "MediaRecorder is unavailable in this browser. Type your command instead.";
    return;
  }
  if (state.mode === "gemini-live") {
    sendBoardroom({ type: "barge_in" });
    stopAudioPlayback();
  }
  const chunks = [];
  const recorder = new MediaRecorder(state.mediaStream, { mimeType: mime });
  state.recorder = recorder;
  state.recording = true;
  recorder.ondataavailable = (event) => { if (event.data && event.data.size > 0) chunks.push(event.data); };
  recorder.onstop = async () => {
    const blob = new Blob(chunks, { type: mime });
    state.mediaStream?.getTracks().forEach((track) => track.stop());
    state.mediaStream = null;
    state.recording = false;
    $("#ptt-button").setAttribute("aria-pressed", "false");
    $("#ptt-label").textContent = "Push to talk";
    if (blob.size < 500) return;
    $("#voice-hint").textContent = "Transcribing voice note…";
    try {
      const result = await api("/api/voice/transcribe", {
        method: "POST",
        headers: { "Content-Type": mime.split(";")[0] },
        body: blob,
      });
      const text = (result.text || "").trim();
      if (!text) { $("#voice-hint").textContent = "No speech detected."; return; }
      $("#voice-hint").textContent = "Speak Arabic or English. One coordinator routes each turn.";
      sendBoardroom({ type: "text", text });
    } catch (error) {
      $("#voice-hint").textContent = `Voice transcription unavailable (${error.message}). Type your command instead.`;
    }
  };
  recorder.start();
  $("#ptt-button").setAttribute("aria-pressed", "true");
  $("#ptt-label").textContent = "Listening… tap to send";
  $("#voice-hint").textContent = "Recording… tap again to send to the boardroom.";
}

function toggleRecording() {
  if (state.recording && state.recorder) {
    try { state.recorder.stop(); } catch (_) { /* ignore */ }
  } else {
    startRecording();
  }
}

/* ------------------------------------------------------------- fleet view */
function healthCard(name, ok, detail, tone = "") {
  return `
    <div class="health">
      <div class="h-top">
        <span class="h-name">${escapeHtml(name)}</span>
        <span class="led ${ok ? "ok" : tone || "bad"}" aria-hidden="true"></span>
      </div>
      <div class="h-detail">${escapeHtml(detail || "")}</div>
    </div>`;
}

async function loadFleet() {
  loadDiffs();
  try {
    const [fleet, worktrees, playbooks] = await Promise.all([
      api("/api/fleet"),
      api("/api/worktrees"),
      api("/api/playbooks"),
    ]);
    const provider = fleet.freellmapi || {};
    const providerOk = provider.live === true;
    const cards = [
      healthCard(
        "FreeLLMAPI",
        providerOk,
        providerOk
          ? `${provider.models_count} models · ${provider.base_url || ""}`
          : (provider.hint || provider.error || "offline"),
        providerOk ? "" : "warn"
      ),
    ];
    (fleet.harnesses || []).forEach((tool) => {
      cards.push(healthCard(
        tool.name,
        Boolean(tool.installed),
        tool.installed ? `${tool.version || "installed"} · ${tool.path || ""}` : tool.purpose,
        tool.installed ? "" : "warn"
      ));
    });
    $("#fleet-health").innerHTML = cards.join("");

    const active = (fleet.cooldowns || []).filter((row) => row.active);
    $("#cooldown-list").innerHTML = active.length
      ? active.map((row) => `
        <li class="card">
          <h3 class="mono small">${escapeHtml(row.provider_key)}</h3>
          <div class="meta">
            <span class="badge warn">until ${escapeHtml(String(row.cooldown_until).replace("T", " ").slice(0, 19))}</span>
            ${row.retry_after_seconds ? `<span class="badge">Retry-After ${escapeHtml(row.retry_after_seconds)}s</span>` : ""}
            ${row.reason ? `<span class="badge muted">${escapeHtml(row.reason)}</span>` : ""}
          </div>
        </li>`).join("")
      : `<li class="card muted small">No active cooldowns. All channels are clear.</li>`;

    const trees = worktrees.worktrees || [];
    $("#worktree-list").innerHTML = trees.length
      ? trees.map((tree) => `
        <li class="card">
          <h3 class="mono small">${escapeHtml(tree.branch || "(detached)")}</h3>
          <p class="muted tiny mono">${escapeHtml(tree.path || "")}</p>
          <div class="meta">
            <span class="badge">${escapeHtml(String(tree.head || "").slice(0, 10))}</span>
            ${(tree.task_ids || []).map((id) => `<span class="badge ice mono">${escapeHtml(id)}</span>`).join("")}
          </div>
        </li>`).join("")
      : `<li class="card muted small">This workspace is not a git repository (or no worktrees yet).</li>`;

    $("#playbook-list").innerHTML = (playbooks.roles || []).map((role) => {
      const rules = (role.rules || []).filter((rule) => rule.active || rule.tag === "harmful");
      const rows = rules.length
        ? rules.map((rule) => `
          <div class="rule-row">
            <span class="tag-${escapeHtml(rule.tag)}">${rule.tag === "helpful" ? "▲" : rule.tag === "harmful" ? "▼" : "•"}</span>
            <span class="rtext">${escapeHtml(rule.rule)}</span>
            <span class="rscore">${rule.score >= 0 ? "+" : ""}${rule.score} · ${rule.tag}</span>
          </div>`).join("")
        : `<p class="muted small">No ACE rules yet. Reflections from verified outcomes land here.</p>`;
      return `
        <article class="card">
          <div class="block-head" style="margin-bottom:6px">
            <h3>${escapeHtml(role.display_name)}</h3>
            <span class="badge ok">${role.helpful} helpful</span>
            <span class="badge bad">${role.harmful} harmful</span>
          </div>
          ${rows}
        </article>`;
    }).join("");
  } catch (error) {
    $("#fleet-health").innerHTML = `<div class="card">Fleet failed to load: ${escapeHtml(error.message)}</div>`;
  }
}

async function loadDiffs() {
  try {
    const data = await api("/api/diffs");
    $("#diff-status").textContent = data.status || "working tree clean";
    $("#diff-view").textContent = data.diff || "No diff yet.";
  } catch (error) {
    $("#diff-status").textContent = `Diff failed: ${error.message}`;
  }
}

/* ------------------------------------------------------------------ boot */
function initChrome() {
  $$(".nav-btn").forEach((btn) => btn.addEventListener("click", () => setView(btn.dataset.view)));
  $("#refresh-board").addEventListener("click", loadBoard);
  $("#refresh-fleet").addEventListener("click", loadFleet);
  $("#approval-list").addEventListener("click", (event) => {
    const target = event.target.closest("button");
    if (!target) return;
    if (target.dataset.approve) decide(target.dataset.approve, "approve");
    if (target.dataset.reject) decide(target.dataset.reject, "reject");
  });

  $("#ptt-button").addEventListener("click", toggleRecording);
  $("#barge-button").addEventListener("click", () => {
    stopAudioPlayback();
    sendBoardroom({ type: "barge_in" });
    if (state.recording && state.recorder) {
      try { state.recorder.stop(); } catch (_) { /* ignore */ }
    }
  });
  $("#text-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = $("#text-input");
    const text = input.value.trim();
    if (!text) return;
    if (sendBoardroom({ type: "text", text })) {
      input.value = "";
    }
  });
  $("#end-meeting").addEventListener("click", () => {
    const button = $("#end-meeting");
    button.disabled = true;
    $("#meet-result").textContent = "Compiling sprint contract…";
    const sent = sendBoardroom({ type: "end_meeting" });
    if (!sent) { button.disabled = false; }
    setTimeout(() => { button.disabled = false; }, 15000);
  });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  renderFloor();
  renderTranscript();
  renderFeed();
  connectEvents();
  loadBoard();
}

document.addEventListener("DOMContentLoaded", initChrome);
