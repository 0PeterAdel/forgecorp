// Exhaustive all-modes Playwright QA, break-ui stress-test, and multi-viewport matrix for ORX.
// Usage: node scripts/verify_all_modes.mjs http://127.0.0.1:8080
import { createRequire } from "node:module";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const baseUrl = (process.argv[2] || "http://127.0.0.1:8080").replace(/\/$/, "");
const playwrightPath = process.env.FORGECORP_PLAYWRIGHT_PATH
  || path.join(os.homedir(), ".local/share/mise/installs/playwright/1.66.1/node_modules/playwright");
const require = createRequire(import.meta.url);
const { chromium } = require(playwrightPath);

const SHOTS = {
  laptopBoardroom: "/tmp/orx-qa-laptop-boardroom-1280x720.png",
  laptopProviders: "/tmp/orx-qa-laptop-providers-1280x720.png",
  rtlBoardroom: "/tmp/orx-qa-rtl-boardroom-1440x900.png",
  rtlProviders: "/tmp/orx-qa-rtl-providers-1440x900.png",
  mobileBoardroom: "/tmp/orx-qa-mobile-boardroom-390x844.png",
  mobileIntegrationsHub: "/tmp/orx-qa-mobile-integrations-hub-390x844.png",
  obsidianMinimal: "/tmp/orx-qa-obsidian-minimal-1440x900.png",
  emeraldClouds: "/tmp/orx-qa-emerald-clouds-1440x900.png",
  boardroomSpotlight: "/tmp/orx-qa-boardroom-spotlight-1440x900.png",
  boardroomBridge: "/tmp/orx-qa-boardroom-bridge-1440x900.png",
};

function findCachedChromium() {
  const cacheDir = path.join(os.homedir(), ".cache", "ms-playwright");
  let entries = [];
  try {
    entries = fs.readdirSync(cacheDir).sort().reverse();
  } catch {
    return null;
  }
  for (const prefix of ["chromium_headless_shell-", "chromium-"]) {
    for (const entry of entries) {
      if (!entry.startsWith(prefix)) continue;
      for (const rel of ["chrome-headless-shell-linux64/chrome-headless-shell", "chrome-linux/chrome", "chrome-linux64/chrome"]) {
        const candidate = path.join(cacheDir, entry, rel);
        if (fs.existsSync(candidate)) return candidate;
      }
    }
  }
  return null;
}

const report = {
  ok: true,
  url: baseUrl,
  consoleErrors: [],
  pageErrors: [],
  failedRequests: [],
  httpErrors: [],
  expectedHttpErrors: [],
  matrix: {},
  screenshots: [],
};

let allowExpected4xx = false;
function track(page, label) {
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      const txt = msg.text();
      if (allowExpected4xx && /status of 400|Failed to load resource/i.test(txt)) return;
      report.consoleErrors.push(`[${label}] ${txt}`);
    }
  });
  page.on("pageerror", (err) => report.pageErrors.push(`[${label}] ${String(err)}`));
  page.on("requestfailed", (req) => {
    const errText = req.failure()?.errorText || "";
    if (/ERR_ABORTED/i.test(errText)) return;
    report.failedRequests.push({ page: label, url: req.url(), error: errText });
  });
  page.on("response", (res) => {
    if (res.status() >= 400) {
      const entry = { page: label, url: res.url(), status: res.status() };
      if (allowExpected4xx && res.status() === 400) report.expectedHttpErrors.push(entry);
      else report.httpErrors.push(entry);
    }
  });
}

async function shot(page, file) {
  await page.screenshot({ path: file, fullPage: false });
  report.screenshots.push(file);
}

async function checkTopbarOverlap(page) {
  return page.evaluate(() => {
    const topbar = document.querySelector(".topbar");
    const badge = document.querySelector(".topbar .workspace-badge");
    const toggle = document.querySelector(".topbar .drawer-toggle");
    if (!topbar || !badge || !toggle) return { ok: true, skipped: true };
    const b = badge.getBoundingClientRect();
    const t = toggle.getBoundingClientRect();
    const overlap = !(b.right <= t.left + 0.5 || b.left >= t.right - 0.5 || b.bottom <= t.top + 0.5 || b.top >= t.bottom - 0.5);
    const dir = getComputedStyle(topbar).direction;
    const gap = dir === "rtl" ? Math.round(b.left - t.right) : Math.round(t.left - b.right);
    return {
      ok: !overlap,
      dir,
      gap,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
}

async function checkRowHeights(page, selector) {
  return page.evaluate((sel) => {
    const els = [...document.querySelectorAll(sel)].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    });
    const byRow = new Map();
    for (const el of els) {
      const r = el.getBoundingClientRect();
      const rowKey = Math.round(r.top / 10) * 10;
      if (!byRow.has(rowKey)) byRow.set(rowKey, []);
      byRow.get(rowKey).push(r.height);
    }
    let maxDiff = 0;
    for (const heights of byRow.values()) {
      if (heights.length >= 2) maxDiff = Math.max(maxDiff, Math.max(...heights) - Math.min(...heights));
    }
    return { count: els.length, rows: byRow.size, maxDiff: Number(maxDiff.toFixed(2)), ok: maxDiff <= 1 };
  }, selector);
}

async function checkBrokenImagesAndSelects(page) {
  return page.evaluate(() => {
    const imgs = [...document.querySelectorAll("img")].filter((img) => img.getBoundingClientRect().width > 0);
    const broken = imgs
      .filter((img) => !img.complete || img.naturalWidth <= 0)
      .map((img) => img.getAttribute("src"));
    return {
      imgCount: imgs.length,
      brokenCount: broken.length,
      broken,
      nativeSelects: document.querySelectorAll("select").length,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
}

async function measureJitter(page, selectors, durationMs = 8000) {
  await page.waitForTimeout(450);
  const res = await page.evaluate(async ({ sels, dur }) => {
    const getRects = () => sels.map((sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.left, y: r.top, w: r.width, h: r.height };
    });
    const base = getRects();
    const max = sels.map(() => ({ dx: 0, dy: 0, dw: 0, dh: 0 }));
    let frames = 0;
    const end = performance.now() + dur;
    while (performance.now() < end) {
      await new Promise((resolve) => setTimeout(resolve, 250));
      const cur = getRects();
      frames += 1;
      for (let i = 0; i < sels.length; i += 1) {
        if (!base[i] || !cur[i]) continue;
        max[i].dx = Math.max(max[i].dx, Math.abs(cur[i].x - base[i].x));
        max[i].dy = Math.max(max[i].dy, Math.abs(cur[i].y - base[i].y));
        max[i].dw = Math.max(max[i].dw, Math.abs(cur[i].w - base[i].w));
        max[i].dh = Math.max(max[i].dh, Math.abs(cur[i].h - base[i].h));
      }
    }
    const items = sels.map((selector, i) => ({
      selector,
      frames,
      ...Object.fromEntries(Object.entries(max[i]).map(([k, v]) => [k, Number(v.toFixed(2))])),
      ok: Boolean(base[i]) && Object.values(max[i]).every((v) => v === 0),
    }));
    const maxDelta = items.reduce((acc, item) => Math.max(acc, item.dx, item.dy, item.dw, item.dh), 0);
    return { ok: items.every((item) => item.ok), maxDelta, items };
  }, { sels: selectors, dur: durationMs });
  return res;
}

const executablePath = process.env.FORGECORP_CHROMIUM_EXEC || findCachedChromium();
const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });

try {
  // =========================================================================
  // 1. DESKTOP WIDE (1440x900) — Visual Identity, Boardroom, Providers, Hub
  // =========================================================================
  const deskCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await deskCtx.newPage();
  track(page, "desktop1440");
  await page.goto(baseUrl, { waitUntil: "networkidle" });
  await page.waitForSelector(".app-shell", { timeout: 10000 });
  // Ensure fresh clean state: start a new chat thread on Home.
  await page.locator('.desktop-rail .rail-btn[aria-label="New thread"]').click();
  await page.waitForSelector(".home .hero-logo", { timeout: 10000 });

  // --- 1A. Visual Identity Matrix (4 Accents x 6 Scenes x Ambient x Drawer)
  const themeResults = { accents: {}, scenes: {}, ambient: {}, drawer: {}, orxLogoOk: false };
  await page.locator(".drawer-tab", { hasText: "Customize" }).click();
  await page.waitForSelector(".customize-section .swatch", { timeout: 6000 });
  for (const [label, key] of [["Ice Cyan", "ice"], ["Ocean", "ocean"], ["Emerald", "emerald"], ["Obsidian", "obsidian"]]) {
    await page.locator(".swatch", { hasText: label }).click();
    await page.waitForTimeout(100);
    const active = await page.evaluate(() => document.documentElement.dataset.accent);
    themeResults.accents[key] = active === key;
    if (key === "emerald") {
      await page.locator(".scene-option", { hasText: "Clouds" }).click();
      await page.waitForTimeout(250);
      await shot(page, SHOTS.emeraldClouds);
    }
  }
  for (const [label, key] of [["Clouds", "clouds"], ["Orbital", "orbital"], ["Aurora", "aurora"], ["Dusk", "dusk"], ["Starfield", "starfield"], ["Minimal", "minimal"]]) {
    await page.locator(".scene-option", { hasText: label }).click();
    await page.waitForTimeout(120);
    const active = await page.evaluate(() => document.documentElement.dataset.scene);
    themeResults.scenes[key] = active === key;
    if (key === "minimal") {
      await page.locator(".swatch", { hasText: "Obsidian" }).click();
      await page.waitForTimeout(200);
      await shot(page, SHOTS.obsidianMinimal);
    }
  }
  const ambBtn = page.locator('button[aria-label="Ambient backdrop"]');
  await ambBtn.click();
  themeResults.ambient.off = await page.evaluate(() => document.documentElement.dataset.ambient === "off");
  await ambBtn.click();
  themeResults.ambient.on = await page.evaluate(() => document.documentElement.dataset.ambient === "on");
  // Restore defaults: Ice Cyan + Clouds.
  await page.locator(".swatch", { hasText: "Ice Cyan" }).click();
  await page.locator(".scene-option", { hasText: "Clouds" }).click();
  // Drawer tabs + collapse/expand.
  await page.locator(".drawer-tab", { hasText: "Tokens & Fleet" }).click();
  await page.waitForSelector(".ladder-card", { timeout: 8000 });
  themeResults.drawer.tokensTab = true;
  await page.locator(".drawer-tab", { hasText: "Overview" }).click();
  await page.waitForSelector(".metric-block", { timeout: 6000 });
  themeResults.drawer.overviewTab = true;
  await page.locator(".topbar .drawer-toggle").click();
  await page.waitForFunction(() => !document.querySelector(".drawer.open"), null, { timeout: 4000 });
  themeResults.drawer.collapseOk = true;
  await page.locator(".topbar .drawer-toggle").click();
  await page.waitForSelector(".drawer.open", { timeout: 4000 });
  themeResults.drawer.expandOk = true;
  themeResults.orxLogoOk = await page.evaluate(() => Boolean(document.querySelector(".home .hero-logo")));
  themeResults.homeCheck = await checkBrokenImagesAndSelects(page);
  report.matrix.themes = themeResults;

  // --- 1B. ModelSelector search & Home thread lifecycle
  await page.locator(".model-pill").click();
  await page.waitForSelector(".model-pop .model-row", { timeout: 8000 });
  const modelSearchOk = (await page.locator(".model-pop .model-row").count()) >= 3;
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.querySelector(".model-pop"), null, { timeout: 4000 });
  report.matrix.home = { modelSearchOk, topbar: await checkTopbarOverlap(page) };

  // --- 1C. Boardroom: Gallery/Spotlight, logo-only pills, @mention EN+AR, dock, mute, decisions, compile, bridge
  await page.locator('.desktop-rail .rail-btn[aria-label="Boardroom"]').click();
  await page.waitForSelector(".boardroom-stage", { timeout: 8000 });
  await page.waitForFunction(() => document.querySelectorAll('.floor .persona:not([data-role="founder"])').length === 5, null, { timeout: 8000 });
  await page.waitForFunction(() => document.querySelector(".stage-head .led")?.classList.contains("ok"), null, { timeout: 10000 });
  await page.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".floor .tile-provider-pill img.brand-logo")];
    return imgs.length === 5 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 10000 });

  // Always reset to a clean boardroom meeting first.
  await page.locator(".meet-dock .reset-btn").click();
  await page.waitForSelector(".agenda-card", { timeout: 6000 });

  const brChecks = {};
  brChecks.galleryRows = await checkRowHeights(page, ".floor.meet-gallery .meet-tile");
  brChecks.pills = await page.evaluate(() => {
    const pills = [...document.querySelectorAll(".floor .tile-provider-pill")];
    return {
      count: pills.length,
      logoOnly: pills.every((p) => p.textContent?.trim() === ""),
      withTooltip: pills.every((p) => Boolean(p.getAttribute("title"))),
      broken: pills.filter((p) => {
        const img = p.querySelector("img.brand-logo");
        return !img || !img.complete || img.naturalWidth <= 0;
      }).length,
    };
  });
  brChecks.captionsGapPx = await page.evaluate(() => {
    const g = document.querySelector(".floor.meet-gallery")?.getBoundingClientRect();
    const c = document.querySelector('[data-testid="captions-bar"]')?.getBoundingClientRect();
    return g && c ? Math.round(c.top - g.bottom) : null;
  });

  // Pin @CTO into Spotlight, screenshot, unpin back to Gallery.
  await page.locator('.floor .meet-tile[data-role="cto"]').click();
  await page.waitForSelector('.floor[data-layout="spotlight"]', { timeout: 4000 });
  await page.waitForTimeout(250);
  brChecks.spotlightOk = await page.evaluate(() => {
    const main = document.querySelector(".meet-spotlight-main .meet-tile");
    const strip = document.querySelectorAll(".meet-filmstrip .meet-tile").length;
    return Boolean(main) && strip === 5 && document.documentElement.scrollWidth <= window.innerWidth;
  });
  await shot(page, SHOTS.boardroomSpotlight);
  await page.locator('.meet-spotlight-main .meet-tile').click();
  await page.waitForSelector('.floor[data-layout="gallery"]', { timeout: 4000 });

  // Control Dock toggles: STT lang EN->AR->EN, TTS mute->unmute, CC off->on, Stop/Interrupt, Mic graceful click.
  await page.locator('[data-testid="stt-lang-toggle"]').click();
  brChecks.sttAr = (await page.locator('[data-testid="stt-lang-toggle"]').textContent())?.trim() === "AR";
  await page.locator('[data-testid="stt-lang-toggle"]').click();
  brChecks.sttEn = (await page.locator('[data-testid="stt-lang-toggle"]').textContent())?.trim() === "EN";

  await page.locator('[data-testid="tts-toggle"]').click();
  brChecks.ttsMuted = (await page.locator('[data-testid="tts-toggle"]').getAttribute("aria-pressed")) === "false";
  await page.locator('[data-testid="tts-toggle"]').click();
  brChecks.ttsUnmuted = (await page.locator('[data-testid="tts-toggle"]').getAttribute("aria-pressed")) === "true";

  await page.locator('[data-testid="cc-toggle"]').click();
  await page.waitForFunction(() => !document.querySelector('[data-testid="captions-bar"]'), null, { timeout: 3000 });
  await page.locator('[data-testid="cc-toggle"]').click();
  await page.waitForSelector('[data-testid="captions-bar"]', { timeout: 3000 });
  brChecks.ccToggleOk = true;

  await page.locator(".interrupt-btn").click();
  brChecks.interruptOk = true;

  // Per-participant Mute/Unmute toggle on @QA tile.
  await page.locator('[data-testid="tile-mute-qa"]').click();
  await page.waitForFunction(() => document.querySelector('.meet-tile[data-role="qa"] .persona-status')?.textContent?.trim() === "Muted", null, { timeout: 4000 });
  brChecks.participantMuteOn = true;
  await page.locator('[data-testid="tile-mute-qa"]').click();
  await page.waitForFunction(() => document.querySelector('.meet-tile[data-role="qa"] .persona-status')?.textContent?.trim() !== "Muted", null, { timeout: 4000 });
  brChecks.participantMuteOff = true;

  // @mention autocomplete keyboard flow (ArrowDown + Enter) + fast direct mentions (EN + AR).
  await page.locator(".composer-input").fill("@");
  await page.waitForSelector('[data-testid="mention-popover"]', { timeout: 4000 });
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  const inserted = await page.locator(".composer-input").inputValue();
  brChecks.mentionKeyboardInsert = inserted.startsWith("@") && inserted.includes(" ");

  const sendTurn = async (prompt) => {
    const before = await page.locator(".msg.assistant").count();
    await page.locator(".composer-input").fill(prompt);
    const t0 = Date.now();
    await page.locator(".send-btn").click();
    await page.waitForFunction((prev) => {
      const assistants = document.querySelectorAll(".msg.assistant").length;
      return assistants > prev && !document.querySelector(".msg .thinking");
    }, before, { timeout: 15000 });
    return Date.now() - t0;
  };
  brChecks.turnCtoMs = await sendTurn("@cto give a 1-sentence architecture status.");
  brChecks.turnMultiMs = await sendTurn("@frontend @qa confirm button alignment and tests.");
  brChecks.turnArabicMs = await sendTurn("@معماري ما هي الخطوة القادمة في السبرنت؟");

  // Decisions panel: switch Floor Coordinator via GlassSelect (then restore), compile sprint & check unique task IDs.
  await page.locator('[data-testid="decisions-toggle"]').click();
  await page.waitForSelector('[data-testid="compile-sprint-btn"]', { timeout: 4000 });
  await page.locator(".coordinator-box .glass-select-trigger").click();
  await page.waitForSelector('.glass-select-menu [role="option"]', { timeout: 4000 });
  await page.locator('.glass-select-menu [role="option"]', { hasText: "Groq" }).click();
  await page.waitForTimeout(200);
  // Restore Auto Fast-Lane cleanly.
  await page.locator(".coordinator-box .glass-select-trigger").click();
  await page.waitForSelector('.glass-select-menu [role="option"]', { timeout: 4000 });
  await page.locator('.glass-select-menu [role="option"]', { hasText: "Auto Fast-Lane" }).click();
  await page.waitForTimeout(150);
  brChecks.coordinatorSelectOk = true;

  // Compile sprint via REST button.
  const compileRespPromise = page.waitForResponse((r) => r.url().includes("/api/boardroom/compile-sprint") && r.request().method() === "POST", { timeout: 15000 });
  await page.locator('[data-testid="compile-sprint-btn"]').click();
  const compileResp = await compileRespPromise;
  const compileJson = await compileResp.json();
  const compiledIds = (compileJson?.card?.plan?.tasks || []).map((t) => t.task_id);
  brChecks.compileSprint = {
    status: compileResp.status(),
    tasks: compiledIds.length,
    uniqueIds: new Set(compiledIds).size === compiledIds.length,
  };

  // Google Meet / Zoom Bridge Modal: logos, invalid URL validation, Meet attach, Zoom attach, PipeWire, unlink.
  await page.locator('[data-testid="bridge-toggle"]').click();
  await page.waitForSelector(".bridge-modal", { timeout: 6000 });
  await page.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".bridge-modal img.brand-logo")];
    return imgs.length >= 2 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 6000 });

  allowExpected4xx = true;
  await page.locator("#bridge-url-input").fill("https://example.com/bad");
  await page.locator(".bridge-modal button", { hasText: "Attach" }).click();
  await page.waitForSelector(".bridge-modal .form-error", { timeout: 5000 });
  brChecks.bridgeInvalidRejected = true;
  allowExpected4xx = false;

  await page.locator("#bridge-url-input").fill("https://meet.google.com/abc-defg-hij");
  await page.locator(".bridge-modal button", { hasText: "Attach" }).click();
  await page.waitForFunction(() => document.querySelector(".bridge-status-wrap")?.textContent?.includes("Linked"), null, { timeout: 5000 });
  await shot(page, SHOTS.boardroomBridge);
  await page.locator("#bridge-url-input").fill("https://zoom.us/j/1234567890");
  await page.locator(".bridge-modal button", { hasText: "Attach" }).click();
  await page.waitForFunction(() => document.querySelector(".bridge-brand-card.is-linked")?.textContent?.includes("Zoom"), null, { timeout: 5000 });
  brChecks.bridgeMeetAndZoomOk = true;
  brChecks.bridgePipewireOk = (await page.locator(".bridge-modal").textContent())?.includes("pactl load-module") ?? false;
  await page.locator(".bridge-modal button", { hasText: "Unlink" }).click();
  await page.waitForFunction(() => document.querySelector(".bridge-status-wrap")?.textContent?.includes("Not linked"), null, { timeout: 5000 });
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.querySelector(".bridge-modal"), null, { timeout: 4000 });

  report.matrix.boardroom = brChecks;

  // --- 1D. Providers & Agents Control Plane
  await page.locator('.desktop-rail .rail-btn[aria-label="Providers"]').click();
  await page.waitForSelector(".providers-view .prov-card", { timeout: 10000 });
  const provChecks = {};
  provChecks.rowsSearch = await checkRowHeights(page, '.providers-view [data-provider-section="search"] .prov-card');
  provChecks.rowsModels = await checkRowHeights(page, '.providers-view [data-provider-section="models"] .prov-card');
  provChecks.media = await checkBrokenImagesAndSelects(page);

  // Status filter pills.
  for (const label of ["Healthy", "Issues", "Disabled", "All"]) {
    await page.locator(".prov-filterbar button", { hasText: new RegExp(`^${label}`) }).first().click();
    await page.waitForTimeout(80);
  }
  provChecks.statusFiltersOk = true;

  // Export sanitization check via API.
  const exportRes = await page.evaluate(async () => {
    const res = await fetch("/api/providers/export");
    const txt = await res.text();
    return { status: res.status, hasRawOrx: /orx_[A-Za-z0-9]{16,}/.test(txt) };
  });
  provChecks.exportSanitized = exportRes.status === 200 && !exportRes.hasRawOrx;

  // Add key modal: 3 tabs + Hide added + Paste several + dummy BYOK lifecycle -> delete.
  await page.locator(".add-key-btn").click();
  await page.waitForSelector(".glass-modal .prov-modal-tabs", { timeout: 6000 });
  await page.locator('.prov-modal-tabs button', { hasText: "Import file" }).click();
  await page.waitForTimeout(150);
  await page.locator('.prov-modal-tabs button', { hasText: "Custom endpoint" }).click();
  await page.waitForTimeout(150);
  await page.locator('.prov-modal-tabs button', { hasText: "Provider key" }).click();
  await page.waitForTimeout(150);
  await page.locator('button[aria-label="Hide added providers"], input[aria-label="Hide added providers"]').first().click();
  await page.locator('button[aria-label="Hide added providers"], input[aria-label="Hide added providers"]').first().click();
  provChecks.addKeyModalTabsOk = true;

  const dummySecret = "dummy_qa_example_key_123456";
  await page.locator(".glass-modal .prov-picker-item", { hasText: "Mistral" }).first().click().catch(() => {});
  await page.locator('.glass-modal input[type="password"], .glass-modal input[aria-label*="API key"]').first().fill(dummySecret);
  const addKeyRespP = page.waitForResponse((r) => r.url().endsWith("/api/providers/keys") && r.request().method() === "POST", { timeout: 8000 });
  await page.locator(".add-key-submit").click();
  const addKeyResp = await addKeyRespP;
  const addedPayload = await addKeyResp.json();
  const addedKeyId = addedPayload?.key?.id;
  await page.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 6000 });
  provChecks.keyAdded = addKeyResp.status() === 200 || addKeyResp.status() === 201;
  provChecks.noRawSecretInDom = !(await page.locator("body").textContent())?.includes(dummySecret);

  // Clean up test key via API right after verifying.
  if (addedKeyId) {
    const delStatus = await page.evaluate(async (kid) => {
      const r = await fetch(`/api/providers/keys/${kid}`, { method: "DELETE" });
      return r.status;
    }, addedKeyId);
    provChecks.keyCleanedUp = delStatus === 200;
  }

  // Agents tab: 23 official logos, equal heights, Unified key Show/Hide, Claude Code mapping modal.
  await page.locator('.prov-tab[data-tab="agents"]').click();
  await page.waitForSelector(".agent-card", { timeout: 10000 });
  await page.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".agents-panel .agent-card img.brand-logo")];
    return imgs.length === 23 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 12000 });
  provChecks.agentsRows = await checkRowHeights(page, ".agent-card");
  provChecks.agentsMedia = await checkBrokenImagesAndSelects(page);
  await page.locator('.agent-card[data-agent-slug="claude-code"] .claude-mapping-btn').click();
  await page.waitForSelector(".glass-modal .anthropic-card", { timeout: 6000 });
  provChecks.claudeMappingGlassSelects = await page.locator(".glass-modal .anthropic-alias-row .glass-select").count();
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 4000 });
  report.matrix.providers = provChecks;

  // --- 1E. Integrations Hub & Unified /mcp Gateway
  await page.locator('.desktop-rail .rail-btn[aria-label="Integrations"]').click();
  await page.waitForSelector(".mcp-gate-bar", { timeout: 10000 });
  const intChecks = {};

  // Connect Agents modal: 8 agent logos + Escape.
  await page.locator('.mcp-gate-bar button', { hasText: "Connect Agents" }).click();
  await page.waitForSelector(".glass-modal", { timeout: 6000 });
  await page.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".glass-modal img.brand-logo")];
    return imgs.length >= 8 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 8000 });
  intChecks.connectAgentsLogos = await page.locator(".glass-modal img.brand-logo").count();
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 4000 });

  // + Custom MCP modal: GlassSelect transport menu z-index > modal backdrop z-index.
  await page.locator('.mcp-gate-bar button', { hasText: "Custom MCP" }).click();
  await page.waitForSelector(".glass-modal .glass-select-trigger", { timeout: 6000 });
  await page.locator(".glass-modal .glass-select-trigger").first().click();
  await page.waitForSelector(".glass-select-menu", { timeout: 4000 });
  intChecks.mcpTransportZOk = await page.evaluate(() => {
    const backdrop = document.querySelector(".glass-modal-backdrop");
    const m = Number(getComputedStyle(backdrop).zIndex || 0);
    const s = Number(getComputedStyle(document.querySelector(".glass-select-menu")).zIndex || 0);
    return s > m;
  });
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 4000 });

  // Apps & MCP Hub tab: search + nonexistent empty state + category + kind + Load more + connect/mcp/disconnect lifecycle.
  await page.locator('.int-tab[data-tab="hub"]').click();
  await page.waitForSelector(".catalog-card", { timeout: 10000 });
  await page.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".catalog-card img.brand-logo-app")];
    return imgs.length >= 10 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 10000 });
  intChecks.hubMedia = await checkBrokenImagesAndSelects(page);
  intChecks.hubRows = await checkRowHeights(page, ".catalog-card");

  const searchInput = page.locator('.catalog-search-input, input[placeholder*="Search"]').first();
  await searchInput.fill("nonexistent-xyz-empty-state");
  await page.waitForTimeout(450);
  intChecks.emptySearchCards = await page.locator(".catalog-card").count();
  await searchInput.fill("memory");
  await page.waitForSelector('.catalog-card[data-connector="memory"]', { timeout: 6000 });
  await searchInput.fill("");
  await page.waitForTimeout(450);

  // Category & Kind pills.
  await page.locator('.cat-pill', { hasText: "Databases" }).first().click();
  await page.waitForTimeout(350);
  await page.locator('.cat-pill', { hasText: "All" }).first().click();
  await page.waitForTimeout(350);
  await page.locator('[data-kind-filter="mcp"]').click();
  await page.waitForTimeout(350);
  await page.locator('[data-kind-filter="all"]').click();
  await page.waitForTimeout(350);

  const beforeLoadMore = await page.locator(".catalog-card").count();
  const loadMoreBtn = page.locator("button", { hasText: "Load more" });
  if (await loadMoreBtn.count()) {
    await loadMoreBtn.click();
    await page.waitForFunction((prev) => document.querySelectorAll(".catalog-card").length > prev, beforeLoadMore, { timeout: 6000 });
  }
  intChecks.loadMoreIncreased = (await page.locator(".catalog-card").count()) > beforeLoadMore;

  // Connect zero-config 'memory' app -> test live POST /mcp -> disconnect cleanly.
  const connRes = await page.evaluate(async () => {
    const r = await fetch("/api/integrations/connect/memory", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}) });
    return r.status;
  });
  intChecks.connectMemoryStatus = connRes;
  const mcpCheck = await page.evaluate(async () => {
    const keyRes = await fetch("/api/providers/unified-key/reveal", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const keyData = await keyRes.json();
    const hdr = { "Content-Type": "application/json", Authorization: `Bearer ${keyData.key}` };
    const init = await fetch("/mcp", { method: "POST", headers: hdr, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "qa-matrix", version: "1.0" } } }) });
    const list = await fetch("/mcp", { method: "POST", headers: hdr, body: JSON.stringify({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} }) });
    const listBody = await list.json();
    const call = await fetch("/mcp", { method: "POST", headers: hdr, body: JSON.stringify({ jsonrpc: "2.0", id: 3, method: "tools/call", params: { name: "orx_search_tools", arguments: { query: "memory" } } }) });
    return {
      initStatus: init.status,
      metaToolCount: listBody?.result?.tools?.length ?? 0,
      callStatus: call.status,
    };
  });
  intChecks.mcpGateway = mcpCheck;
  const discRes = await page.evaluate(async () => {
    const r = await fetch("/api/integrations/connect/memory", { method: "DELETE" });
    return r.status;
  });
  intChecks.disconnectMemoryStatus = discRes;

  // Skills tab check.
  await page.locator('.int-tab[data-tab="skills"]').click();
  await page.waitForSelector(".skill-row", { timeout: 8000 });
  intChecks.skillsCount = await page.locator(".skill-row").count();
  intChecks.skillsMedia = await checkBrokenImagesAndSelects(page);
  report.matrix.integrations = intChecks;

  // --- 1F. Core Views (Board + Worktrees) + Rapid Tab-Switching Stress Test
  await page.locator('.desktop-rail .rail-btn[aria-label="Sprint board"]').click();
  await page.waitForSelector(".kanban", { timeout: 8000 });
  await page.locator('.desktop-rail .rail-btn[aria-label="Worktrees & diffs"]').click();
  await page.waitForSelector(".worktree-grid, .empty-card", { timeout: 8000 });
  // Rapid chaos switching.
  for (const label of ["New thread", "Boardroom", "Providers", "Integrations", "Sprint board", "Worktrees & diffs", "Boardroom"]) {
    await page.locator(`.desktop-rail .rail-btn[aria-label="${label}"]`).click();
    await page.waitForTimeout(120);
  }
  await page.waitForSelector(".boardroom-stage", { timeout: 8000 });
  report.matrix.chaosSwitchOk = true;

  // --- 1G. 8-Second Anti-Jitter Check across 5 views
  const jitter = {};
  jitter.boardroom = await measureJitter(page, ['.floor.meet-gallery .meet-tile[data-role="founder"]', '.floor.meet-gallery .meet-tile[data-role="cto"]', '[data-testid="captions-bar"]', '.stage-controls.meet-dock']);
  await page.locator('.desktop-rail .rail-btn[aria-label="Providers"]').click();
  await page.waitForSelector(".prov-card", { timeout: 8000 });
  jitter.providers = await measureJitter(page, ['.prov-card[data-provider-slug="groq"]', '.prov-card[data-provider-slug="openai"]', '.drawer.open .metric-block']);
  await page.locator('.prov-tab[data-tab="agents"]').click();
  await page.waitForSelector(".agent-card", { timeout: 8000 });
  jitter.agents = await measureJitter(page, ['.agent-card[data-agent-slug="codex"]', '.agent-card[data-agent-slug="claude-code"]', '.agent-unified-bar']);
  await page.locator('.desktop-rail .rail-btn[aria-label="Integrations"]').click();
  await page.waitForSelector(".installed-card", { timeout: 8000 });
  jitter.integrations = await measureJitter(page, ['.mcp-gate-bar', '.installed-card', '.int-tabs']);
  await page.locator('.desktop-rail .rail-btn[aria-label="New thread"]').click();
  await page.waitForSelector(".home .hero-logo", { timeout: 10000 });
  await page.waitForTimeout(900);
  jitter.home = await measureJitter(page, ['.home .hero-logo', '.quick-pill', '.drawer.open .metric-block']);
  report.matrix.jitter = jitter;

  // =========================================================================
  // 2. RTL ARABIC DIRECTION MATRIX (1440x900)
  // =========================================================================
  await page.locator(".drawer-tab", { hasText: "Customize" }).click();
  await page.waitForSelector(".customize-section .segmented", { timeout: 6000 });
  await page.locator(".customize-section .segmented button", { hasText: /^RTL$/ }).click();
  await page.waitForFunction(() => document.documentElement.dir === "rtl", null, { timeout: 4000 });

  const rtlChecks = { dirSet: true, views: {} };
  await page.locator('.desktop-rail .rail-btn[aria-label="Boardroom"]').click();
  await page.waitForSelector(".floor.meet-gallery .meet-tile", { timeout: 8000 });
  await page.waitForTimeout(300);
  rtlChecks.views.boardroom = {
    topbar: await checkTopbarOverlap(page),
    tilePillOverlap: await page.evaluate(() => {
      const tiles = [...document.querySelectorAll('.floor .meet-tile:not([data-role="founder"])')];
      let overlaps = 0;
      for (const tile of tiles) {
        const id = tile.querySelector(".tile-identity")?.getBoundingClientRect();
        const pill = tile.querySelector(".tile-provider-pill")?.getBoundingClientRect();
        if (id && pill && !(id.right <= pill.left + 1 || id.left >= pill.right - 1 || id.bottom <= pill.top + 1 || id.top >= pill.bottom - 1)) {
          overlaps += 1;
        }
      }
      return overlaps;
    }),
  };
  await shot(page, SHOTS.rtlBoardroom);

  await page.locator('.desktop-rail .rail-btn[aria-label="Providers"]').click();
  await page.waitForSelector(".prov-card", { timeout: 8000 });
  await page.waitForTimeout(250);
  rtlChecks.views.providers = { topbar: await checkTopbarOverlap(page), media: await checkBrokenImagesAndSelects(page) };
  await shot(page, SHOTS.rtlProviders);

  await page.locator('.desktop-rail .rail-btn[aria-label="Integrations"]').click();
  await page.waitForSelector(".mcp-gate-bar", { timeout: 8000 });
  rtlChecks.views.integrations = { topbar: await checkTopbarOverlap(page), media: await checkBrokenImagesAndSelects(page) };

  // Restore Auto RTL cleanly.
  await page.locator(".drawer-tab", { hasText: "Customize" }).click();
  await page.locator(".customize-section .segmented button", { hasText: "Auto RTL" }).click();
  await page.waitForFunction(() => !document.documentElement.getAttribute("dir"), null, { timeout: 4000 });
  report.matrix.rtl = rtlChecks;
  await deskCtx.close();

  // =========================================================================
  // 3. COMPACT LAPTOP (1280x720)
  // =========================================================================
  const lapCtx = await browser.newContext({ viewport: { width: 1280, height: 720 } });
  const lap = await lapCtx.newPage();
  track(lap, "laptop1280");
  await lap.goto(baseUrl, { waitUntil: "networkidle" });
  await lap.waitForSelector(".app-shell", { timeout: 10000 });
  const lapChecks = {};
  await lap.locator('.desktop-rail .rail-btn[aria-label="Boardroom"]').click();
  await lap.waitForSelector(".floor.meet-gallery .meet-tile", { timeout: 8000 });
  await lap.waitForTimeout(300);
  lapChecks.boardroom = { topbar: await checkTopbarOverlap(lap), media: await checkBrokenImagesAndSelects(lap) };
  await shot(lap, SHOTS.laptopBoardroom);

  await lap.locator('.desktop-rail .rail-btn[aria-label="Providers"]').click();
  await lap.waitForSelector(".prov-card", { timeout: 8000 });
  await lap.waitForTimeout(300);
  lapChecks.providers = { topbar: await checkTopbarOverlap(lap), media: await checkBrokenImagesAndSelects(lap) };
  await shot(lap, SHOTS.laptopProviders);

  await lap.locator('.desktop-rail .rail-btn[aria-label="Integrations"]').click();
  await lap.waitForSelector(".mcp-gate-bar", { timeout: 8000 });
  lapChecks.integrations = { topbar: await checkTopbarOverlap(lap), media: await checkBrokenImagesAndSelects(lap) };
  report.matrix.laptop1280 = lapChecks;
  await lapCtx.close();

  // =========================================================================
  // 4. MOBILE (390x844)
  // =========================================================================
  const mobCtx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const mob = await mobCtx.newPage();
  track(mob, "mobile390");
  await mob.goto(baseUrl, { waitUntil: "networkidle" });
  await mob.waitForSelector(".mobile-bottom-nav", { timeout: 10000 });
  const mobChecks = {};
  await mob.locator(".mobile-bottom-nav .bottom-btn", { hasText: "Meet" }).click();
  await mob.waitForSelector(".floor .meet-tile", { timeout: 8000 });
  await mob.waitForTimeout(300);
  mobChecks.boardroom = await checkBrokenImagesAndSelects(mob);
  await shot(mob, SHOTS.mobileBoardroom);

  await mob.locator('.mobile-only[aria-label="Open navigation"]').click();
  await mob.waitForSelector(".mobile-nav-sheet", { timeout: 5000 });
  await mob.locator('.mobile-nav-sheet .rail-btn[aria-label="Integrations"]').click();
  await mob.waitForSelector(".int-tab", { timeout: 8000 });
  await mob.locator('.int-tab[data-tab="hub"]').click();
  await mob.waitForSelector(".catalog-card", { timeout: 8000 });
  await mob.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".catalog-card img.brand-logo-app")];
    return imgs.length >= 10 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 10000 });
  await mob.waitForTimeout(350);
  mobChecks.integrationsHub = await checkBrokenImagesAndSelects(mob);
  await shot(mob, SHOTS.mobileIntegrationsHub);
  report.matrix.mobile390 = mobChecks;
  await mobCtx.close();

  // =========================================================================
  // OVERALL PASS EVALUATION
  // =========================================================================
  const checks = {
    zeroConsoleErrors: report.consoleErrors.length === 0,
    zeroPageErrors: report.pageErrors.length === 0,
    zeroHttpErrors: report.httpErrors.length === 0,
    zeroFailedRequests: report.failedRequests.length === 0,
    themesOk: Object.values(themeResults.accents).every(Boolean)
      && Object.values(themeResults.scenes).every(Boolean)
      && themeResults.ambient.off && themeResults.ambient.on
      && themeResults.drawer.collapseOk && themeResults.drawer.expandOk
      && themeResults.orxLogoOk && themeResults.homeCheck.brokenCount === 0 && themeResults.homeCheck.nativeSelects === 0,
    boardroomOk: brChecks.galleryRows.ok
      && brChecks.pills.logoOnly && brChecks.pills.withTooltip && brChecks.pills.broken === 0
      && (brChecks.captionsGapPx === null || brChecks.captionsGapPx >= 6)
      && brChecks.spotlightOk && brChecks.sttAr && brChecks.sttEn && brChecks.ttsMuted && brChecks.ttsUnmuted
      && brChecks.ccToggleOk && brChecks.participantMuteOn && brChecks.participantMuteOff
      && brChecks.mentionKeyboardInsert && brChecks.compileSprint.status === 200 && brChecks.compileSprint.uniqueIds
      && brChecks.bridgeInvalidRejected && brChecks.bridgeMeetAndZoomOk && brChecks.bridgePipewireOk,
    providersOk: provChecks.rowsSearch.ok && provChecks.rowsModels.ok && provChecks.agentsRows.ok
      && provChecks.media.brokenCount === 0 && provChecks.agentsMedia.brokenCount === 0
      && provChecks.exportSanitized && provChecks.keyAdded && provChecks.noRawSecretInDom && provChecks.keyCleanedUp
      && provChecks.claudeMappingGlassSelects === 3,
    integrationsOk: intChecks.connectAgentsLogos >= 8 && intChecks.mcpTransportZOk
      && intChecks.hubMedia.brokenCount === 0 && intChecks.hubRows.ok
      && intChecks.emptySearchCards === 0 && intChecks.loadMoreIncreased
      && (intChecks.connectMemoryStatus === 200 || intChecks.connectMemoryStatus === 201) && intChecks.disconnectMemoryStatus === 200
      && intChecks.mcpGateway.initStatus === 200 && intChecks.mcpGateway.metaToolCount === 3 && intChecks.mcpGateway.callStatus === 200
      && intChecks.skillsCount >= 1 && intChecks.skillsMedia.brokenCount === 0,
    jitterOk: Object.values(jitter).every((j) => j.ok && j.maxDelta === 0),
    rtlOk: rtlChecks.views.boardroom.topbar.ok && rtlChecks.views.boardroom.tilePillOverlap === 0
      && rtlChecks.views.providers.topbar.ok && rtlChecks.views.providers.media.overflowX <= 0
      && rtlChecks.views.integrations.topbar.ok && rtlChecks.views.integrations.media.overflowX <= 0,
    laptop1280Ok: lapChecks.boardroom.topbar.ok && lapChecks.boardroom.media.overflowX <= 0
      && lapChecks.providers.topbar.ok && lapChecks.providers.media.overflowX <= 0
      && lapChecks.integrations.topbar.ok && lapChecks.integrations.media.overflowX <= 0,
    mobile390Ok: mobChecks.boardroom.overflowX <= 0 && mobChecks.boardroom.brokenCount === 0
      && mobChecks.integrationsHub.overflowX <= 0 && mobChecks.integrationsHub.brokenCount === 0,
    chaosSwitchOk: report.matrix.chaosSwitchOk === true,
  };

  report.checks = checks;
  report.ok = Object.values(checks).every(Boolean);
} catch (error) {
  report.ok = false;
  report.failure = String(error && error.stack ? error.stack : error);
} finally {
  await browser.close();
}

console.log(JSON.stringify(report, null, 2));
process.exit(report.ok ? 0 : 1);
