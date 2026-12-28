// Real-browser verification for the ForgeCorp Liquid Glass command center.
// Usage: node scripts/verify_pwa.mjs http://127.0.0.1:8787
import { createRequire } from "node:module";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const baseUrl = (process.argv[2] || "http://127.0.0.1:8787").replace(/\/$/, "");
const playwrightPath = process.env.FORGECORP_PLAYWRIGHT_PATH
  || path.join(os.homedir(), ".local/share/mise/installs/playwright/1.66.1/node_modules/playwright");
const require = createRequire(import.meta.url);
let chromium;
try {
  ({ chromium } = require(playwrightPath));
} catch (error) {
  console.error(JSON.stringify({ ok: false, error: `playwright module not found at ${playwrightPath}: ${error.message}` }));
  process.exit(2);
}

const SHOTS = {
  desktopHome: "/tmp/forgecorp-desktop-home-1440x900.png",
  desktopTooltip: "/tmp/forgecorp-desktop-tooltip-1440x900.png",
  desktopOrbital: "/tmp/forgecorp-desktop-scene-orbital-1440x900.png",
  desktopAurora: "/tmp/forgecorp-desktop-scene-aurora-1440x900.png",
  desktopBoardroom: "/tmp/forgecorp-desktop-boardroom-1440x900.png",
  desktopBoardroomClosed: "/tmp/forgecorp-desktop-boardroom-closed-1440x900.png",
  desktopBoardroomMeet: "/tmp/orx-desktop-boardroom-meet-1440x900.png",
  desktopBoardroomBridge: "/tmp/orx-desktop-boardroom-bridge-1440x900.png",
  mobileHome: "/tmp/forgecorp-mobile-home-390x844.png",
  mobileDrawer: "/tmp/forgecorp-mobile-drawer-390x844.png",
  mobileBoardroom: "/tmp/orx-mobile-boardroom-390x844.png",
  desktopProvidersOpen: "/tmp/orx-desktop-providers-1440x900.png",
  desktopProvidersDrawerClosed: "/tmp/orx-desktop-providers-drawer-closed-1440x900.png",
  desktopProvidersModalKey: "/tmp/orx-desktop-providers-modal-key-1440x900.png",
  desktopProvidersModalImport: "/tmp/orx-desktop-providers-modal-import-1440x900.png",
  desktopProvidersModalCustom: "/tmp/orx-desktop-providers-modal-custom-1440x900.png",
  desktopProvidersPool: "/tmp/orx-desktop-providers-pool-1440x900.png",
  desktopProvidersQuota: "/tmp/orx-desktop-providers-quota-1440x900.png",
  desktopProvidersUnified: "/tmp/orx-desktop-providers-unified-1440x900.png",
  desktopProvidersAnthropic: "/tmp/orx-desktop-providers-anthropic-1440x900.png",
  desktopProvidersClaudeMapping: "/tmp/orx-desktop-providers-claude-mapping-1440x900.png",
  desktopProvidersAgents: "/tmp/orx-desktop-providers-agents-1440x900.png",
  desktopIntegrationsInstalled: "/tmp/orx-desktop-integrations-installed-1440x900.png",
  desktopIntegrationsClosed: "/tmp/orx-desktop-integrations-drawer-open-1440x900.png",
  desktopIntegrationsSkills: "/tmp/orx-desktop-integrations-skills-1440x900.png",
  desktopIntegrationsMcpModal: "/tmp/orx-desktop-integrations-mcp-modal-1440x900.png",
  desktopIntegrationsConnectAgents: "/tmp/orx-desktop-integrations-connect-agents-1440x900.png",
  desktopIntegrationsHub: "/tmp/orx-desktop-integrations-hub-1440x900.png",
  mobileProviders: "/tmp/orx-mobile-providers-390x844.png",
  mobileProvidersPool: "/tmp/orx-mobile-providers-pool-390x844.png",
  mobileProvidersModal: "/tmp/orx-mobile-providers-modal-390x844.png",
  mobileProvidersModalImport: "/tmp/orx-mobile-providers-modal-import-390x844.png",
  mobileProvidersModalCustom: "/tmp/orx-mobile-providers-modal-custom-390x844.png",
  mobileProvidersQuota: "/tmp/orx-mobile-providers-quota-390x844.png",
  mobileProvidersUnified: "/tmp/orx-mobile-providers-unified-390x844.png",
  mobileProvidersAnthropic: "/tmp/orx-mobile-providers-anthropic-390x844.png",
  mobileProvidersClaudeMapping: "/tmp/orx-mobile-providers-claude-mapping-390x844.png",
  mobileProvidersAgents: "/tmp/orx-mobile-providers-agents-390x844.png",
  mobileIntegrationsInstalled: "/tmp/orx-mobile-integrations-installed-390x844.png",
  mobileIntegrationsSkills: "/tmp/orx-mobile-integrations-skills-390x844.png",
  mobileIntegrationsHub: "/tmp/orx-mobile-integrations-hub-390x844.png",
};

const report = {
  ok: true,
  url: baseUrl,
  consoleErrors: [],
  pageErrors: [],
  failedRequests: [],
  httpErrors: [],
  websockets: [],
  desktop: {},
  mobile: {},
  screenshots: [],
};

function findCachedChromium() {
  const cacheDir = path.join(os.homedir(), ".cache", "ms-playwright");
  let entries = [];
  try {
    entries = fs.readdirSync(cacheDir).sort().reverse();
  } catch (_) {
    return null;
  }
  for (const prefix of ["chromium_headless_shell-", "chromium-"]) {
    for (const entry of entries) {
      if (!entry.startsWith(prefix)) continue;
      const candidates = [
        path.join(cacheDir, entry, "chrome-headless-shell-linux64", "chrome-headless-shell"),
        path.join(cacheDir, entry, "chrome-linux", "chrome"),
        path.join(cacheDir, entry, "chrome-linux64", "chrome"),
      ];
      for (const candidate of candidates) {
        if (fs.existsSync(candidate)) return candidate;
      }
    }
  }
  return null;
}

const executablePath = process.env.FORGECORP_CHROMIUM_EXEC || findCachedChromium();
let browser;
try {
  browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
} catch (error) {
  console.error(JSON.stringify({ ok: false, error: `chromium launch failed: ${error.message}` }));
  process.exit(2);
}

function track(page, label) {
  page.on("console", (msg) => {
    if (msg.type() === "error") report.consoleErrors.push(`[${label}] ${msg.text()}`);
  });
  page.on("pageerror", (error) => report.pageErrors.push(`[${label}] ${String(error)}`));
  page.on("requestfailed", (request) => {
    report.failedRequests.push({ page: label, url: request.url(), error: request.failure()?.errorText });
  });
  page.on("response", (response) => {
    if (response.status() >= 400) report.httpErrors.push({ page: label, url: response.url(), status: response.status() });
  });
  page.on("websocket", (ws) => {
    const entry = { page: label, url: ws.url(), closed: false };
    report.websockets.push(entry);
    ws.on("close", () => { entry.closed = true; });
    ws.on("socketerror", (err) => report.pageErrors.push(`[${label}] ws error ${ws.url()}: ${err}`));
  });
}

async function shot(page, file) {
  await page.screenshot({ path: file, animations: "disabled" });
  report.screenshots.push(file);
}

async function overflowX(page) {
  return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}

async function measureJitter(page, selectors) {
  await page.waitForTimeout(800);
  const frames = 33;
  const series = selectors.map(() => []);
  for (let i = 0; i < frames; i += 1) {
    const sample = await page.evaluate((sels) => sels.map((sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const rect = el.getBoundingClientRect();
      return { x: rect.x, y: rect.y, width: rect.width, height: rect.height };
    }), selectors);
    sample.forEach((box, idx) => series[idx].push(box));
    if (i < frames - 1) await page.waitForTimeout(250);
  }
  const items = selectors.map((sel, idx) => {
    const boxes = series[idx];
    const found = boxes.filter(Boolean);
    if (found.length !== frames) {
      return { selector: sel, frames: found.length, missing: frames - found.length, dx: -1, dy: -1, dw: -1, dh: -1, ok: false };
    }
    const delta = (values) => Math.round((Math.max(...values) - Math.min(...values)) * 1000) / 1000;
    const dx = delta(found.map((b) => b.x));
    const dy = delta(found.map((b) => b.y));
    const dw = delta(found.map((b) => b.width));
    const dh = delta(found.map((b) => b.height));
    return { selector: sel, frames: found.length, dx, dy, dw, dh, ok: dx === 0 && dy === 0 && dw === 0 && dh === 0 };
  });
  const maxDelta = Math.max(0, ...items.flatMap((item) => [item.dx, item.dy, item.dw, item.dh]));
  return { ok: items.every((item) => item.ok), maxDelta, items };
}

async function checkRowHeights(page, selector, tolerance = 1) {
  return page.evaluate(({ sel, tol }) => {
    const cards = [...document.querySelectorAll(sel)].filter((el) => {
      if (el.classList.contains("expanded")) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    });
    const rows = new Map();
    for (const el of cards) {
      const r = el.getBoundingClientRect();
      const rowKey = Math.round(r.top / 8);
      if (!rows.has(rowKey)) rows.set(rowKey, []);
      rows.get(rowKey).push(r.height);
    }
    const mismatched = [];
    let maxDiff = 0;
    let multiCardRows = 0;
    for (const [rowKey, heights] of rows.entries()) {
      if (heights.length < 2) continue;
      multiCardRows += 1;
      const diff = Math.round((Math.max(...heights) - Math.min(...heights)) * 100) / 100;
      if (diff > maxDiff) maxDiff = diff;
      if (diff > tol) mismatched.push({ rowKey, count: heights.length, min: Math.min(...heights), max: Math.max(...heights), diff });
    }
    return { ok: mismatched.length === 0 && maxDiff <= tol, cards: cards.length, multiCardRows, maxDiff, mismatched };
  }, { sel: selector, tol: tolerance });
}

async function checkTopbarOverlap(page) {
  return page.evaluate(() => {
    const bar = document.querySelector(".topbar");
    const tabScroll = document.querySelector(".topbar .tab-scroll");
    const newBtn = document.querySelector('.topbar button[aria-label="New thread"]');
    const badge = document.querySelector(".topbar .workspace-badge");
    const toggle = document.querySelector(".topbar .drawer-toggle");
    if (!bar || !tabScroll || !newBtn || !badge || !toggle) {
      return { ok: false, reason: "missing topbar elements" };
    }
    const br = bar.getBoundingClientRect();
    const sr = tabScroll.getBoundingClientRect();
    const nr = newBtn.getBoundingClientRect();
    const wr = badge.getBoundingClientRect();
    const tr = toggle.getBoundingClientRect();
    const childOverflow = [...badge.querySelectorAll(".workspace-label, .workspace-profile")].some(
      (el) => el.getBoundingClientRect().right > wr.right + 1,
    );
    const tabHitsNew = sr.right > nr.left + 1;
    const badgeHitsToggle = wr.right > tr.left - 1;
    const toggleOverflow = tr.right > br.right + 1;
    const gapBadgeToggle = Math.round((tr.left - wr.right) * 100) / 100;
    return {
      ok: !tabHitsNew && !badgeHitsToggle && !childOverflow && !toggleOverflow,
      tabHitsNew,
      badgeHitsToggle,
      childOverflow,
      toggleOverflow,
      gapBadgeToggle,
    };
  });
}

try {
  /* ------------------------------------------------------------ desktop */
  const desktopContext = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    locale: "en-US",
    colorScheme: "dark",
  });
  const desktop = await desktopContext.newPage();
  track(desktop, "desktop");
  await desktop.goto(baseUrl, { waitUntil: "networkidle", timeout: 30000 });
  await desktop.waitForSelector(".composer-input", { timeout: 8000 });
  await desktop.waitForSelector(".drawer.open .metric-number", { timeout: 10000 });
  await desktop.waitForFunction(() => document.fonts?.status === "loaded", null, { timeout: 8000 }).catch(() => {});
  await desktop.waitForTimeout(900);
  if (!(await desktop.locator(".home .hero-logo").count()) || (await desktop.locator(".quick-pill").count()) !== 4) {
    await desktop.locator('.desktop-rail .rail-btn[aria-label="New thread"]').click();
    await desktop.waitForSelector(".home .hero-logo", { timeout: 8000 });
    await desktop.waitForFunction(() => document.querySelectorAll(".quick-pill").length === 4, null, { timeout: 6000 });
    await desktop.waitForTimeout(500);
  }

  const homeInfo = await desktop.evaluate(() => ({
    railVisible: Boolean(document.querySelector(".desktop-rail .rail")?.getBoundingClientRect().width),
    railButtons: document.querySelectorAll(".desktop-rail .rail-btn").length,
    bottomNavVisible: Boolean(document.querySelector(".mobile-bottom-nav")?.getBoundingClientRect().width > 0),
    drawerOpen: document.querySelector(".drawer")?.classList.contains("open"),
    drawerWidth: Math.round(document.querySelector(".drawer")?.getBoundingClientRect().width || 0),
    composerVisible: Boolean(document.querySelector(".composer")?.getBoundingClientRect().height),
    quickPills: document.querySelectorAll(".quick-pill").length,
    heroTitle: document.querySelector(".hero-logo")?.getAttribute("aria-label")?.trim(),
    heroLogoTax: document.querySelector(".hero-logo")?.tagName.toLowerCase(),
    heroLogoSrc: document.querySelector(".hero-logo")?.getAttribute("src"),
    heroLogoLoaded: Boolean(document.querySelector(".hero-logo")?.querySelector("path")),
    services: document.querySelector(".primary-info .muted")?.textContent?.trim(),
    modelPill: document.querySelector(".model-select .pill-text")?.textContent?.trim(),
    metric: document.querySelector(".metric-number")?.textContent?.trim(),
    nativeSelects: document.querySelectorAll("select").length,
    glassSelects: document.querySelectorAll(".glass-select").length,
    scrollbarWidth: getComputedStyle(document.querySelector(".canvas-body")).scrollbarWidth,
    sceneInsideCenter: document.querySelector(".center-panel")?.contains(document.querySelector(".center-scene")) === true,
    sceneParentIsCenter: document.querySelector(".center-scene")?.parentElement?.classList.contains("center-panel") === true,
    scenePosition: document.querySelector(".center-scene") ? getComputedStyle(document.querySelector(".center-scene")).position : null,
    sceneZ: document.querySelector(".center-scene") ? Number(getComputedStyle(document.querySelector(".center-scene")).zIndex) : null,
    centerPanelBg: document.querySelector(".center-panel") ? getComputedStyle(document.querySelector(".center-panel")).backgroundColor : null,
    composerFootnote: Boolean(document.querySelector(".composer-footnote")),
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));
  report.desktop.home = homeInfo;
  await shot(desktop, SHOTS.desktopHome);

  // Custom GlassSelect: portaled fixed menu, checkmark, keyboard nav, Escape.
  const modeSelect = desktop.locator('.composer .glass-select.chip .glass-select-trigger').first();
  await modeSelect.click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  await desktop.waitForTimeout(320);
  const glassSelectInfo = await desktop.evaluate(() => {
    const menu = document.querySelector(".glass-select-menu");
    const rect = menu.getBoundingClientRect();
    const style = getComputedStyle(menu);
    const parent = menu.parentElement;
    return {
      portalToBody: parent === document.body,
      insideCenterPanel: document.querySelector(".center-panel").contains(menu),
      position: style.position,
      zIndex: Number(style.zIndex),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
      options: menu.querySelectorAll(".glass-select-option").length,
      activeCheckOpacity: Number(getComputedStyle(menu.querySelector(".glass-select-option.selected .glass-select-check")).opacity),
      expanded: document.querySelector(".composer .glass-select.chip .glass-select-trigger")?.getAttribute("aria-expanded"),
    };
  });
  await desktop.keyboard.press("ArrowDown");
  await desktop.keyboard.press("Enter");
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  glassSelectInfo.afterKeyboard = (await modeSelect.textContent())?.trim();
  await modeSelect.click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  await desktop.keyboard.press("Escape");
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  glassSelectInfo.closedOnEscape = (await modeSelect.getAttribute("aria-expanded")) === "false";
  await modeSelect.click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  await desktop.locator(".glass-select-option", { hasText: "Mode: Direct Chat" }).click();
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  glassSelectInfo.restored = (await modeSelect.textContent())?.trim();
  report.desktop.glassSelect = glassSelectInfo;

  // Rail tooltips + profile popover must float above the center panel.
  const navRailBtn = desktop.locator('.desktop-rail .rail-btn[aria-label="Worktrees & diffs"]');
  const avatarBtn = desktop.locator(".desktop-rail .rail-avatar");
  const readTip = (selector) => desktop.locator(selector).evaluate((el) => {
    const style = getComputedStyle(el, "::after");
    const rect = el.getBoundingClientRect();
    return {
      content: style.content,
      opacity: Number(style.opacity),
      display: style.display,
      zIndex: Number(style.zIndex),
      width: parseFloat(style.width) || 0,
      leftOffset: parseFloat(style.left) || 0,
      railZ: Number(getComputedStyle(el.closest(".desktop-rail")).zIndex),
      centerZ: Number(getComputedStyle(document.querySelector(".center-panel")).zIndex),
      buttonRight: Math.round(rect.right),
    };
  });
  await navRailBtn.hover();
  await desktop.waitForTimeout(380);
  const navTip = await readTip('.desktop-rail .rail-btn[aria-label="Worktrees & diffs"]');
  await avatarBtn.hover();
  await desktop.waitForTimeout(380);
  const avatarTip = await readTip(".desktop-rail .rail-avatar");
  await avatarBtn.click();
  await desktop.waitForSelector(".profile-pop", { timeout: 4000 });
  await desktop.waitForTimeout(280);
  const avatarTipOpen = await readTip(".desktop-rail .rail-avatar");
  await navRailBtn.hover();
  await desktop.waitForTimeout(380);
  const popInfo = await desktop.evaluate(() => {
    const pop = document.querySelector(".profile-pop");
    const style = getComputedStyle(pop);
    const rect = pop.getBoundingClientRect();
    const center = document.querySelector(".center-panel").getBoundingClientRect();
    const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
    const navBtn = document.querySelector('.desktop-rail .rail-btn[aria-label="Worktrees & diffs"]');
    const tipStyle = getComputedStyle(navBtn, "::after");
    const tipRect = navBtn.getBoundingClientRect();
    return {
      left: Math.round(rect.left), top: Math.round(rect.top),
      right: Math.round(rect.right), bottom: Math.round(rect.bottom),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
      zIndex: Number(style.zIndex),
      opacity: Number(style.opacity),
      topMostAtCenter: Boolean(hit && pop.contains(hit)),
      navTipOpacity: Number(tipStyle.opacity),
      navTipContent: tipStyle.content,
      navTipZ: Number(tipStyle.zIndex),
      navTipLeft: Math.round(tipRect.right + (parseFloat(tipStyle.left) || 0)),
      centerZ: Number(getComputedStyle(document.querySelector(".center-panel")).zIndex),
      railZ: Number(getComputedStyle(document.querySelector(".desktop-rail")).zIndex),
      avatarExpanded: document.querySelector(".desktop-rail .rail-avatar")?.getAttribute("aria-expanded"),
      overlapsCenter: rect.right > center.left && rect.bottom > center.top,
    };
  });
  await shot(desktop, SHOTS.desktopTooltip);
  await avatarBtn.click();
  await desktop.waitForFunction(() => !document.querySelector(".profile-pop"), null, { timeout: 4000 });
  report.desktop.tooltip = { navTip, avatarTip, avatarTipOpen, popover: popInfo };

  // Model & harness selector: opens a live searchable catalog and closes with Escape.
  await desktop.locator(".model-pill").click();
  await desktop.waitForSelector(".model-pop .model-row", { timeout: 8000 });
  const modelList = await desktop.evaluate(() => ({
    rows: document.querySelectorAll(".model-pop .model-row").length,
    harnessTabs: document.querySelectorAll(".model-pop .harness-tabs .mini-chip").length,
    source: document.querySelector(".model-pop .pop-head strong")?.textContent?.trim(),
  }));
  await desktop.keyboard.press("Escape");
  await desktop.waitForFunction(() => !document.querySelector(".model-pop"), null, { timeout: 4000 });
  report.desktop.modelPicker = modelList;

  // Customize tab: real accent switch persisted to localStorage.
  await desktop.locator('.drawer-tab', { hasText: "Customize" }).click();
  await desktop.waitForSelector(".customize-section .swatch", { timeout: 6000 });
  const swatches = await desktop.locator(".swatch").count();
  await desktop.locator(".swatch", { hasText: "Emerald" }).click();
  await desktop.waitForFunction(() => document.documentElement.dataset.accent === "emerald", null, { timeout: 4000 });
  const storedAccent = await desktop.evaluate(() => JSON.parse(localStorage.getItem("forgecorp.ui.v1") || "{}").accent);
  await desktop.locator(".swatch", { hasText: "Ice Cyan" }).click();
  await desktop.waitForFunction(() => document.documentElement.dataset.accent === "ice", null, { timeout: 4000 });

  // Background scene picker: four scenes, persisted to localStorage, applied to <html>.
  const sceneInfo = { buttons: await desktop.locator(".scene-option").count() };
  await desktop.locator(".scene-option", { hasText: "Orbital" }).click();
  await desktop.waitForFunction(() => document.documentElement.dataset.scene === "orbital", null, { timeout: 4000 });
  sceneInfo.storedOrbital = await desktop.evaluate(() => JSON.parse(localStorage.getItem("forgecorp.ui.v1") || "{}").scene);
  await desktop.waitForTimeout(650);
  await shot(desktop, SHOTS.desktopOrbital);
  await desktop.locator(".scene-option", { hasText: "Aurora" }).click();
  await desktop.waitForFunction(() => document.documentElement.dataset.scene === "aurora", null, { timeout: 4000 });
  await desktop.waitForTimeout(650);
  await shot(desktop, SHOTS.desktopAurora);
  await desktop.locator(".scene-option", { hasText: "Clouds" }).click();
  await desktop.waitForFunction(() => document.documentElement.dataset.scene === "clouds", null, { timeout: 4000 });
  report.desktop.scenes = sceneInfo;

  // Tokens & Fleet tab: ladder + ACE playbook section render real data.
  await desktop.locator('.drawer-tab', { hasText: "Tokens & Fleet" }).click();
  await desktop.waitForSelector(".ladder-card", { timeout: 10000 });
  await desktop.waitForTimeout(400);
  const fleetInfo = await desktop.evaluate(() => ({
    ladders: document.querySelectorAll(".ladder-card").length,
    playbookCards: document.querySelectorAll(".playbook-card").length,
    rules: document.querySelectorAll(".rule-row").length,
  }));

  // Boardroom: Meet/Zoom stage, equal-height tiles, logo-only provider pills, fast @cto mention, bridge modal, sprint compile.
  await desktop.locator('.desktop-rail .rail-btn[aria-label="Boardroom"]').click();
  await desktop.waitForSelector(".boardroom-stage", { timeout: 8000 });
  await desktop.waitForFunction(() => document.querySelectorAll(".floor .persona").length >= 5, null, { timeout: 8000 });
  await desktop.waitForFunction(() => document.querySelector(".stage-head .led")?.classList.contains("ok"), null, { timeout: 10000 });
  await desktop.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".floor .tile-provider-pill img.brand-logo")];
    return imgs.length >= 5 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 10000 });
  if (!(await desktop.locator(".agenda-card").count())) {
    await desktop.locator(".reset-btn").click();
    await desktop.waitForSelector(".agenda-card", { timeout: 6000 });
  }
  const boardroomStage = await desktop.evaluate(() => {
    const aiTiles = [...document.querySelectorAll('.floor .persona:not([data-role="founder"])')];
    const pills = [...document.querySelectorAll(".floor .tile-provider-pill")];
    const byRow = new Map();
    for (const el of document.querySelectorAll(".floor.meet-gallery .meet-tile")) {
      const r = el.getBoundingClientRect();
      const rowKey = Math.round(r.top / 8) * 8;
      if (!byRow.has(rowKey)) byRow.set(rowKey, []);
      byRow.get(rowKey).push(r.height);
    }
    let maxRowDiff = 0;
    for (const heights of byRow.values()) {
      if (heights.length >= 2) {
        maxRowDiff = Math.max(maxRowDiff, Math.max(...heights) - Math.min(...heights));
      }
    }
    return {
      roles: aiTiles.map((el) => ({
        name: el.querySelector(".persona-name")?.textContent?.trim(),
        status: el.querySelector(".persona-status")?.textContent?.trim(),
        accent: getComputedStyle(el).getPropertyValue("--role").trim(),
      })),
      hasFounderTile: Boolean(document.querySelector('.floor .persona[data-role="founder"]')),
      providerPillCount: pills.length,
      providerPillsLogoOnly: pills.every((p) => p.textContent?.trim() === ""),
      providerPillsWithTooltip: pills.every((p) => Boolean(p.getAttribute("title"))),
      providerLogosBroken: pills.filter((p) => {
        const img = p.querySelector("img.brand-logo");
        return !img || !img.complete || img.naturalWidth <= 0;
      }).length,
      maxTileRowDiff: Number(maxRowDiff.toFixed(2)),
      captionsGapPx: (() => {
        const g = document.querySelector(".floor.meet-gallery")?.getBoundingClientRect();
        const c = document.querySelector('[data-testid="captions-bar"]')?.getBoundingClientRect();
        return g && c ? Math.round(c.top - g.bottom) : null;
      })(),
      starters: [...document.querySelectorAll(".agenda-card")].map((el) => el.textContent?.trim()),
      hasReset: Boolean(document.querySelector(".reset-btn")),
      hasModeBadge: Boolean(document.querySelector(".stage-head .mode-chip")),
      hasControls: ["ptt-button", "end-meeting", "cc-toggle", "layout-toggle", "bridge-toggle", "decisions-toggle"].every((id) => Boolean(document.querySelector(`[data-testid="${id}"]`))),
      hasInterrupt: Boolean(document.querySelector(".interrupt-btn")),
      liveChip: document.querySelector(".stage-live")?.textContent?.trim(),
      footers: document.querySelectorAll(".composer-footnote").length,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(desktop, SHOTS.desktopBoardroomMeet);

  // Test Gallery <-> Spotlight toggle and CC toggle.
  await desktop.locator('[data-testid="layout-toggle"]').click();
  await desktop.waitForSelector('.floor[data-layout="spotlight"]', { timeout: 4000 });
  await desktop.locator('[data-testid="layout-toggle"]').click();
  await desktop.waitForSelector('.floor[data-layout="gallery"]', { timeout: 4000 });

  await desktop.locator('[data-testid="cc-toggle"]').click();
  await desktop.waitForFunction(() => !document.querySelector('[data-testid="captions-bar"]'), null, { timeout: 4000 });
  await desktop.locator('[data-testid="cc-toggle"]').click();
  await desktop.waitForSelector('[data-testid="captions-bar"]', { timeout: 4000 });

  // Test Meet / Zoom Bridge modal + official logos.
  await desktop.locator('[data-testid="bridge-toggle"]').click();
  await desktop.waitForSelector(".bridge-modal", { timeout: 6000 });
  await desktop.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".bridge-modal img.brand-logo")];
    return imgs.length >= 2 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 6000 });
  await desktop.waitForTimeout(250);
  const bridgeInfo = await desktop.evaluate(() => ({
    logos: document.querySelectorAll(".bridge-modal img.brand-logo").length,
    logosBroken: [...document.querySelectorAll(".bridge-modal img.brand-logo")].filter((img) => !img.complete || img.naturalWidth <= 0).length,
    nativeSelects: document.querySelectorAll(".bridge-modal select").length,
  }));
  await shot(desktop, SHOTS.desktopBoardroomBridge);
  await desktop.keyboard.press("Escape");
  await desktop.waitForFunction(() => !document.querySelector(".bridge-modal"), null, { timeout: 4000 });

  // Test @mention autocomplete popover & 3-tab sidebar (Chat | Transcript | Actions) + no global bottom Composer!
  const noGlobalComposer = (await desktop.locator(".composer-dock").count()) === 0;
  await desktop.locator('[data-testid="boardroom-chat-input"]').fill("@c");
  await desktop.waitForSelector('[data-testid="mention-popover"]', { timeout: 4000 });
  const mentionCount = await desktop.locator('[data-testid="mention-popover"] .mention-row').count();
  await desktop.keyboard.press("Escape");

  // Direct @cto fast turn (no slow coordinator timeout!).
  await desktop.locator('[data-testid="boardroom-chat-input"]').fill("@cto plan the launch sprint for the new export endpoint");
  await desktop.locator('[data-testid="boardroom-chat-send"]').click();
  await desktop.waitForFunction(() => {
    const assistants = [...document.querySelectorAll(".msg.assistant")];
    return assistants.length >= 1 && !document.querySelector(".msg .thinking") && !document.querySelector(".msg .spinner");
  }, null, { timeout: 15000 });
  await desktop.waitForTimeout(450);
  // Switch through Transcript and Actions tabs.
  await desktop.locator('.meet-sidebar-tabs [data-tab="transcript"]').click();
  await desktop.waitForSelector('[data-testid="boardroom-transcript-log"]', { timeout: 4000 });
  await desktop.locator('.meet-sidebar-tabs [data-tab="actions"]').click();
  await desktop.waitForSelector(".decisions-panel", { timeout: 4000 });
  await desktop.locator('.meet-sidebar-tabs [data-tab="chat"]').click();
  await desktop.waitForSelector('[data-testid="boardroom-chat-input"]', { timeout: 4000 });
  await desktop.waitForTimeout(200);
  const boardroomInfo = await desktop.evaluate(() => ({
    personas: document.querySelectorAll('.floor .persona:not([data-role="founder"])').length,
    messages: document.querySelectorAll(".conversation .msg-row").length,
    assistantText: document.querySelector(".msg.assistant .msg-text")?.textContent?.slice(0, 240),
    speakingOrIdle: document.querySelector(".stage-head .meta-chip")?.textContent?.trim(),
  }));
  boardroomInfo.mentionCount = mentionCount;
  boardroomInfo.bridgeInfo = bridgeInfo;
  boardroomInfo.noGlobalComposer = noGlobalComposer;

  // End meeting & compile sprint -> pending 1-tap approval card inside the boardroom thread.
  await desktop.locator('[data-testid="end-meeting"]').click();
  await desktop.waitForSelector(".approval-card.pending", { timeout: 25000 });
  await desktop.waitForFunction(() => document.querySelectorAll(".approval-card.pending .approval-tasks li").length >= 1, null, { timeout: 10000 });
  await desktop.locator('.drawer-tab', { hasText: "Customize" }).click();
  await desktop.waitForSelector(".customize-section .swatch", { timeout: 6000 });
  await desktop.waitForFunction(() => !document.querySelector(".toast"), null, { timeout: 8000 }).catch(() => {});
  await desktop.waitForTimeout(400);
  const approvalInfo = await desktop.evaluate(() => ({
    pendingCards: document.querySelectorAll(".approval-card.pending").length,
    cardTasks: document.querySelectorAll(".approval-card.pending .approval-tasks li").length,
    cardTitle: document.querySelector(".approval-card.pending .approval-title h3")?.textContent?.trim(),
    customizeOpen: Boolean(document.querySelector(".customize-section")),
    drawerTab: document.querySelector(".drawer-tab.active")?.textContent?.trim(),
    boardroomMessages: document.querySelectorAll(".conversation .msg-row").length,
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));
  await shot(desktop, SHOTS.desktopBoardroom);
  await desktop.locator(".topbar .drawer-toggle").click();
  await desktop.waitForFunction(() => !document.querySelector(".drawer.open"), null, { timeout: 5000 });
  await desktop.waitForTimeout(500);
  await shot(desktop, SHOTS.desktopBoardroomClosed);

  // Approve the pending card after the screenshot: it leaves the pending state.
  await desktop.locator(".approval-card.pending .approve-btn").click();
  await desktop.waitForSelector(".approval-card .approval-done", { timeout: 15000 });
  approvalInfo.approvedAfterClick = await desktop.locator(".approval-card .approval-done").count() > 0;
  approvalInfo.pendingAfterClick = await desktop.locator(".approval-card.pending").count();
  report.desktop.home.swatches = swatches;
  report.desktop.home.storedAccent = storedAccent;
  report.desktop.fleet = fleetInfo;
  report.desktop.boardroom = { ...boardroomInfo, stage: boardroomStage };
  report.desktop.approval = approvalInfo;

  /* ---------------------------------------- providers & integrations */
  await desktop.locator(".topbar .drawer-toggle").click();
  await desktop.waitForSelector(".drawer.open", { timeout: 5000 });

  await desktop.locator('.desktop-rail .rail-btn[aria-label="Providers"]').click();
  await desktop.waitForSelector(".providers-view .prov-card", { timeout: 10000 });
  await desktop.waitForSelector('.providers-view [data-provider-section="search"] .prov-card', { timeout: 10000 });
  await desktop.waitForSelector('.providers-view [data-provider-section="models"] .prov-card', { timeout: 10000 });
  await desktop.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".providers-view .prov-card img.brand-logo")];
    return imgs.length >= 45 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 12000 }).catch(() => {});
  await desktop.waitForTimeout(500);

  const providersBase = await desktop.evaluate(() => {
    const view = document.querySelector(".providers-view");
    const tabs = [...document.querySelectorAll(".providers-view .prov-tab")].map((el) => ({
      key: el.getAttribute("data-tab"),
      label: el.querySelector(".int-tab-inner")?.textContent?.trim(),
      active: el.classList.contains("active"),
    }));
    const text = view?.innerText ?? "";
    return {
      railActive: document.querySelector('.desktop-rail .rail-btn[aria-label="Providers"]')?.classList.contains("active") === true,
      stats: document.querySelector(".providers-view [data-provider-stats]")?.textContent?.trim() ?? "",
      tabs,
      activeTab: document.querySelector(".providers-view .prov-tab.active")?.getAttribute("data-tab"),
      nativeSelects: document.querySelectorAll(".providers-view select").length,
      cards: document.querySelectorAll(".providers-view .prov-card").length,
      searchSection: Boolean(document.querySelector('.providers-view [data-provider-section="search"]')),
      modelsSection: Boolean(document.querySelector('.providers-view [data-provider-section="models"]')),
      searchCards: document.querySelectorAll('.providers-view [data-provider-section="search"] .prov-card').length,
      modelsCards: document.querySelectorAll('.providers-view [data-provider-section="models"] .prov-card').length,
      searchSubtitle: document.querySelector('.providers-view [data-provider-section="search"] .prov-section-sub')?.textContent?.trim() ?? "",
      banner: Boolean(document.querySelector(".providers-view .prov-banner")),
      bannerText: document.querySelector(".providers-view .prov-banner-copy")?.textContent?.trim() ?? "",
      headerActions: {
        checkAll: Boolean(document.querySelector(".prov-check-all-btn")),
        exportBtn: Boolean(document.querySelector(".prov-export-btn")),
        addKey: Boolean(document.querySelector(".add-key-btn")),
      },
      brandLogos: document.querySelectorAll(".providers-view .prov-card img.brand-logo").length,
      brandLogosBroken: [...document.querySelectorAll(".providers-view .prov-card img.brand-logo")]
        .filter((img) => !img.complete || img.naturalWidth <= 0).length,
      freeLlmapiBranding: /freellmapi/i.test(text),
      scrollbarWidth: getComputedStyle(document.querySelector(".canvas-body")).scrollbarWidth,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(desktop, SHOTS.desktopProvidersOpen);

  // Drawer closed capture for the providers page.
  await desktop.locator(".topbar .drawer-toggle").click();
  await desktop.waitForFunction(() => !document.querySelector(".drawer.open"), null, { timeout: 5000 });
  await desktop.waitForTimeout(450);
  await shot(desktop, SHOTS.desktopProvidersDrawerClosed);
  await desktop.locator(".topbar .drawer-toggle").click();
  await desktop.waitForSelector(".drawer.open", { timeout: 5000 });
  await desktop.waitForTimeout(350);

  // Add key modal: all three tabs (provider key, import preview, custom endpoint).
  await desktop.locator(".add-key-btn").click();
  await desktop.waitForSelector(".glass-modal", { timeout: 5000 });
  await desktop.waitForTimeout(400);
  const addKeyModalBase = await desktop.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    const rect = modal.getBoundingClientRect();
    return {
      title: modal.querySelector(".glass-modal-head h2")?.textContent?.trim(),
      tabs: [...modal.querySelectorAll(".prov-modal-tab")].map((el) => ({ key: el.getAttribute("data-add-tab"), label: el.textContent?.trim() })),
      activeTab: modal.querySelector(".prov-modal-tab.active")?.getAttribute("data-add-tab"),
      pickerItems: modal.querySelectorAll(".prov-picker-item").length,
      brandLogos: modal.querySelectorAll(".prov-picker-item img.brand-logo").length,
      brandLogosBroken: [...modal.querySelectorAll(".prov-picker-item img.brand-logo")]
        .filter((img) => !img.complete || img.naturalWidth <= 0).length,
      hideAddedChecked: modal.querySelector('input[aria-label="Hide added providers"]')?.checked === true,
      pasteSeveral: Boolean(modal.querySelector(".prov-paste-toggle")),
      nativeSelects: modal.querySelectorAll("select").length,
      glassSelects: modal.querySelectorAll(".glass-select").length,
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
      portalToBody: modal.closest(".glass-modal-backdrop")?.parentElement === document.body,
    };
  });
  await desktop.locator('.prov-picker-item[data-picker-slug="groq"]').click();
  await desktop.locator('.glass-modal input[aria-label="API key"]').fill("qa-groq-secret-1234");
  await desktop.locator('.glass-modal input[aria-label="Account label"]').fill("QA Groq Account");
  await desktop.waitForTimeout(250);
  await shot(desktop, SHOTS.desktopProvidersModalKey);

  // Import file tab: real dry-run preview from a .env bundle.
  await desktop.locator('.prov-modal-tab[data-add-tab="import"]').click();
  await desktop.waitForSelector(".prov-import-drop", { timeout: 5000 });
  const qaImportPath = "/tmp/orx-qa-import.env";
  fs.writeFileSync(qaImportPath, "CEREBRAS_API_KEY=qa-import-secret-9876\n", "utf8");
  await desktop.locator('.glass-modal input[aria-label="Choose key bundle file"]').setInputFiles(qaImportPath);
  await desktop.waitForSelector(".prov-preview-row", { timeout: 8000 });
  await desktop.waitForTimeout(350);
  const importTabInfo = await desktop.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    return {
      activeTab: modal.querySelector(".prov-modal-tab.active")?.getAttribute("data-add-tab"),
      previewRows: modal.querySelectorAll(".prov-preview-row").length,
      previewText: modal.querySelector(".prov-preview")?.textContent?.trim() ?? "",
      rawSecretInDom: document.body.innerText.includes("qa-import-secret-9876"),
      previewBrandLogo: Boolean(modal.querySelector(".prov-preview-row img.brand-logo")),
      nativeSelects: modal.querySelectorAll("select").length,
    };
  });
  await shot(desktop, SHOTS.desktopProvidersModalImport);
  try { fs.unlinkSync(qaImportPath); } catch (_) { /* ignore */ }

  // Custom endpoint tab.
  await desktop.locator('.prov-modal-tab[data-add-tab="custom"]').click();
  await desktop.waitForSelector('.glass-modal input[aria-label="Endpoint name"]', { timeout: 5000 });
  await desktop.waitForTimeout(300);
  const customTabInfo = await desktop.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    return {
      activeTab: modal.querySelector(".prov-modal-tab.active")?.getAttribute("data-add-tab"),
      fields: modal.querySelectorAll(".modal-form-grid input").length,
      glassSelects: modal.querySelectorAll(".glass-select").length,
      protocolLabel: modal.querySelector(".glass-select-trigger")?.textContent?.trim(),
      nativeSelects: modal.querySelectorAll("select").length,
    };
  });
  await shot(desktop, SHOTS.desktopProvidersModalCustom);

  // Return to Provider key tab and add the Groq key for real.
  await desktop.locator('.prov-modal-tab[data-add-tab="key"]').click();
  await desktop.waitForSelector('.prov-picker-item.active', { timeout: 5000 });
  const addKeyResponse = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/providers/keys" && r.request().method() === "POST", { timeout: 8000 });
  await desktop.locator(".add-key-submit").click();
  const addKeyRes = await addKeyResponse;
  await desktop.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 6000 });
  await desktop.waitForFunction(() => (document.querySelector('.prov-card[data-provider-slug="groq"] .prov-stats')?.textContent ?? "").includes("1 key"), null, { timeout: 10000 });

  // Expand the multi-account pool on the Groq card and verify masking + rotation menu.
  await desktop.locator('.providers-view [data-provider-section="models"]').scrollIntoViewIfNeeded();
  const groqCard = desktop.locator('.prov-card[data-provider-slug="groq"]');
  const poolToggle = groqCard.locator(".prov-pool-toggle");
  if ((await poolToggle.getAttribute("aria-expanded")) !== "true") await poolToggle.click();
  await groqCard.locator(".prov-pool").waitFor({ timeout: 5000 });
  await groqCard.locator('.prov-key-row[data-account-label="QA Groq Account"]').waitFor({ timeout: 8000 });
  await desktop.waitForTimeout(400);
  const poolInfo = await desktop.evaluate(async (secret) => {
    const row = document.querySelector('.prov-key-row[data-account-label="QA Groq Account"]');
    const apiText = await fetch("/api/providers/overview").then((r) => r.text());
    const exportText = await fetch("/api/providers/export").then((r) => r.text());
    return {
      mask: row?.querySelector(".prov-key-mask")?.textContent?.trim() ?? "",
      rawSecretInDom: document.body.innerText.includes(secret),
      rawSecretInApi: apiText.includes(secret),
      rawSecretInExport: exportText.includes(secret),
      healthChip: row?.querySelector(".prov-key-health")?.textContent?.trim() ?? "",
      inlineKeyStats: row?.querySelectorAll(".prov-key-stats span").length ?? 0,
      cooldownClearButton: Boolean(row?.querySelector(".prov-clear-cooldown-btn")),
    };
  }, "qa-groq-secret-1234");
  await shot(desktop, SHOTS.desktopProvidersPool);

  const rotationTrigger = groqCard.locator(".prov-pool .prov-rotation .glass-select-trigger");
  await rotationTrigger.click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  await desktop.waitForTimeout(280);
  const rotationMenu = await desktop.evaluate(() => {
    const menu = document.querySelector(".glass-select-menu");
    const rect = menu.getBoundingClientRect();
    return {
      portalToBody: menu.parentElement === document.body,
      options: [...menu.querySelectorAll(".glass-select-option")].map((el) => el.textContent?.trim()),
      zIndex: Number(getComputedStyle(menu).zIndex),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
    };
  });
  const rotationResponse = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/providers/groq" && r.request().method() === "PATCH", { timeout: 8000 });
  await desktop.locator(".glass-select-menu .glass-select-option", { hasText: "Round-Robin" }).click();
  await rotationResponse;
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  await desktop.waitForFunction(() => document.querySelector('.prov-card[data-provider-slug="groq"] .prov-pool .prov-rotation .glass-select-trigger')?.textContent?.includes("Round-Robin"), null, { timeout: 8000 });
  const rotationRoundRobin = (await groqCard.locator(".prov-pool .prov-rotation .glass-select-trigger").textContent())?.trim();
  await groqCard.locator(".prov-pool .prov-rotation .glass-select-trigger").click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  const restoreResponse = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/providers/groq" && r.request().method() === "PATCH", { timeout: 8000 });
  await desktop.locator(".glass-select-menu .glass-select-option", { hasText: "Priority" }).click();
  await restoreResponse;
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  await desktop.waitForFunction(() => document.querySelector('.prov-card[data-provider-slug="groq"] .prov-pool .prov-rotation .glass-select-trigger')?.textContent?.includes("Priority"), null, { timeout: 8000 });
  const rotationRestored = (await groqCard.locator(".prov-pool .prov-rotation .glass-select-trigger").textContent())?.trim();

  // Agents tab: unified key bar, all 23 coding agents, official logos, Claude mapping modal.
  await desktop.locator('.prov-tab[data-tab="agents"]').click();
  await desktop.waitForSelector(".agent-card", { timeout: 10000 });
  await desktop.waitForFunction(() => document.querySelectorAll(".agent-card").length === 23, null, { timeout: 10000 });
  await desktop.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".agents-panel .agent-card img.brand-logo")];
    return imgs.length === 23 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 12000 }).catch(() => {});
  await desktop.waitForFunction(() => (document.querySelector(".agent-key-value")?.textContent ?? "").startsWith("orx_"), null, { timeout: 8000 });
  await desktop.waitForTimeout(450);
  const agentsTabInfo = await desktop.evaluate(() => {
    const panel = document.querySelector(".agents-panel");
    const cards = [...panel.querySelectorAll(".agent-card")];
    const keyValue = panel.querySelector(".agent-key-value")?.textContent?.trim() ?? "";
    return {
      activeTab: document.querySelector(".prov-tab.active")?.getAttribute("data-tab"),
      cards: cards.length,
      names: cards.map((el) => el.querySelector(".agent-title strong")?.textContent?.trim()),
      uniqueNames: new Set(cards.map((el) => el.querySelector(".agent-title strong")?.textContent?.trim())).size,
      quickStart: Boolean(panel.querySelector(".agent-quickstart-line")),
      quickStartLine: panel.querySelector(".agent-quickstart-line")?.textContent?.trim() ?? "",
      revealToggle: Boolean(panel.querySelector(".agent-key-show-btn")),
      unifiedBar: Boolean(panel.querySelector(".agent-unified-bar")),
      barBaseUrl: panel.querySelector(".agent-base-url")?.textContent?.trim() ?? "",
      barMasked: keyValue,
      barShow: Boolean(panel.querySelector(".agent-key-show-btn")),
      barCopy: Boolean(panel.querySelector(".agent-key-copy-btn")),
      barRegenerate: Boolean(panel.querySelector(".agent-key-regenerate-btn")),
      brandLogos: panel.querySelectorAll(".agent-card img.brand-logo").length,
      brandLogosBroken: [...panel.querySelectorAll(".agent-card img.brand-logo")]
        .filter((img) => !img.complete || img.naturalWidth <= 0).length,
      claudeMappingBtn: Boolean(panel.querySelector('.agent-card[data-agent-slug="claude-code"] .claude-mapping-btn')),
      docsLinks: panel.querySelectorAll(".agent-docs").length,
      setupBlocks: panel.querySelectorAll(".agent-card .prov-code-box").length,
      maskedKeyShown: cards.every((card) => ([...card.querySelectorAll(".agent-manual-val")].pop()?.textContent ?? "").includes("...")),
      nativeSelects: panel.querySelectorAll("select").length,
      freeLlmapiBranding: /freellmapi/i.test(panel.innerText),
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(desktop, SHOTS.desktopProvidersAgents);

  // Claude Code card -> Model Mapping (Anthropic Bridge) modal.
  await desktop.locator('.agent-card[data-agent-slug="claude-code"] .claude-mapping-btn').click();
  await desktop.waitForSelector(".glass-modal .anthropic-card", { timeout: 8000 });
  await desktop.waitForTimeout(400);
  const anthropicBridgeInfo = await desktop.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    const rect = modal.getBoundingClientRect();
    return {
      aliasRows: modal.querySelectorAll(".anthropic-alias-row").length,
      aliasSelects: modal.querySelectorAll(".anthropic-alias-row .glass-select").length,
      baseUrl: modal.querySelector(".anthropic-base-url")?.textContent?.trim() ?? "",
      snippets: modal.querySelectorAll(".prov-code-box").length,
      nativeSelects: modal.querySelectorAll("select").length,
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
    };
  });
  await shot(desktop, SHOTS.desktopProvidersClaudeMapping);
  const aliasTrigger = desktop.locator('.anthropic-alias-row[data-alias="claude-opus"] .glass-select-trigger');
  await aliasTrigger.click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  await desktop.waitForTimeout(250);
  const aliasMenuInfo = await desktop.evaluate(() => {
    const menu = document.querySelector(".glass-select-menu");
    const rect = menu.getBoundingClientRect();
    return {
      portalToBody: menu.parentElement === document.body,
      options: menu.querySelectorAll(".glass-select-option").length,
      zIndex: Number(getComputedStyle(menu).zIndex),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
    };
  });
  await desktop.keyboard.press("Escape");
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  await desktop.locator('.glass-modal .icon-btn[aria-label^="Close "]').first().click();
  await desktop.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 5000 });

  // Unified key reveal on agents via the endpoint bar.
  const agentsRevealResponse = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/providers/agents" && new URL(r.url()).searchParams.get("reveal") === "true", { timeout: 8000 });
  await desktop.locator(".agent-key-show-btn").click();
  await agentsRevealResponse;
  await desktop.waitForFunction(() => {
    const value = document.querySelector(".agent-card .agent-manual-row:nth-child(2) .agent-manual-val")?.textContent ?? "";
    return value.startsWith("orx_") && !value.includes("...");
  }, null, { timeout: 8000 });
  const agentsRevealed = await desktop.evaluate(() => {
    const values = [...document.querySelectorAll(".agent-card")].map((card) => [...card.querySelectorAll(".agent-manual-val")].pop()?.textContent ?? "");
    const barKey = document.querySelector(".agent-key-value")?.textContent ?? "";
    return {
      allRevealed: values.length === 23 && values.every((value) => value.startsWith("orx_") && !value.includes("...")),
      barRevealed: barKey.startsWith("orx_") && !barKey.includes("..."),
    };
  });
  const agentsHideResponse = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/providers/agents" && new URL(r.url()).searchParams.get("reveal") !== "true", { timeout: 8000 });
  await desktop.locator(".agent-key-show-btn").click();
  await agentsHideResponse;
  await desktop.waitForFunction(() => {
    const value = document.querySelector(".agent-card .agent-manual-row:nth-child(2) .agent-manual-val")?.textContent ?? "";
    return value.includes("...");
  }, null, { timeout: 8000 });

  // Cleanup: remove the QA Groq channel so live state returns to the seeded pool only.
  const cleanupProviders = await desktop.evaluate(async () => {
    const overview = await fetch("/api/providers/overview").then((r) => r.json());
    const groq = overview.providers.find((item) => item.slug === "groq");
    let deleted = false;
    if (groq?.channel_id) {
      const res = await fetch(`/api/providers/${groq.channel_id}`, { method: "DELETE" });
      deleted = res.ok;
    }
    const after = await fetch("/api/providers/overview").then((r) => r.json());
    const groqAfter = after.providers.find((item) => item.slug === "groq");
    return { deleted, groqKeyCountAfter: groqAfter?.key_count ?? -1, groqConfiguredAfter: groqAfter?.configured ?? null };
  });

  await desktop.locator('.desktop-rail .rail-btn[aria-label="Integrations"]').click();
  await desktop.mouse.move(720, 450);
  await desktop.waitForSelector(".integrations-view .int-tabs", { timeout: 10000 });
  await desktop.waitForSelector(".mcp-gate-bar", { timeout: 10000 });
  await desktop.waitForSelector(".installed-card", { timeout: 10000 });
  await desktop.waitForFunction(() => !document.querySelector(".integrations-view .empty-card")?.textContent?.includes("Loading integrations"), null, { timeout: 8000 });
  await desktop.waitForTimeout(450);

  const integrationsInstalled = await desktop.evaluate(() => ({
    railActive: document.querySelector('.desktop-rail .rail-btn[aria-label="Integrations"]')?.classList.contains("active") === true,
    tabs: [...document.querySelectorAll(".int-tab")].map((el) => ({ key: el.getAttribute("data-tab"), label: el.textContent?.trim(), active: el.classList.contains("active") })),
    gateBar: Boolean(document.querySelector(".mcp-gate-bar")),
    gateUrl: document.querySelector(".mcp-gate-url")?.textContent?.trim() ?? "",
    gateKey: document.querySelector(".mcp-gate-key-val")?.textContent?.trim() ?? "",
    connectAgentsBtn: Boolean(document.querySelector(".connect-agents-btn")),
    syncCatalogBtn: Boolean(document.querySelector(".sync-catalog-btn")),
    addCustomMcpBtn: Boolean(document.querySelector(".add-mcp-btn")),
    filters: document.querySelectorAll(".filter-chip").length,
    installedCards: document.querySelectorAll(".installed-card").length,
    installedKinds: {
      mcp: document.querySelectorAll('.installed-card[data-install-kind="mcp"]').length,
      skill: document.querySelectorAll('.installed-card[data-install-kind="skill"]').length,
      app: document.querySelectorAll('.installed-card[data-install-kind="app"]').length,
    },
    summaryChips: document.querySelectorAll(".int-summary-strip .meta-chip").length,
    nativeSelects: document.querySelectorAll(".integrations-view select").length,
    freeLlmapiBranding: /freellmapi/i.test(document.querySelector(".integrations-view")?.innerText ?? ""),
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));
  await shot(desktop, SHOTS.desktopIntegrationsInstalled);
  await desktop.locator(".topbar .drawer-toggle").click();
  await desktop.waitForFunction(() => !document.querySelector(".drawer.open"), null, { timeout: 5000 });
  await desktop.waitForTimeout(450);
  await shot(desktop, SHOTS.desktopIntegrationsClosed);
  await desktop.locator(".topbar .drawer-toggle").click();
  await desktop.waitForSelector(".drawer.open", { timeout: 5000 });
  await desktop.waitForTimeout(350);

  // Connect Agents modal: verify all 8 snippets and official agent logos.
  await desktop.locator(".connect-agents-btn").click();
  await desktop.waitForSelector(".connect-agents-modal .connect-agent-card", { timeout: 6000 });
  await desktop.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".connect-agents-modal img.brand-logo")];
    return imgs.length === 8 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 10000 }).catch(() => {});
  await desktop.waitForTimeout(350);
  const connectAgentsInfo = await desktop.evaluate(() => {
    const modal = document.querySelector(".connect-agents-modal");
    const rect = modal.getBoundingClientRect();
    const imgs = [...modal.querySelectorAll("img.brand-logo")];
    return {
      cards: modal.querySelectorAll(".connect-agent-card").length,
      brandLogos: imgs.length,
      brandLogosBroken: imgs.filter((img) => !img.complete || img.naturalWidth <= 0).length,
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(desktop, SHOTS.desktopIntegrationsConnectAgents);
  await desktop.locator('.connect-agents-modal .icon-btn[aria-label^="Close "]').first().click();
  await desktop.waitForFunction(() => !document.querySelector(".connect-agents-modal"), null, { timeout: 5000 });

  // Inspect tools drawer from the internal installed MCP server.
  await desktop.locator('.installed-card[data-install-kind="mcp"]').first().locator(".installed-actions .btn", { hasText: "Inspect Tools" }).click();
  await desktop.waitForSelector(".int-tools-drawer", { timeout: 5000 });
  await desktop.waitForFunction(() => {
    const drawer = document.querySelector(".int-tools-drawer");
    if (!drawer) return false;
    const rect = drawer.getBoundingClientRect();
    return rect.right <= window.innerWidth + 1 && rect.left >= 0;
  }, null, { timeout: 5000 });
  await desktop.waitForTimeout(250);
  const inspectInfo = await desktop.evaluate(() => {
    const drawer = document.querySelector(".int-tools-drawer");
    const rect = drawer.getBoundingClientRect();
    return {
      open: Boolean(drawer),
      tools: drawer.querySelectorAll(".int-tool-item").length,
      inViewport: rect.right <= window.innerWidth + 1 && rect.left >= 0,
    };
  });
  await desktop.locator('.int-tools-drawer .int-tools-head button[aria-label="Close tools drawer"]').click();
  await desktop.waitForFunction(() => !document.querySelector(".int-tools-drawer"), null, { timeout: 5000 });

  // Add Custom MCP modal (from top gate bar), verify masked secrets & permissions in Installed tab.
  await desktop.locator(".add-mcp-btn").click();
  await desktop.waitForSelector(".glass-modal", { timeout: 5000 });
  await desktop.waitForTimeout(350);
  const mcpModalBase = await desktop.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    const rect = modal.getBoundingClientRect();
    return {
      title: modal.querySelector(".glass-modal-head h2")?.textContent?.trim(),
      nativeSelects: modal.querySelectorAll("select").length,
      glassSelects: modal.querySelectorAll(".glass-select").length,
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
    };
  });
  await shot(desktop, SHOTS.desktopIntegrationsMcpModal);
  await desktop.locator(".glass-modal .glass-select-trigger").click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  await desktop.waitForTimeout(250);
  const mcpTransportMenu = await desktop.evaluate(() => {
    const menu = document.querySelector(".glass-select-menu");
    const rect = menu.getBoundingClientRect();
    return {
      portalToBody: menu.parentElement === document.body,
      options: [...menu.querySelectorAll(".glass-select-option")].map((el) => el.textContent?.trim()),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
    };
  });
  await desktop.locator(".glass-select-menu .glass-select-option", { hasText: "stdio" }).click();
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  const mcpModalStillOpen = (await desktop.locator(".glass-modal").count()) === 1;
  await desktop.locator('.glass-modal input[aria-label="MCP server name"]').fill("QA Hub Server");
  await desktop.locator('.glass-modal input[aria-label="MCP command"]').fill("python3");
  await desktop.locator('.glass-modal textarea[aria-label="MCP args"]').fill("-m\nhttp.server");
  await desktop.locator('.glass-modal textarea[aria-label="MCP environment variables"]').fill("QA_TOKEN=qa-secret-1234");
  await desktop.locator('.glass-modal textarea[aria-label="MCP headers"]').fill("Authorization: Bearer qa-header-secret-9999");
  const mcpCreateResponse = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/integrations/mcp" && r.request().method() === "POST", { timeout: 8000 });
  await desktop.locator(".glass-modal .save-mcp-btn").click();
  const mcpCreated = await mcpCreateResponse;
  await desktop.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 6000 });
  const qaHubCard = desktop.locator('.hub-server-card[data-mcp-server="QA Hub Server"]');
  await qaHubCard.waitFor({ timeout: 8000 });
  await desktop.waitForTimeout(350);
  const hubServerInfo = await desktop.evaluate(async () => {
    const card = document.querySelector('.hub-server-card[data-mcp-server="QA Hub Server"]');
    const apiText = await fetch("/api/integrations/summary").then((r) => r.text());
    const summary = JSON.parse(apiText);
    const server = (summary.mcp_servers ?? []).find((item) => item.name === "QA Hub Server");
    const chips = [...(card?.querySelectorAll(".hub-server-secrets .meta-chip") ?? [])].map((el) => el.textContent?.trim());
    return {
      permRows: card?.querySelectorAll(".perm-row").length ?? 0,
      permButtons: card?.querySelectorAll(".perm-btn").length ?? 0,
      envChips: chips,
      rawEnvInDom: document.body.innerText.includes("qa-secret-1234"),
      rawEnvInApi: apiText.includes("qa-secret-1234"),
      rawHeaderInApi: apiText.includes("qa-header-secret-9999"),
      maskedEnvChip: chips.some((chip) => chip?.includes("QA_TOKEN=qa-s...1234")),
      maskedHeaderChip: chips.some((chip) => chip?.includes("Authorization: Bear...9999")),
      permissions: server?.permissions ?? {},
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  const roleSummary = await desktop.evaluate(() => fetch("/api/integrations/summary").then((r) => r.json()));
  const ctoDisplay = (roleSummary.roles ?? []).find((role) => role.name === "cto")?.display_name ?? "CTO";
  const ctoRow = qaHubCard.locator(".perm-row").filter({ hasText: ctoDisplay }).first();
  const permResponse = desktop.waitForResponse((r) => /\/api\/integrations\/mcp\/\d+\/permissions$/.test(new URL(r.url()).pathname) && r.request().method() === "PUT", { timeout: 8000 });
  await ctoRow.locator(".perm-btn.write").click();
  const permRes = await permResponse;
  await desktop.waitForFunction((label) => {
    const card = document.querySelector('.hub-server-card[data-mcp-server="QA Hub Server"]');
    const row = [...(card?.querySelectorAll(".perm-row") ?? [])].find((el) => el.querySelector(".perm-role")?.textContent?.trim() === label);
    return row?.querySelector(".perm-btn.write")?.getAttribute("aria-pressed") === "true";
  }, ctoDisplay, { timeout: 8000 });
  const ctoWritePressed = (await ctoRow.locator(".perm-btn.write").getAttribute("aria-pressed")) === "true";
  const ctoPersisted = await desktop.evaluate(async () => {
    const summary = await fetch("/api/integrations/summary").then((r) => r.json());
    return (summary.mcp_servers ?? []).find((item) => item.name === "QA Hub Server")?.permissions?.cto ?? null;
  });
  const mcpDeleteResponse = desktop.waitForResponse((r) => /\/api\/integrations\/mcp\/\d+$/.test(new URL(r.url()).pathname) && r.request().method() === "DELETE", { timeout: 8000 });
  await qaHubCard.locator('.hub-server-actions button[aria-label^="Delete MCP server"]').click();
  await mcpDeleteResponse;
  await desktop.waitForFunction(() => !document.querySelector('.hub-server-card[data-mcp-server="QA Hub Server"]'), null, { timeout: 8000 });
  const qaHubDeleted = await desktop.evaluate(async () => {
    const summary = await fetch("/api/integrations/summary").then((r) => r.json());
    return !(summary.mcp_servers ?? []).some((item) => item.name === "QA Hub Server")
      && !document.querySelector('.hub-server-card[data-mcp-server="QA Hub Server"]');
  });

  // Apps & MCP Hub tab: deduplicated 1,000+ catalog, search, category pills, logos, 1-click connect.
  await desktop.locator('.int-tab[data-tab="hub"]').click();
  await desktop.waitForSelector(".catalog-card", { timeout: 10000 });
  await desktop.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".integrations-view .catalog-card img.brand-logo-app")];
    return imgs.length >= 10 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 12000 }).catch(() => {});
  await desktop.waitForTimeout(450);
  const hubBase = await desktop.evaluate(() => {
    const imgs = [...document.querySelectorAll(".integrations-view .catalog-card img.brand-logo-app")];
    return {
      tabActive: document.querySelector('.int-tab[data-tab="hub"]')?.classList.contains("active") === true,
      catalogCards: document.querySelectorAll(".catalog-card").length,
      countLabel: document.querySelector("[data-catalog-count]")?.textContent?.trim() ?? "",
      categoryPills: document.querySelectorAll(".cat-pill").length,
      githubCatalog: Boolean(document.querySelector('.catalog-card[data-connector="github"]')),
      toolSearchCard: Boolean(document.querySelector(".tool-search-card")),
      brandLogos: imgs.length,
      brandLogosBroken: imgs.filter((img) => !img.complete || img.naturalWidth <= 0).length,
      nativeSelects: document.querySelectorAll(".integrations-view select").length,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(desktop, SHOTS.desktopIntegrationsHub);

  // Instant FTS5 search, category pill, and No Key filter.
  const searchInput = desktop.locator('input[aria-label="Search apps and MCP servers"]');
  await searchInput.fill("linear");
  await desktop.waitForFunction(() => document.querySelectorAll('.catalog-card[data-connector="linear"]').length === 1, null, { timeout: 8000 });
  await searchInput.fill("");
  await desktop.waitForFunction(() => document.querySelectorAll(".catalog-card").length >= 24, null, { timeout: 8000 });

  await desktop.locator('.cat-pill[data-category-pill="Databases"]').click();
  await desktop.waitForFunction(() => Boolean(document.querySelector('.catalog-card[data-connector="postgresql"]')), null, { timeout: 8000 });
  const dbFilterOk = (await desktop.locator('.catalog-card[data-connector="postgresql"]').count()) === 1;
  await desktop.locator('.cat-pill[data-category-pill="all"]').click();
  await desktop.waitForFunction(() => document.querySelectorAll(".catalog-card").length >= 24, null, { timeout: 8000 });

  // Progressive tool search over exposed tools.
  await desktop.locator('input[aria-label="Search MCP tools"]').fill("meeting");
  await desktop.locator(".tool-search-card .btn", { hasText: "Search" }).click();
  await desktop.waitForSelector(".tool-search-meta", { timeout: 8000 });
  await desktop.waitForTimeout(300);
  const toolSearchInfo = await desktop.evaluate(() => ({
    meta: document.querySelector(".tool-search-meta")?.textContent?.trim() ?? "",
    hits: document.querySelectorAll(".tool-hit").length,
  }));

  // Connect modal on GitHub (requires credential).
  const githubCard = desktop.locator('.catalog-card[data-connector="github"]');
  await githubCard.scrollIntoViewIfNeeded();
  await githubCard.locator(".catalog-actions .btn").first().click();
  await desktop.waitForSelector(".glass-modal", { timeout: 5000 });
  await desktop.waitForTimeout(350);
  const catalogModalInfo = await desktop.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    const rect = modal.getBoundingClientRect();
    return {
      title: modal.querySelector(".glass-modal-head h2")?.textContent?.trim(),
      fields: modal.querySelectorAll(".modal-form-grid input").length,
      submit: modal.querySelector(".connect-app-submit")?.textContent?.trim(),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
    };
  });
  await desktop.locator('.glass-modal .icon-btn[aria-label^="Close "]').click();
  await desktop.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 5000 });

  // 1-click connect on zero-config Playwright app (via No Key filter + search), verify in Installed + Try Tool drawer, then disconnect cleanly.
  await desktop.locator('.filter-chip[data-kind-filter="nokey"]').click();
  await desktop.locator('input[aria-label="Search apps and MCP servers"]').fill("playwright");
  const pwCard = desktop.locator('.catalog-card[data-connector="playwright"]');
  await pwCard.waitFor({ timeout: 8000 });
  await pwCard.scrollIntoViewIfNeeded();
  const pwConnectRes = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/integrations/connect/playwright" && r.request().method() === "POST", { timeout: 8000 });
  await pwCard.locator(".catalog-connect-btn").click();
  await pwConnectRes;
  await desktop.waitForFunction(() => Boolean(document.querySelector('.catalog-card[data-connector="playwright"].installed')), null, { timeout: 8000 });
  await desktop.locator('input[aria-label="Search apps and MCP servers"]').fill("");
  await desktop.locator('.filter-chip[data-kind-filter="all"]').click();
  await desktop.waitForFunction(() => document.querySelectorAll(".catalog-card").length >= 24, null, { timeout: 8000 });
  await desktop.locator('.int-tab[data-tab="installed"]').click();
  const pwInstalled = desktop.locator('.installed-card[data-install-kind="app"][data-install-name="playwright"]');
  await pwInstalled.waitFor({ timeout: 8000 });
  await pwInstalled.locator(".btn", { hasText: "Try Tool" }).click();
  await desktop.waitForSelector(".int-tools-drawer .try-tool-panel", { timeout: 5000 });
  await desktop.locator('.int-tools-drawer .int-tools-head button[aria-label="Close tools drawer"]').click();
  await desktop.waitForFunction(() => !document.querySelector(".int-tools-drawer"), null, { timeout: 5000 });
  const pwDisconnectRes = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/integrations/connect/playwright" && r.request().method() === "DELETE", { timeout: 8000 });
  await pwInstalled.locator('button[aria-label="Disconnect Playwright"]').click();
  await pwDisconnectRes;
  await desktop.waitForFunction(() => !document.querySelector('.installed-card[data-install-name="playwright"]'), null, { timeout: 8000 });
  const oneClickOk = true;

  // Skills tab: upload a real SKILL.md, verify lock hashing, then clean it up.
  await desktop.locator('.int-tab[data-tab="skills"]').click();
  await desktop.waitForSelector(".skill-dropzone", { timeout: 8000 });
  await desktop.waitForSelector(".skill-row", { timeout: 8000 });
  await desktop.waitForTimeout(400);
  const skillsBase = await desktop.evaluate(() => ({
    tabActive: document.querySelector('.int-tab[data-tab="skills"]')?.classList.contains("active") === true,
    rows: document.querySelectorAll(".skill-row").length,
    dropzone: Boolean(document.querySelector(".skill-dropzone")),
    installDisabledEmpty: document.querySelector(".install-skill-btn")?.disabled === true,
    fileInput: Boolean(document.querySelector(".skill-file-input")),
    githubPlaceholder: document.querySelector('input[aria-label="GitHub repo or raw SKILL.md URL"]')?.getAttribute("placeholder") ?? "",
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));
  await desktop.locator('input[aria-label="GitHub repo or raw SKILL.md URL"]').fill("owner/repo");
  const installEnabledWithValue = await desktop.locator(".install-skill-btn").isEnabled();
  await desktop.locator('input[aria-label="GitHub repo or raw SKILL.md URL"]').fill("");
  const installDisabledAfterClear = !(await desktop.locator(".install-skill-btn").isEnabled());

  const qaSkillFile = path.join(os.tmpdir(), "orx-qa-skill-SKILL.md");
  fs.writeFileSync(
    qaSkillFile,
    "---\nname: QA Upload Skill\ndescription: Real upload from Playwright QA.\n---\n\n# QA Upload Skill\n\nVerifies upload, SHA-256 hashing, and skills-lock.json.\n",
    "utf8",
  );
  await desktop.locator(".skill-file-input").setInputFiles(qaSkillFile);
  const qaSkillRow = desktop.locator(".skill-row", { hasText: "QA Upload Skill" });
  await qaSkillRow.waitFor({ timeout: 12000 });
  await desktop.waitForTimeout(450);
  const uploadedSkill = await desktop.evaluate(async () => {
    const row = [...document.querySelectorAll(".skill-row")].find((el) => el.textContent?.includes("QA Upload Skill"));
    const summary = await fetch("/api/integrations/summary").then((r) => r.json());
    const skill = (summary.skills ?? []).find((item) => item.slug === row?.getAttribute("data-skill"));
    return {
      slug: row?.getAttribute("data-skill") ?? null,
      lockVerifiedChip: Boolean([...row.querySelectorAll(".meta-chip")].find((el) => el.textContent?.trim() === "lock verified")),
      sha256Shown: row?.textContent?.includes("sha256") === true,
      apiSlug: skill?.slug ?? null,
      apiLocked: Boolean(skill?.locked),
      apiShaMatchesLock: Boolean(skill?.sha256 && skill?.locked_sha256 === skill?.sha256),
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  const lockPath = path.join(process.cwd(), "skills-lock.json");
  const lockExists = fs.existsSync(lockPath);
  let lockHasEntry = false;
  if (lockExists) {
    try {
      const lock = JSON.parse(fs.readFileSync(lockPath, "utf8"));
      const entries = lock.skills ?? lock;
      lockHasEntry = Boolean(entries && uploadedSkill.slug && entries[uploadedSkill.slug]);
    } catch (_) {
      lockHasEntry = false;
    }
  }
  const skillInstalledDisk = Boolean(uploadedSkill.slug)
    && fs.existsSync(path.join(process.cwd(), ".agents", "skills", uploadedSkill.slug, "SKILL.md"));
  await desktop.locator(".skills-top").scrollIntoViewIfNeeded();
  await desktop.waitForTimeout(300);
  await shot(desktop, SHOTS.desktopIntegrationsSkills);

  const deleteSkillResponse = desktop.waitForResponse((r) => /\/api\/integrations\/skills\/[^/]+$/.test(new URL(r.url()).pathname) && r.request().method() === "DELETE", { timeout: 8000 });
  await qaSkillRow.locator(".skill-row-actions .btn", { hasText: "Remove" }).click();
  await deleteSkillResponse;
  await desktop.waitForFunction(() => ![...document.querySelectorAll(".skill-row")].some((el) => el.textContent?.includes("QA Upload Skill")), null, { timeout: 8000 });
  const skillRemovedDisk = !uploadedSkill.slug || !fs.existsSync(path.join(process.cwd(), ".agents", "skills", uploadedSkill.slug));

  // Stability / anti-jitter: sample bounding boxes over live polling cycles across pages.
  const jitter = {};
  await desktop.locator('.desktop-rail .rail-btn[aria-label="Providers"]').click();
  await desktop.waitForSelector(".providers-view .prov-tab", { timeout: 8000 });
  await desktop.locator('.prov-tab[data-tab="agents"]').click();
  await desktop.waitForSelector('.agent-card[data-agent-slug="codex"]', { timeout: 10000 });
  await desktop.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".agents-panel .agent-card img.brand-logo")];
    return imgs.length === 23 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 10000 }).catch(() => {});
  jitter.agents = await measureJitter(desktop, [
    '.agent-card[data-agent-slug="codex"]',
    '.agent-card[data-agent-slug="claude-code"]',
    '.agent-card[data-agent-slug="cline"]',
    '.agent-unified-bar',
  ]);
  await desktop.locator('.prov-tab[data-tab="providers"]').click();
  await desktop.waitForSelector('.prov-card[data-provider-slug="groq"]', { timeout: 10000 });
  if (!(await desktop.locator(".drawer.open").count())) {
    await desktop.locator(".topbar .drawer-toggle").click();
    await desktop.waitForSelector(".drawer.open", { timeout: 5000 });
  }
  await desktop.locator('.drawer-tab', { hasText: "Overview" }).click();
  await desktop.waitForSelector(".drawer.open .metric-block", { timeout: 6000 });
  jitter.providers = await measureJitter(desktop, [
    '.prov-card[data-provider-slug="groq"]',
    '.prov-card[data-provider-slug="openai"]',
    '.prov-card[data-provider-slug="freellmapi"]',
    '.drawer.open .metric-block',
  ]);
  await desktop.locator('.desktop-rail .rail-btn[aria-label="Integrations"]').click();
  await desktop.waitForSelector(".installed-card", { timeout: 10000 });
  jitter.integrations = await measureJitter(desktop, [
    '.mcp-gate-bar',
    '.installed-card',
    '.int-tabs',
    '.drawer.open .metric-block',
    '.drawer.open .stat-cell',
  ]);
  await desktop.locator('.int-tab[data-tab="hub"]').click();
  await desktop.waitForSelector('.catalog-card[data-connector="github"]', { timeout: 10000 });
  jitter.integrationsHub = await measureJitter(desktop, [
    '.mcp-gate-bar',
    '.catalog-card[data-connector="github"]',
    '.cat-pill-bar',
    '.drawer.open .metric-block',
  ]);
  await desktop.locator('.desktop-rail .rail-btn[aria-label="New thread"]').click();
  await desktop.waitForSelector(".home .hero-logo", { timeout: 10000 });
  jitter.home = await measureJitter(desktop, [
    '.home .hero-logo',
    '.quick-pill',
    '.drawer.open .metric-block',
  ]);
  await desktop.locator('.desktop-rail .rail-btn[aria-label="Boardroom"]').click();
  await desktop.waitForSelector(".floor.meet-gallery .meet-tile", { timeout: 10000 });
  jitter.boardroom = await measureJitter(desktop, [
    '.floor.meet-gallery .meet-tile[data-role="founder"]',
    '.floor.meet-gallery .meet-tile[data-role="cto"]',
    '.floor.meet-gallery .meet-tile[data-role="qa"]',
    '[data-testid="captions-bar"]',
    '.stage-controls.meet-dock',
  ]);
  const jitterOk = Object.values(jitter).every((page) => page.ok === true && page.maxDelta === 0);
  report.desktop.jitter = jitter;

  // Equal row-height & top-bar overlap checks (1440x900 + 1280x800).
  const topbar = {};
  const rowHeights = {};
  topbar.home1440 = await checkTopbarOverlap(desktop);
  await desktop.locator('.desktop-rail .rail-btn[aria-label="Providers"]').click();
  await desktop.waitForSelector('.prov-card', { timeout: 10000 });
  topbar.providers1440 = await checkTopbarOverlap(desktop);
  rowHeights.providersSearch = await checkRowHeights(desktop, '.providers-view [data-provider-section="search"] .prov-card');
  rowHeights.providersModels = await checkRowHeights(desktop, '.providers-view [data-provider-section="models"] .prov-card');
  await desktop.locator('.prov-tab[data-tab="agents"]').click();
  await desktop.waitForSelector('.agent-card', { timeout: 10000 });
  rowHeights.agents = await checkRowHeights(desktop, '.agent-card');
  await desktop.locator('.desktop-rail .rail-btn[aria-label="Integrations"]').click();
  await desktop.waitForSelector('.installed-card', { timeout: 10000 });
  topbar.integrations1440 = await checkTopbarOverlap(desktop);
  rowHeights.integrationsInstalled = await checkRowHeights(desktop, '.installed-card');
  await desktop.locator('.int-tab[data-tab="hub"]').click();
  await desktop.waitForSelector('.catalog-card', { timeout: 10000 });
  rowHeights.integrationsHub = await checkRowHeights(desktop, '.catalog-card');
  await desktop.setViewportSize({ width: 1280, height: 800 });
  await desktop.waitForTimeout(300);
  topbar.integrations1280 = await checkTopbarOverlap(desktop);
  await desktop.setViewportSize({ width: 1440, height: 900 });
  const rowHeightsOk = Object.values(rowHeights).every((entry) => entry.ok === true);
  const topbarOverlapOk = Object.values(topbar).every((entry) => entry.ok === true);
  report.desktop.rowHeights = rowHeights;
  report.desktop.topbar = topbar;

  report.desktop.providers = {
    base: providersBase,
    addKeyModal: addKeyModalBase,
    importTab: importTabInfo,
    customTab: customTabInfo,
    addKeyStatus: addKeyRes.status(),
    pool: poolInfo,
    rotationMenu,
    rotationRoundRobin,
    rotationRestored,
    anthropicBridge: anthropicBridgeInfo,
    aliasMenu: aliasMenuInfo,
    agentsTab: agentsTabInfo,
    agentsRevealed,
    cleanup: cleanupProviders,
  };
  report.desktop.integrations = {
    installed: integrationsInstalled,
    connectAgents: connectAgentsInfo,
    inspect: inspectInfo,
    skillsBase,
    installEnabledWithValue,
    installDisabledAfterClear,
    uploadedSkill,
    lockExists,
    lockHasEntry,
    skillInstalledDisk,
    skillRemovedDisk,
    hubBase,
    dbFilterOk,
    oneClickOk,
    toolSearch: toolSearchInfo,
    mcpModal: mcpModalBase,
    mcpTransportMenu,
    mcpModalStillOpen,
    mcpCreatedStatus: mcpCreated.status(),
    hubServer: hubServerInfo,
    ctoDisplay,
    ctoWritePressed,
    ctoPersisted,
    permStatus: permRes.status(),
    qaHubDeleted,
    catalogModal: catalogModalInfo,
  };

  report.desktop.consoleErrors = report.consoleErrors.filter((line) => line.startsWith("[desktop]"));
  report.desktop.pageErrors = report.pageErrors.filter((line) => line.startsWith("[desktop]"));
  await desktopContext.close();

  /* ------------------------------------------------------------- mobile */
  const mobileContext = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
    locale: "en-US",
    colorScheme: "dark",
  });
  const mobile = await mobileContext.newPage();
  track(mobile, "mobile");
  await mobile.goto(baseUrl, { waitUntil: "networkidle", timeout: 30000 });
  await mobile.waitForSelector(".composer-input", { timeout: 8000 });
  await mobile.waitForFunction(() => document.fonts?.status === "loaded", null, { timeout: 8000 }).catch(() => {});
  // Always capture the empty Home state, even if the server already has threads.
  if (!(await mobile.locator(".home").count())) {
    await mobile.locator('.mobile-only[aria-label="Open navigation"]').click();
    await mobile.waitForSelector(".mobile-nav-sheet", { timeout: 5000 });
    await mobile.locator('.mobile-nav-sheet .rail-btn[aria-label="New thread"]').click();
    await mobile.waitForSelector(".home .hero-logo", { timeout: 8000 });
  }
  await mobile.waitForFunction(() => document.querySelectorAll(".quick-pill").length === 4, null, { timeout: 6000 });
  await mobile.waitForTimeout(700);

  const mobileHome = await mobile.evaluate(() => ({
    bottomNavVisible: Boolean(document.querySelector(".mobile-bottom-nav")?.getBoundingClientRect().height),
    bottomNavButtons: document.querySelectorAll(".mobile-bottom-nav .bottom-btn").length,
    railVisible: Boolean(document.querySelector(".desktop-rail .rail")?.getBoundingClientRect().width),
    drawerOpen: document.querySelector(".drawer")?.classList.contains("open"),
    drawerRect: document.querySelector(".drawer")?.getBoundingClientRect().toJSON(),
    composerVisible: Boolean(document.querySelector(".composer")?.getBoundingClientRect().height),
    quickPills: document.querySelectorAll(".quick-pill").length,
    hamburgerVisible: Boolean(document.querySelector(".mobile-only")?.getBoundingClientRect().height),
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));
  report.mobile.home = mobileHome;
  await shot(mobile, SHOTS.mobileHome);

  // Open Dashboard drawer from the finger-friendly bottom nav.
  await mobile.locator('.mobile-bottom-nav .bottom-btn', { hasText: "Dashboard" }).click();
  await mobile.waitForSelector(".drawer.open", { timeout: 6000 });
  await mobile.waitForSelector(".drawer.open .metric-number", { timeout: 10000 });
  await mobile.waitForTimeout(700);
  const mobileDrawer = await mobile.evaluate(() => {
    const drawer = document.querySelector(".drawer.open")?.getBoundingClientRect();
    return {
      drawerOpen: Boolean(drawer),
      drawerLeft: Math.round(drawer?.left ?? -1),
      drawerRight: Math.round(drawer?.right ?? -1),
      drawerWidth: Math.round(drawer?.width ?? 0),
      backdropVisible: Boolean(document.querySelector(".sheet-backdrop")),
      tabs: document.querySelectorAll(".drawer-tab").length,
      metric: document.querySelector(".metric-number")?.textContent?.trim(),
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  report.mobile.drawer = mobileDrawer;
  await shot(mobile, SHOTS.mobileDrawer);

  // Close the drawer with its close button and confirm the home canvas is visible again.
  await mobile.locator('.drawer.open button[aria-label="Close dashboard"]').click();
  await mobile.waitForFunction(() => !document.querySelector(".drawer.open"), null, { timeout: 5000 });
  await mobile.waitForSelector(".home .hero-logo", { timeout: 5000 });
  report.mobile.drawerClosed = true;

  // Providers on mobile: page, search/models sections, expanded pool, modal, and all tabs.
  await mobile.locator('.mobile-only[aria-label="Open navigation"]').click();
  await mobile.waitForSelector(".mobile-nav-sheet", { timeout: 5000 });
  await mobile.locator('.mobile-nav-sheet .rail-btn[aria-label="Providers"]').click();
  await mobile.waitForSelector(".providers-view .prov-card", { timeout: 10000 });
  await mobile.waitForSelector(".providers-view .prov-tabs", { timeout: 8000 });
  await mobile.waitForFunction(() => !document.querySelector(".mobile-nav-sheet"), null, { timeout: 5000 });
  await mobile.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".providers-view .prov-card img.brand-logo")];
    return imgs.length >= 45 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 12000 }).catch(() => {});
  await mobile.waitForTimeout(500);
  const mobileProviders = await mobile.evaluate(() => {
    const tabsEl = document.querySelector(".providers-view .prov-tabs");
    const clipped = [...document.querySelectorAll(".providers-view .prov-card, .providers-view .prov-banner, .providers-view .prov-filterbar, .providers-view .prov-section-head")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
    }).length;
    return {
      cards: document.querySelectorAll(".prov-card").length,
      searchCards: document.querySelectorAll('.providers-view [data-provider-section="search"] .prov-card').length,
      modelsCards: document.querySelectorAll('.providers-view [data-provider-section="models"] .prov-card').length,
      tabs: document.querySelectorAll(".providers-view .prov-tab").length,
      activeTab: document.querySelector(".providers-view .prov-tab.active")?.getAttribute("data-tab"),
      tabsScrollable: tabsEl ? getComputedStyle(tabsEl).overflowX : "",
      nativeSelects: document.querySelectorAll(".providers-view select").length,
      brandLogos: document.querySelectorAll(".providers-view .prov-card img.brand-logo").length,
      brandLogosBroken: [...document.querySelectorAll(".providers-view .prov-card img.brand-logo")]
        .filter((img) => !img.complete || img.naturalWidth <= 0).length,
      clipped,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileProviders);

  // Expand a multi-account pool on mobile.
  const mobilePoolCard = mobile.locator('.prov-card[data-provider-slug="freellmapi"]');
  await mobilePoolCard.scrollIntoViewIfNeeded();
  const mobilePoolToggle = mobilePoolCard.locator(".prov-pool-toggle");
  if ((await mobilePoolToggle.getAttribute("aria-expanded")) !== "true") await mobilePoolToggle.click();
  await mobilePoolCard.locator(".prov-pool").waitFor({ timeout: 5000 });
  await mobilePoolCard.locator(".prov-key-row").first().waitFor({ timeout: 8000 });
  await mobile.waitForTimeout(400);
  const mobileProvidersPool = await mobile.evaluate(() => {
    const pool = document.querySelector('.prov-card[data-provider-slug="freellmapi"] .prov-pool');
    const clipped = [...document.querySelectorAll('.prov-card[data-provider-slug="freellmapi"] .prov-pool, .prov-key-row')].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
    }).length;
    return {
      poolVisible: Boolean(pool),
      rotationSelect: Boolean(pool?.querySelector(".prov-rotation .glass-select")),
      accountRows: pool?.querySelectorAll(".prov-key-row").length ?? 0,
      clipped,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileProvidersPool);
  await mobile.evaluate(() => document.querySelector(".canvas-body")?.scrollTo({ top: 0 }));
  await mobile.waitForTimeout(250);

  // Add key modal on mobile: all three tabs.
  await mobile.locator(".add-key-btn").click();
  await mobile.waitForSelector(".glass-modal", { timeout: 5000 });
  await mobile.waitForTimeout(400);
  const mobileProviderModal = await mobile.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    const rect = modal.getBoundingClientRect();
    return {
      open: Boolean(modal),
      title: modal.querySelector(".glass-modal-head h2")?.textContent?.trim(),
      left: Math.round(rect.left), right: Math.round(rect.right), top: Math.round(rect.top), bottom: Math.round(rect.bottom),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
      tabs: modal.querySelectorAll(".prov-modal-tab").length,
      pickerItems: modal.querySelectorAll(".prov-picker-item").length,
      nativeSelects: modal.querySelectorAll("select").length,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileProvidersModal);
  await mobile.locator('.prov-modal-tab[data-add-tab="import"]').click();
  await mobile.waitForSelector(".prov-import-drop", { timeout: 5000 });
  await mobile.waitForTimeout(300);
  await shot(mobile, SHOTS.mobileProvidersModalImport);
  await mobile.locator('.prov-modal-tab[data-add-tab="custom"]').click();
  await mobile.waitForSelector('.glass-modal input[aria-label="Endpoint name"]', { timeout: 5000 });
  await mobile.waitForTimeout(300);
  await shot(mobile, SHOTS.mobileProvidersModalCustom);
  await mobile.locator('.glass-modal .icon-btn[aria-label^="Close "]').first().click();
  await mobile.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 5000 });

  // Mobile Agents tab: unified bar, 23 logos, Claude Code mapping modal.
  await mobile.locator('.prov-tab[data-tab="agents"]').click();
  await mobile.waitForSelector(".agent-card", { timeout: 10000 });
  await mobile.waitForFunction(() => document.querySelectorAll(".agent-card").length === 23, null, { timeout: 10000 });
  await mobile.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".agents-panel .agent-card img.brand-logo")];
    return imgs.length === 23 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 12000 }).catch(() => {});
  await mobile.waitForTimeout(450);
  const mobileProvidersAgents = await mobile.evaluate(() => {
    const keyValue = document.querySelector(".agent-key-value")?.textContent?.trim() ?? "";
    return {
      activeTab: document.querySelector(".prov-tab.active")?.getAttribute("data-tab"),
      cards: document.querySelectorAll(".agent-card").length,
      uniqueNames: new Set([...document.querySelectorAll(".agent-card .agent-title strong")].map((el) => el.textContent?.trim())).size,
      brandLogos: document.querySelectorAll(".agent-card img.brand-logo").length,
      brandLogosBroken: [...document.querySelectorAll(".agent-card img.brand-logo")]
        .filter((img) => !img.complete || img.naturalWidth <= 0).length,
      unifiedBar: Boolean(document.querySelector(".agent-unified-bar")),
      barMasked: keyValue,
      claudeMappingBtn: Boolean(document.querySelector('.agent-card[data-agent-slug="claude-code"] .claude-mapping-btn')),
      nativeSelects: document.querySelectorAll(".providers-view select").length,
      clipped: [...document.querySelectorAll(".providers-view .agent-card, .providers-view .agent-unified-bar, .providers-view .agent-quickstart-box")].filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
      }).length,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileProvidersAgents);

  await mobile.locator('.agent-card[data-agent-slug="claude-code"] .claude-mapping-btn').click();
  await mobile.waitForSelector(".glass-modal .anthropic-card", { timeout: 8000 });
  await mobile.waitForTimeout(400);
  const mobileClaudeMapping = await mobile.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    const rect = modal.getBoundingClientRect();
    return {
      aliasRows: modal.querySelectorAll(".anthropic-alias-row").length,
      aliasSelects: modal.querySelectorAll(".anthropic-alias-row .glass-select").length,
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
      clipped: [...modal.querySelectorAll(".anthropic-alias-row, .anthropic-card")].filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
      }).length,
      nativeSelects: modal.querySelectorAll("select").length,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileProvidersClaudeMapping);
  await mobile.locator('.glass-modal .icon-btn[aria-label^="Close "]').first().click();
  await mobile.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 5000 });

  // Integrations on mobile: Installed, Skills, MCP Hub & Apps.
  await mobile.locator('.mobile-only[aria-label="Open navigation"]').click();
  await mobile.waitForSelector(".mobile-nav-sheet", { timeout: 5000 });
  await mobile.locator('.mobile-nav-sheet .rail-btn[aria-label="Integrations"]').click();
  await mobile.waitForSelector(".integrations-view .installed-card", { timeout: 10000 });
  await mobile.waitForFunction(() => !document.querySelector(".mobile-nav-sheet"), null, { timeout: 5000 });
  await mobile.waitForTimeout(500);
  const mobileIntegrationsInstalled = await mobile.evaluate(() => {
    // .int-tabs is intentionally horizontally scrollable on narrow viewports; check cards and chips against the viewport.
    const clipped = [...document.querySelectorAll(".integrations-view .installed-card, .integrations-view .filter-chip")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
    }).length;
    return {
      tabs: document.querySelectorAll(".int-tab").length,
      installedCards: document.querySelectorAll(".installed-card").length,
      activeTab: document.querySelector(".int-tab.active")?.getAttribute("data-tab"),
      clipped,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileIntegrationsInstalled);

  await mobile.locator('.int-tab[data-tab="skills"]').click();
  await mobile.waitForSelector(".skill-dropzone", { timeout: 8000 });
  await mobile.waitForSelector(".skill-row", { timeout: 8000 });
  await mobile.waitForTimeout(450);
  const mobileIntegrationsSkills = await mobile.evaluate(() => {
    const clipped = [...document.querySelectorAll(".integrations-view .skill-dropzone, .integrations-view .skill-install-card, .integrations-view .skill-row")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
    }).length;
    return {
      dropzone: Boolean(document.querySelector(".skill-dropzone")),
      rows: document.querySelectorAll(".skill-row").length,
      clipped,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileIntegrationsSkills);

  await mobile.locator('.int-tab[data-tab="hub"]').click();
  await mobile.waitForSelector(".catalog-card", { timeout: 8000 });
  await mobile.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".integrations-view .catalog-card img.brand-logo-app")];
    return imgs.length >= 10 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 10000 }).catch(() => {});
  await mobile.waitForTimeout(450);
  const mobileIntegrationsHub = await mobile.evaluate(() => {
    const clipped = [...document.querySelectorAll(".integrations-view .catalog-card, .integrations-view .mcp-gate-bar, .integrations-view .tool-search-card")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
    }).length;
    const imgs = [...document.querySelectorAll(".integrations-view .catalog-card img.brand-logo-app")];
    return {
      catalogCards: document.querySelectorAll(".catalog-card").length,
      toolSearch: Boolean(document.querySelector(".tool-search-card")),
      brandLogosBroken: imgs.filter((img) => !img.complete || img.naturalWidth <= 0).length,
      clipped,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileIntegrationsHub);

  // Mobile Boardroom check: 390x844 zero horizontal overflow + logo-only provider pills.
  await mobile.locator('.mobile-bottom-nav .bottom-btn', { hasText: "Meet" }).click();
  await mobile.waitForSelector(".boardroom-stage", { timeout: 8000 });
  await mobile.waitForFunction(() => document.querySelectorAll(".floor .persona").length >= 5, null, { timeout: 8000 });
  await mobile.waitForFunction(() => {
    const imgs = [...document.querySelectorAll(".floor .tile-provider-pill img.brand-logo")];
    return imgs.length >= 5 && imgs.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 8000 });
  await mobile.waitForTimeout(350);
  const mobileBoardroom = await mobile.evaluate(() => ({
    tiles: document.querySelectorAll(".floor .meet-tile").length,
    providerPillsLogoOnly: [...document.querySelectorAll(".floor .tile-provider-pill")].every((p) => p.textContent?.trim() === ""),
    providerLogosBroken: [...document.querySelectorAll(".floor .tile-provider-pill img.brand-logo")].filter((img) => !img.complete || img.naturalWidth <= 0).length,
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));
  await shot(mobile, SHOTS.mobileBoardroom);

  // Mobile Employees check: 390x844 zero horizontal overflow.
  await mobile.locator('.mobile-only[aria-label="Open navigation"]').click();
  await mobile.waitForSelector(".mobile-nav-sheet", { timeout: 5000 });
  await mobile.locator('.mobile-nav-sheet .rail-btn[aria-label="Employees"]').click();
  await mobile.waitForSelector('[data-testid="employees-roster-grid"]', { timeout: 8000 });
  await mobile.waitForTimeout(300);
  const mobileEmployees = await mobile.evaluate(() => ({
    cards: document.querySelectorAll(".emp-card").length,
    nativeSelects: document.querySelectorAll("select").length,
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));
  await shot(mobile, "/tmp/orx-employees-mobile-390x844.png");
  report.mobile.employees = mobileEmployees;

  report.mobile.providers = mobileProviders;
  report.mobile.providersPool = mobileProvidersPool;
  report.mobile.providerModal = mobileProviderModal;
  report.mobile.providersAgents = mobileProvidersAgents;
  report.mobile.claudeMapping = mobileClaudeMapping;
  report.mobile.integrationsInstalled = mobileIntegrationsInstalled;
  report.mobile.integrationsSkills = mobileIntegrationsSkills;
  report.mobile.integrationsHub = mobileIntegrationsHub;
  report.mobile.boardroom = mobileBoardroom;
  report.mobile.consoleErrors = report.consoleErrors.filter((line) => line.startsWith("[mobile]"));
  report.mobile.pageErrors = report.pageErrors.filter((line) => line.startsWith("[mobile]"));
  await mobileContext.close();

  const wsUrls = report.websockets.map((item) => item.url);
  const desktopHomeOk = report.desktop.home.railVisible
    && report.desktop.home.bottomNavVisible === false
    && report.desktop.home.drawerOpen === true
    && report.desktop.home.drawerWidth >= 300
    && report.desktop.home.composerVisible === true
    && report.desktop.home.quickPills === 4
    && report.desktop.home.overflowX <= 0
    && storedAccent === "emerald"
    && swatches === 4
    && modelList.rows >= 3
    && modelList.harnessTabs >= 4;
  const boardroomStageOk = boardroomStage.roles.length === 5
    && boardroomStage.hasFounderTile === true
    && boardroomStage.providerPillCount === 5
    && boardroomStage.providerPillsLogoOnly === true
    && boardroomStage.providerPillsWithTooltip === true
    && boardroomStage.providerLogosBroken === 0
    && boardroomStage.maxTileRowDiff <= 1
    && (boardroomStage.captionsGapPx === null || boardroomStage.captionsGapPx >= 6)
    && boardroomStage.roles.every((role) => role.name && role.status && role.accent)
    && new Set(boardroomStage.roles.map((role) => role.accent)).size === 5
    && boardroomStage.starters.length === 4
    && boardroomStage.hasReset === true
    && boardroomStage.hasModeBadge === true
    && boardroomStage.hasControls === true
    && boardroomInfo.noGlobalComposer === true
    && boardroomStage.hasInterrupt === true
    && boardroomStage.liveChip === "Live"
    && boardroomStage.footers === 0
    && boardroomStage.overflowX <= 0
    && boardroomInfo.mentionCount >= 1
    && boardroomInfo.bridgeInfo.logos >= 2
    && boardroomInfo.bridgeInfo.logosBroken === 0
    && boardroomInfo.bridgeInfo.nativeSelects === 0;
  const desktopSceneOk = report.desktop.home.sceneInsideCenter === true
    && report.desktop.home.sceneParentIsCenter === true
    && report.desktop.home.scenePosition === "absolute"
    && report.desktop.home.sceneZ === 0
    && report.desktop.home.centerPanelBg === "rgba(0, 0, 0, 0)"
    && report.desktop.home.composerFootnote === false;
  const desktopBoardroomOk = boardroomInfo.personas >= 4
    && boardroomInfo.messages >= 2
    && Boolean(boardroomInfo.assistantText)
    && approvalInfo.pendingCards >= 1
    && approvalInfo.cardTasks >= 1
    && approvalInfo.customizeOpen === true
    && approvalInfo.drawerTab?.includes("Customize")
    && approvalInfo.overflowX <= 0
    && approvalInfo.approvedAfterClick === true
    && approvalInfo.pendingAfterClick === 0
    && boardroomStageOk;
  const mobileOk = mobileHome.bottomNavVisible === true
    && mobileHome.bottomNavButtons === 4
    && mobileHome.railVisible === false
    && mobileHome.drawerOpen === false
    && mobileHome.composerVisible === true
    && mobileHome.hamburgerVisible === true
    && mobileHome.quickPills === 4
    && mobileHome.overflowX <= 0
    && mobileDrawer.drawerOpen === true
    && mobileDrawer.backdropVisible === true
    && mobileDrawer.tabs === 3
    && mobileDrawer.drawerLeft >= 0
    && mobileDrawer.drawerRight <= 390
    && mobileDrawer.drawerWidth >= 330
    && mobileDrawer.overflowX <= 0;

  const tooltipOk = navTip.opacity === 1
    && navTip.content.includes("Worktrees")
    && navTip.width > 0
    && navTip.zIndex >= 120
    && navTip.railZ > navTip.centerZ
    && avatarTip.opacity === 1
    && avatarTip.content.includes("Profile")
    && avatarTipOpen.display === "none"
    && popInfo.inViewport === true
    && popInfo.topMostAtCenter === true
    && popInfo.overlapsCenter === true
    && popInfo.navTipOpacity === 1
    && popInfo.avatarExpanded === "true"
    && popInfo.zIndex >= 130
    && popInfo.railZ > popInfo.centerZ;
  const glassSelectOk = report.desktop.home.nativeSelects === 0
    && report.desktop.home.glassSelects >= 2
    && report.desktop.home.scrollbarWidth === "thin"
    && glassSelectInfo.portalToBody === true
    && glassSelectInfo.insideCenterPanel === false
    && glassSelectInfo.position === "fixed"
    && glassSelectInfo.zIndex >= 100
    && glassSelectInfo.inViewport === true
    && glassSelectInfo.options === 3
    && glassSelectInfo.activeCheckOpacity === 1
    && glassSelectInfo.expanded === "true"
    && /Mode: (Autonomous Sprint|Boardroom Meet)/.test(glassSelectInfo.afterKeyboard ?? "")
    && !glassSelectInfo.afterKeyboard?.includes("Direct Chat")
    && glassSelectInfo.closedOnEscape === true
    && glassSelectInfo.restored?.includes("Direct Chat");
  const scenesOk = sceneInfo.buttons === 6 && sceneInfo.storedOrbital === "orbital";
  const providersOk = providersBase.railActive === true
    && /\d+ of \d+ providers configured · \d+ keys?/.test(providersBase.stats)
    && providersBase.tabs.length === 2
    && providersBase.tabs.map((item) => item.key).join(",") === "providers,agents"
    && providersBase.activeTab === "providers"
    && providersBase.nativeSelects === 0
    && providersBase.cards >= 40
    && providersBase.searchSection === true && providersBase.modelsSection === true
    && providersBase.searchCards === 10 && providersBase.modelsCards >= 30
    && /never for chat/.test(providersBase.searchSubtitle)
    && providersBase.banner === true && /No-key providers available/.test(providersBase.bannerText)
    && providersBase.headerActions.checkAll === true
    && providersBase.headerActions.exportBtn === true
    && providersBase.headerActions.addKey === true
    && providersBase.brandLogos >= 45 && providersBase.brandLogosBroken === 0
    && providersBase.freeLlmapiBranding === false
    && providersBase.scrollbarWidth === "thin"
    && providersBase.overflowX <= 0
    && addKeyModalBase.title === "Add key"
    && addKeyModalBase.tabs.length === 3
    && addKeyModalBase.tabs.map((item) => item.key).join(",") === "key,import,custom"
    && addKeyModalBase.activeTab === "key"
    && addKeyModalBase.pickerItems >= 1
    && addKeyModalBase.brandLogos >= 1 && addKeyModalBase.brandLogosBroken === 0
    && addKeyModalBase.hideAddedChecked === true
    && addKeyModalBase.pasteSeveral === true
    && addKeyModalBase.nativeSelects === 0
    && addKeyModalBase.inViewport === true
    && addKeyModalBase.portalToBody === true
    && importTabInfo.activeTab === "import"
    && importTabInfo.previewRows === 1
    && /Cerebras/.test(importTabInfo.previewText)
    && /qa-i\.\.\.9876/.test(importTabInfo.previewText)
    && importTabInfo.rawSecretInDom === false
    && importTabInfo.previewBrandLogo === true
    && importTabInfo.nativeSelects === 0
    && customTabInfo.activeTab === "custom"
    && customTabInfo.fields >= 4
    && customTabInfo.glassSelects >= 1
    && customTabInfo.protocolLabel?.includes("OpenAI-compatible")
    && customTabInfo.nativeSelects === 0
    && (addKeyRes.status() === 200 || addKeyRes.status() === 201)
    && poolInfo.mask === "qa-g...1234"
    && poolInfo.rawSecretInDom === false
    && poolInfo.rawSecretInApi === false
    && poolInfo.rawSecretInExport === false
    && poolInfo.inlineKeyStats >= 3
    && rotationMenu.portalToBody === true
    && rotationMenu.options.length === 4
    && rotationMenu.zIndex >= 250
    && rotationMenu.inViewport === true
    && Boolean(rotationRoundRobin?.includes("Round-Robin"))
    && Boolean(rotationRestored?.includes("Priority"))
    && anthropicBridgeInfo.aliasRows === 3 && anthropicBridgeInfo.aliasSelects === 3
    && anthropicBridgeInfo.baseUrl.endsWith("/anthropic")
    && anthropicBridgeInfo.snippets >= 2
    && anthropicBridgeInfo.nativeSelects === 0
    && anthropicBridgeInfo.inViewport === true
    && aliasMenuInfo.portalToBody === true && aliasMenuInfo.options >= 2 && aliasMenuInfo.zIndex >= 250 && aliasMenuInfo.inViewport === true
    && agentsTabInfo.activeTab === "agents"
    && agentsTabInfo.cards === 23 && agentsTabInfo.uniqueNames === 23
    && agentsTabInfo.names[0] === "Claude Code" && agentsTabInfo.names[22] === "Generic OpenAI client"
    && agentsTabInfo.quickStart === true && agentsTabInfo.revealToggle === true
    && agentsTabInfo.quickStartLine.startsWith("export OPENAI_BASE_URL=")
    && agentsTabInfo.unifiedBar === true
    && /^https?:\/\//.test(agentsTabInfo.barBaseUrl)
    && agentsTabInfo.barMasked.startsWith("orx_") && agentsTabInfo.barMasked.includes("...")
    && agentsTabInfo.barShow && agentsTabInfo.barCopy && agentsTabInfo.barRegenerate
    && agentsTabInfo.brandLogos === 23 && agentsTabInfo.brandLogosBroken === 0
    && agentsTabInfo.claudeMappingBtn === true
    && agentsTabInfo.docsLinks === 23 && agentsTabInfo.setupBlocks >= 46
    && agentsTabInfo.maskedKeyShown === true
    && agentsTabInfo.nativeSelects === 0
    && agentsTabInfo.freeLlmapiBranding === false
    && agentsTabInfo.overflowX <= 0
    && agentsRevealed.allRevealed === true && agentsRevealed.barRevealed === true
    && cleanupProviders.deleted === true
    && cleanupProviders.groqKeyCountAfter === 0
    && cleanupProviders.groqConfiguredAfter === false;
  const integrationsOk = integrationsInstalled.railActive === true
    && integrationsInstalled.gateBar === true
    && integrationsInstalled.gateUrl.endsWith("/mcp")
    && integrationsInstalled.gateKey.startsWith("orx_")
    && integrationsInstalled.connectAgentsBtn === true
    && integrationsInstalled.syncCatalogBtn === true
    && integrationsInstalled.addCustomMcpBtn === true
    && integrationsInstalled.freeLlmapiBranding === false
    && integrationsInstalled.tabs.length === 3
    && integrationsInstalled.tabs[0]?.key === "installed"
    && integrationsInstalled.tabs[0]?.active === true
    && integrationsInstalled.tabs[1]?.key === "hub"
    && integrationsInstalled.tabs[2]?.key === "skills"
    && integrationsInstalled.filters === 4
    && integrationsInstalled.installedCards >= 1
    && integrationsInstalled.installedKinds.mcp >= 1
    && integrationsInstalled.summaryChips >= 4
    && integrationsInstalled.nativeSelects === 0
    && integrationsInstalled.overflowX <= 0
    && connectAgentsInfo.cards === 8
    && connectAgentsInfo.brandLogos === 8
    && connectAgentsInfo.brandLogosBroken === 0
    && connectAgentsInfo.inViewport === true
    && connectAgentsInfo.overflowX <= 0
    && inspectInfo.open === true
    && inspectInfo.tools >= 1
    && inspectInfo.inViewport === true
    && skillsBase.tabActive === true
    && skillsBase.rows >= 1
    && skillsBase.dropzone === true
    && skillsBase.installDisabledEmpty === true
    && skillsBase.fileInput === true
    && skillsBase.githubPlaceholder.length > 0
    && skillsBase.overflowX <= 0
    && installEnabledWithValue === true
    && installDisabledAfterClear === true
    && uploadedSkill.slug === "qa-upload-skill"
    && uploadedSkill.lockVerifiedChip === true
    && uploadedSkill.sha256Shown === true
    && uploadedSkill.apiLocked === true
    && uploadedSkill.apiShaMatchesLock === true
    && uploadedSkill.overflowX <= 0
    && lockExists === true
    && lockHasEntry === true
    && skillInstalledDisk === true
    && skillRemovedDisk === true
    && hubBase.tabActive === true
    && hubBase.catalogCards >= 24
    && hubBase.categoryPills >= 8
    && hubBase.brandLogos >= 10
    && hubBase.brandLogosBroken === 0
    && hubBase.githubCatalog === true
    && hubBase.toolSearchCard === true
    && hubBase.nativeSelects === 0
    && hubBase.overflowX <= 0
    && dbFilterOk === true
    && oneClickOk === true
    && /matched of/.test(toolSearchInfo.meta)
    && mcpModalBase.title === "Add Custom MCP"
    && mcpModalBase.nativeSelects === 0
    && mcpModalBase.glassSelects >= 1
    && mcpModalBase.inViewport === true
    && mcpTransportMenu.portalToBody === true
    && mcpTransportMenu.options.length === 3
    && mcpTransportMenu.inViewport === true
    && mcpModalStillOpen === true
    && (mcpCreated.status() === 200 || mcpCreated.status() === 201)
    && hubServerInfo.permRows === 5
    && hubServerInfo.permButtons === 15
    && hubServerInfo.maskedEnvChip === true
    && hubServerInfo.maskedHeaderChip === true
    && hubServerInfo.rawEnvInDom === false
    && hubServerInfo.rawEnvInApi === false
    && hubServerInfo.rawHeaderInApi === false
    && ctoPersisted === "write"
    && ctoWritePressed === true
    && permRes.status() === 200
    && qaHubDeleted === true
    && Boolean(catalogModalInfo.title?.includes("GitHub"))
    && catalogModalInfo.fields >= 1
    && catalogModalInfo.inViewport === true;
  const mobileViewsOk = mobileProviders.cards >= 40
    && mobileProviders.searchCards === 10 && mobileProviders.modelsCards >= 30
    && mobileProviders.tabs === 2 && mobileProviders.activeTab === "providers"
    && mobileProviders.tabsScrollable === "auto"
    && mobileProviders.nativeSelects === 0
    && mobileProviders.brandLogos >= 45 && mobileProviders.brandLogosBroken === 0
    && mobileProviders.clipped === 0
    && mobileProviders.overflowX <= 0
    && mobileProvidersPool.poolVisible === true
    && mobileProvidersPool.rotationSelect === true
    && mobileProvidersPool.accountRows >= 1
    && mobileProvidersPool.clipped === 0
    && mobileProvidersPool.overflowX <= 0
    && mobileProviderModal.open === true
    && mobileProviderModal.title === "Add key"
    && mobileProviderModal.tabs === 3
    && mobileProviderModal.pickerItems >= 1
    && mobileProviderModal.inViewport === true
    && mobileProviderModal.nativeSelects === 0
    && mobileProviderModal.overflowX <= 0
    && mobileProvidersAgents.activeTab === "agents"
    && mobileProvidersAgents.cards === 23 && mobileProvidersAgents.uniqueNames === 23
    && mobileProvidersAgents.brandLogos === 23 && mobileProvidersAgents.brandLogosBroken === 0
    && mobileProvidersAgents.unifiedBar === true
    && mobileProvidersAgents.barMasked.startsWith("orx_") && mobileProvidersAgents.barMasked.includes("...")
    && mobileProvidersAgents.claudeMappingBtn === true
    && mobileProvidersAgents.nativeSelects === 0
    && mobileProvidersAgents.clipped === 0 && mobileProvidersAgents.overflowX <= 0
    && mobileClaudeMapping.aliasRows === 3 && mobileClaudeMapping.aliasSelects === 3
    && mobileClaudeMapping.inViewport === true
    && mobileClaudeMapping.clipped === 0
    && mobileClaudeMapping.nativeSelects === 0
    && mobileClaudeMapping.overflowX <= 0
    && mobileIntegrationsInstalled.tabs === 3
    && mobileIntegrationsInstalled.activeTab === "installed"
    && mobileIntegrationsInstalled.clipped === 0
    && mobileIntegrationsInstalled.overflowX <= 0
    && mobileIntegrationsSkills.dropzone === true
    && mobileIntegrationsSkills.rows >= 1
    && mobileIntegrationsSkills.clipped === 0
    && mobileIntegrationsSkills.overflowX <= 0
    && mobileIntegrationsHub.catalogCards >= 24
    && mobileIntegrationsHub.brandLogosBroken === 0
    && mobileIntegrationsHub.toolSearch === true
    && mobileIntegrationsHub.clipped === 0
    && mobileIntegrationsHub.overflowX <= 0
    && mobileBoardroom.tiles >= 5
    && mobileBoardroom.providerPillsLogoOnly === true
    && mobileBoardroom.providerLogosBroken === 0
    && mobileBoardroom.overflowX <= 0;

  report.websocketsSeen = [...new Set(wsUrls)];
  report.ok = report.consoleErrors.length === 0
    && report.pageErrors.length === 0
    && report.httpErrors.length === 0
    && report.failedRequests.length === 0
    && wsUrls.some((url) => url.endsWith("/ws/events"))
    && wsUrls.some((url) => url.endsWith("/ws/boardroom"))
    && desktopHomeOk
    && desktopSceneOk
    && tooltipOk
    && scenesOk
    && glassSelectOk
    && desktopBoardroomOk
    && providersOk
    && jitterOk
    && rowHeightsOk
    && topbarOverlapOk
    && integrationsOk
    && mobileOk
    && mobileViewsOk
    && report.screenshots.every((file) => fs.existsSync(file));
  report.checks = {
    desktopHomeOk,
    desktopSceneOk,
    tooltipOk,
    scenesOk,
    glassSelectOk,
    desktopBoardroomOk,
    providersOk,
    jitterOk,
    rowHeightsOk,
    topbarOverlapOk,
    integrationsOk,
    mobileOk,
    mobileViewsOk,
  };
} catch (error) {
  report.ok = false;
  report.failure = String(error && error.stack ? error.stack : error);
} finally {
  await browser.close();
}

console.log(JSON.stringify(report, null, 2));
process.exit(report.ok ? 0 : 1);
