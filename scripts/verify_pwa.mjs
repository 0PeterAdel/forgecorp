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
  mobileHome: "/tmp/forgecorp-mobile-home-390x844.png",
  mobileDrawer: "/tmp/forgecorp-mobile-drawer-390x844.png",
  desktopProvidersOpen: "/tmp/orx-desktop-providers-1440x900.png",
  desktopProvidersClosed: "/tmp/orx-desktop-providers-drawer-open-1440x900.png",
  desktopProvidersModal: "/tmp/orx-desktop-providers-modal-1440x900.png",
  desktopIntegrationsInstalled: "/tmp/orx-desktop-integrations-installed-1440x900.png",
  desktopIntegrationsClosed: "/tmp/orx-desktop-integrations-drawer-open-1440x900.png",
  desktopIntegrationsSkills: "/tmp/orx-desktop-integrations-skills-1440x900.png",
  desktopIntegrationsMcpModal: "/tmp/orx-desktop-integrations-mcp-modal-1440x900.png",
  desktopIntegrationsHub: "/tmp/orx-desktop-integrations-hub-1440x900.png",
  mobileProviders: "/tmp/orx-mobile-providers-390x844.png",
  mobileProvidersModal: "/tmp/orx-mobile-providers-modal-390x844.png",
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

  // Boardroom: live WS turn, then end-meeting compiles a pending approval card.
  await desktop.locator('.desktop-rail .rail-btn[aria-label="Boardroom"]').click();
  await desktop.waitForSelector(".boardroom-stage", { timeout: 8000 });
  await desktop.waitForFunction(() => document.querySelectorAll(".floor .persona").length >= 4, null, { timeout: 8000 });
  await desktop.waitForFunction(() => document.querySelector(".stage-head .led")?.classList.contains("ok"), null, { timeout: 10000 });
  if (!(await desktop.locator(".agenda-card").count())) {
    await desktop.locator(".reset-btn").click();
    await desktop.waitForSelector(".agenda-card", { timeout: 6000 });
  }
  const boardroomStage = await desktop.evaluate(() => ({
    roles: [...document.querySelectorAll(".floor .persona")].map((el) => ({
      name: el.querySelector(".persona-name")?.textContent?.trim(),
      status: el.querySelector(".persona-status")?.textContent?.trim(),
      accent: getComputedStyle(el).getPropertyValue("--role").trim(),
    })),
    starters: [...document.querySelectorAll(".agenda-card")].map((el) => el.textContent?.trim()),
    hasReset: Boolean(document.querySelector(".reset-btn")),
    hasModeBadge: Boolean(document.querySelector(".stage-head .mode-chip")),
    hasControls: ["ptt-button", "end-meeting"].every((id) => Boolean(document.querySelector(`[data-testid="${id}"]`))),
    hasInterrupt: Boolean(document.querySelector(".interrupt-btn")),
    liveChip: document.querySelector(".stage-live")?.textContent?.trim(),
    footers: document.querySelectorAll(".composer-footnote").length,
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));
  await desktop.locator(".composer-input").fill("CTO plan the launch sprint for the new export endpoint");
  await desktop.locator(".send-btn").click();
  await desktop.waitForFunction(() => {
    const assistants = [...document.querySelectorAll(".msg.assistant")];
    return assistants.length >= 1 && !document.querySelector(".msg .thinking") && !document.querySelector(".msg .spinner");
  }, null, { timeout: 25000 });
  await desktop.waitForTimeout(500);
  const boardroomInfo = await desktop.evaluate(() => ({
    personas: document.querySelectorAll(".floor .persona").length,
    messages: document.querySelectorAll(".conversation .msg-row").length,
    assistantText: document.querySelector(".msg.assistant .msg-text")?.textContent?.slice(0, 240),
    speakingOrIdle: document.querySelector(".stage-head .meta-chip")?.textContent?.trim(),
  }));

  // End meeting & compile sprint -> pending 1-tap approval card inside the boardroom thread.
  await desktop.locator('[data-testid="end-meeting"]').click();
  await desktop.waitForSelector(".approval-card.pending", { timeout: 90000 });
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
  await desktop.waitForSelector(".providers-view .kpi-card", { timeout: 10000 });
  await desktop.waitForSelector(".providers-view .prov-card", { timeout: 10000 });
  await desktop.waitForFunction(() => document.querySelectorAll(".providers-view .kpi-card").length === 4, null, { timeout: 6000 });
  await desktop.waitForTimeout(500);

  const providersBase = await desktop.evaluate(() => ({
    railActive: document.querySelector('.desktop-rail .rail-btn[aria-label="Providers"]')?.classList.contains("active") === true,
    kpis: [...document.querySelectorAll(".providers-view .kpi-card")].map((el) => ({
      key: el.getAttribute("data-kpi"),
      label: el.querySelector(".kpi-label")?.textContent?.trim(),
      value: el.querySelector(".kpi-value")?.textContent?.trim(),
    })),
    cards: document.querySelectorAll(".providers-view .prov-card").length,
    nativeSelects: document.querySelectorAll(".providers-view select").length,
    rotationSelects: document.querySelectorAll(".providers-view .prov-rotation .glass-select").length,
    routerSelect: Boolean(document.querySelector(".providers-view .router-card .glass-select")),
    scrollbarWidth: getComputedStyle(document.querySelector(".canvas-body")).scrollbarWidth,
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));

  const provCard = desktop.locator(".prov-card").first();
  const provName = await provCard.getAttribute("data-provider-name");
  const poolToggle = provCard.locator(".prov-pool-toggle");
  if ((await poolToggle.getAttribute("aria-expanded")) !== "true") {
    await poolToggle.click();
  }
  await desktop.waitForSelector(".prov-card .prov-pool", { timeout: 5000 });
  await desktop.waitForTimeout(350);

  // Add a real key to the multi-key pool: masked in UI, never echoed raw by the API.
  const qaProviderSecret = "qa-secret-key-1234";
  await provCard.locator(".prov-add-key-label input").fill("QA Pool Key");
  await provCard.locator(".prov-add-key-secret input").fill(qaProviderSecret);
  await provCard.locator(".prov-add-key-btn").click();
  const poolRow = provCard.locator(".prov-key-row", { hasText: "QA Pool Key" });
  await poolRow.waitFor({ timeout: 10000 });
  await desktop.waitForTimeout(350);
  const poolInfo = await desktop.evaluate(async (secret) => {
    const row = [...document.querySelectorAll(".prov-key-row")].find((el) => el.textContent?.includes("QA Pool Key"));
    const apiText = await fetch("/api/providers").then((r) => r.text());
    return {
      mask: row?.querySelector(".prov-key-mask")?.textContent?.trim() ?? "",
      rawSecretInDom: document.body.innerText.includes(secret),
      rawSecretInApi: apiText.includes(secret),
      healthChip: row?.querySelector(".prov-key-health")?.textContent?.trim() ?? "",
    };
  }, qaProviderSecret);
  await shot(desktop, SHOTS.desktopProvidersOpen);

  await desktop.locator(".topbar .drawer-toggle").click();
  await desktop.waitForFunction(() => !document.querySelector(".drawer.open"), null, { timeout: 5000 });
  await desktop.waitForTimeout(450);
  await shot(desktop, SHOTS.desktopProvidersClosed);
  await desktop.locator(".topbar .drawer-toggle").click();
  await desktop.waitForSelector(".drawer.open", { timeout: 5000 });
  await desktop.waitForTimeout(350);

  // Rotation GlassSelect: portaled menu, 3 strategies, real PUT + reload.
  const rotationTrigger = provCard.locator(".prov-rotation .glass-select-trigger");
  await rotationTrigger.click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  await desktop.waitForTimeout(260);
  const rotationMenu = await desktop.evaluate(() => {
    const menu = document.querySelector(".glass-select-menu");
    const rect = menu.getBoundingClientRect();
    return {
      portalToBody: menu.parentElement === document.body,
      options: [...menu.querySelectorAll(".glass-select-option")].map((el) => el.textContent?.trim()),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
    };
  });
  const rotationResponse = desktop.waitForResponse((r) => /\/api\/providers\/\d+$/.test(new URL(r.url()).pathname) && r.request().method() === "PUT", { timeout: 8000 });
  await desktop.locator(".glass-select-menu .glass-select-option", { hasText: "Round robin" }).click();
  await rotationResponse;
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  await desktop.waitForFunction(() => document.querySelector(".prov-card .prov-rotation .glass-select-trigger")?.textContent?.includes("Round robin"), null, { timeout: 8000 });
  const rotationRoundRobin = (await rotationTrigger.textContent())?.trim();
  await rotationTrigger.click();
  await desktop.waitForSelector(".glass-select-menu", { timeout: 4000 });
  const restoreResponse = desktop.waitForResponse((r) => /\/api\/providers\/\d+$/.test(new URL(r.url()).pathname) && r.request().method() === "PUT", { timeout: 8000 });
  await desktop.locator(".glass-select-menu .glass-select-option", { hasText: "Priority" }).click();
  await restoreResponse;
  await desktop.waitForFunction(() => !document.querySelector(".glass-select-menu"), null, { timeout: 4000 });
  await desktop.waitForFunction(() => document.querySelector(".prov-card .prov-rotation .glass-select-trigger")?.textContent?.includes("Priority"), null, { timeout: 8000 });
  const rotationRestored = (await rotationTrigger.textContent())?.trim();

  // Remove the QA key so the pool returns to its original state.
  await poolRow.locator(".prov-key-delete").click();
  await desktop.waitForFunction(() => ![...document.querySelectorAll(".prov-key-row")].some((el) => el.textContent?.includes("QA Pool Key")), null, { timeout: 8000 });

  // Add Provider modal: presets, custom GlassSelect, real create + delete.
  await desktop.locator(".add-provider-btn").click();
  await desktop.waitForSelector(".glass-modal", { timeout: 5000 });
  await desktop.waitForTimeout(350);
  const providerModalInfo = await desktop.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    const rect = modal.getBoundingClientRect();
    return {
      title: modal.querySelector(".glass-modal-head h2")?.textContent?.trim(),
      presets: document.querySelectorAll(".glass-modal .preset-chip").length,
      nativeSelects: modal.querySelectorAll("select").length,
      glassSelects: modal.querySelectorAll(".glass-select").length,
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
      portalToBody: modal.closest(".glass-modal-backdrop")?.parentElement === document.body,
    };
  });
  await desktop.locator(".glass-modal .preset-chip", { hasText: "Custom" }).click();
  await shot(desktop, SHOTS.desktopProvidersModal);
  await desktop.locator('.glass-modal input[aria-label="Provider name"]').fill("QA Custom Provider");
  await desktop.locator('.glass-modal input[aria-label="Base URL"]').fill("http://127.0.0.1:9/v1");
  const createResponse = desktop.waitForResponse((r) => new URL(r.url()).pathname === "/api/providers" && r.request().method() === "POST", { timeout: 8000 });
  await desktop.locator(".glass-modal .create-provider-submit").click();
  const created = await createResponse;
  await desktop.waitForFunction(() => !document.querySelector(".glass-modal"), null, { timeout: 6000 });
  const qaProvCard = desktop.locator('.prov-card[data-provider-name="QA Custom Provider"]');
  await qaProvCard.waitFor({ timeout: 8000 });
  const providerCreated = (created.status() === 200 || created.status() === 201) && (await qaProvCard.count()) === 1;
  const qaProvCountBeforeDelete = await qaProvCard.count();
  const deleteProvResponse = desktop.waitForResponse((r) => /\/api\/providers\/\d+$/.test(new URL(r.url()).pathname) && r.request().method() === "DELETE", { timeout: 8000 });
  await qaProvCard.locator(".prov-delete").click();
  await deleteProvResponse;
  await desktop.waitForFunction(() => !document.querySelector('.prov-card[data-provider-name="QA Custom Provider"]'), null, { timeout: 8000 });

  await desktop.locator('.desktop-rail .rail-btn[aria-label="Integrations"]').click();
  await desktop.waitForSelector(".integrations-view .int-tabs", { timeout: 10000 });
  await desktop.waitForSelector(".installed-card", { timeout: 10000 });
  await desktop.waitForFunction(() => !document.querySelector(".integrations-view .empty-card")?.textContent?.includes("Loading integrations"), null, { timeout: 8000 });
  await desktop.waitForTimeout(450);

  const integrationsInstalled = await desktop.evaluate(() => ({
    railActive: document.querySelector('.desktop-rail .rail-btn[aria-label="Integrations"]')?.classList.contains("active") === true,
    tabs: [...document.querySelectorAll(".int-tab")].map((el) => ({ key: el.getAttribute("data-tab"), label: el.textContent?.trim(), active: el.classList.contains("active") })),
    filters: document.querySelectorAll(".filter-chip").length,
    installedCards: document.querySelectorAll(".installed-card").length,
    installedKinds: {
      mcp: document.querySelectorAll('.installed-card[data-install-kind="mcp"]').length,
      skill: document.querySelectorAll('.installed-card[data-install-kind="skill"]').length,
      app: document.querySelectorAll('.installed-card[data-install-kind="app"]').length,
    },
    summaryChips: document.querySelectorAll(".int-summary-strip .meta-chip").length,
    nativeSelects: document.querySelectorAll(".integrations-view select").length,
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

  // Inspect tools drawer from the internal installed MCP server.
  await desktop.locator('.installed-card[data-install-kind="mcp"]').first().locator(".installed-actions .btn", { hasText: "Inspect Tools" }).click();
  await desktop.waitForSelector(".int-tools-drawer", { timeout: 5000 });
  await desktop.waitForTimeout(350);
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

  // MCP Hub & Apps tab: catalog, custom server modal, masked secrets, permissions.
  await desktop.locator('.int-tab[data-tab="hub"]').click();
  await desktop.waitForSelector(".add-mcp-btn", { timeout: 8000 });
  await desktop.waitForSelector(".catalog-card", { timeout: 8000 });
  await desktop.waitForTimeout(400);
  const hubBase = await desktop.evaluate(() => ({
    tabActive: document.querySelector('.int-tab[data-tab="hub"]')?.classList.contains("active") === true,
    catalogCards: document.querySelectorAll(".catalog-card").length,
    githubCatalog: Boolean(document.querySelector('.catalog-card[data-connector="github"]')),
    servers: document.querySelectorAll(".hub-server-card").length,
    toolSearchCard: Boolean(document.querySelector(".tool-search-card")),
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
  }));

  // Progressive tool search over the internal server's exposed tools.
  await desktop.locator('input[aria-label="Search MCP tools"]').fill("meeting");
  await desktop.locator(".tool-search-card .btn", { hasText: "Search" }).click();
  await desktop.waitForSelector(".tool-search-meta", { timeout: 8000 });
  await desktop.waitForTimeout(300);
  const toolSearchInfo = await desktop.evaluate(() => ({
    meta: document.querySelector(".tool-search-meta")?.textContent?.trim() ?? "",
    hits: document.querySelectorAll(".tool-hit").length,
  }));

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
  await qaHubCard.scrollIntoViewIfNeeded();
  await desktop.waitForTimeout(400);
  await shot(desktop, SHOTS.desktopIntegrationsHub);

  const mcpDeleteResponse = desktop.waitForResponse((r) => /\/api\/integrations\/mcp\/\d+$/.test(new URL(r.url()).pathname) && r.request().method() === "DELETE", { timeout: 8000 });
  await qaHubCard.locator('.hub-server-actions button[aria-label^="Delete MCP server"]').click();
  await mcpDeleteResponse;
  await desktop.waitForFunction(() => !document.querySelector('.hub-server-card[data-mcp-server="QA Hub Server"]'), null, { timeout: 8000 });
  const qaHubDeleted = await desktop.evaluate(async () => {
    const summary = await fetch("/api/integrations/summary").then((r) => r.json());
    return !(summary.mcp_servers ?? []).some((item) => item.name === "QA Hub Server")
      && !document.querySelector('.hub-server-card[data-mcp-server="QA Hub Server"]');
  });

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

  report.desktop.providers = {
    base: providersBase,
    name: provName,
    pool: poolInfo,
    rotationMenu,
    rotationRoundRobin,
    rotationRestored,
    modal: providerModalInfo,
    createdStatus: created.status(),
    providerCreated,
    qaProvCountBeforeDelete,
  };
  report.desktop.integrations = {
    installed: integrationsInstalled,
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

  // Providers on mobile: page, multi-key pool layout, Add Provider modal.
  await mobile.locator('.mobile-only[aria-label="Open navigation"]').click();
  await mobile.waitForSelector(".mobile-nav-sheet", { timeout: 5000 });
  await mobile.locator('.mobile-nav-sheet .rail-btn[aria-label="Providers"]').click();
  await mobile.waitForSelector(".providers-view .prov-card", { timeout: 10000 });
  await mobile.waitForFunction(() => document.querySelectorAll(".providers-view .kpi-card").length === 4, null, { timeout: 6000 });
  await mobile.waitForFunction(() => !document.querySelector(".mobile-nav-sheet"), null, { timeout: 5000 });
  await mobile.waitForTimeout(500);
  const mobileProviders = await mobile.evaluate(() => {
    const clipped = [...document.querySelectorAll(".providers-view .kpi-card, .providers-view .router-card, .providers-view .prov-card")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
    }).length;
    return {
      cards: document.querySelectorAll(".prov-card").length,
      kpis: document.querySelectorAll(".providers-view .kpi-card").length,
      nativeSelects: document.querySelectorAll(".providers-view select").length,
      clipped,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileProviders);

  await mobile.locator(".add-provider-btn").click();
  await mobile.waitForSelector(".glass-modal", { timeout: 5000 });
  await mobile.waitForTimeout(400);
  const mobileProviderModal = await mobile.evaluate(() => {
    const modal = document.querySelector(".glass-modal");
    const rect = modal.getBoundingClientRect();
    return {
      open: Boolean(modal),
      left: Math.round(rect.left), right: Math.round(rect.right), top: Math.round(rect.top), bottom: Math.round(rect.bottom),
      inViewport: rect.left >= 0 && rect.top >= 0 && rect.right <= window.innerWidth && rect.bottom <= window.innerHeight,
      presets: modal.querySelectorAll(".preset-chip").length,
      nativeSelects: modal.querySelectorAll("select").length,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileProvidersModal);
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
    const clipped = [...document.querySelectorAll(".integrations-view .int-tab, .integrations-view .installed-card, .integrations-view .filter-chip")].filter((el) => {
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
  await mobile.waitForSelector(".add-mcp-btn", { timeout: 8000 });
  await mobile.waitForSelector(".catalog-card", { timeout: 8000 });
  await mobile.waitForTimeout(450);
  const mobileIntegrationsHub = await mobile.evaluate(() => {
    const clipped = [...document.querySelectorAll(".integrations-view .catalog-card, .integrations-view .hub-server-card, .integrations-view .tool-search-card")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
    }).length;
    return {
      catalogCards: document.querySelectorAll(".catalog-card").length,
      toolSearch: Boolean(document.querySelector(".tool-search-card")),
      clipped,
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
    };
  });
  await shot(mobile, SHOTS.mobileIntegrationsHub);
  report.mobile.providers = mobileProviders;
  report.mobile.providerModal = mobileProviderModal;
  report.mobile.integrationsInstalled = mobileIntegrationsInstalled;
  report.mobile.integrationsSkills = mobileIntegrationsSkills;
  report.mobile.integrationsHub = mobileIntegrationsHub;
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
    && boardroomStage.roles.every((role) => role.name && role.status && role.accent)
    && new Set(boardroomStage.roles.map((role) => role.accent)).size === 5
    && boardroomStage.starters.length === 4
    && boardroomStage.hasReset === true
    && boardroomStage.hasModeBadge === true
    && boardroomStage.hasControls === true
    && boardroomStage.hasInterrupt === true
    && boardroomStage.liveChip === "Live"
    && boardroomStage.footers === 0
    && boardroomStage.overflowX <= 0;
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
    && providersBase.kpis.length === 4
    && providersBase.kpis.every((kpi) => Boolean(kpi.value))
    && providersBase.cards >= 1
    && providersBase.nativeSelects === 0
    && providersBase.rotationSelects >= 1
    && providersBase.routerSelect === true
    && providersBase.scrollbarWidth === "thin"
    && providersBase.overflowX <= 0
    && poolInfo.mask === "qa-s...1234"
    && poolInfo.rawSecretInDom === false
    && poolInfo.rawSecretInApi === false
    && rotationMenu.portalToBody === true
    && rotationMenu.options.length === 3
    && rotationMenu.inViewport === true
    && Boolean(rotationRoundRobin?.includes("Round robin"))
    && Boolean(rotationRestored?.includes("Priority"))
    && providerModalInfo.title === "Add Provider"
    && providerModalInfo.presets === 9
    && providerModalInfo.nativeSelects === 0
    && providerModalInfo.glassSelects >= 2
    && providerModalInfo.inViewport === true
    && providerModalInfo.portalToBody === true
    && providerCreated === true
    && qaProvCountBeforeDelete === 1;
  const integrationsOk = integrationsInstalled.railActive === true
    && integrationsInstalled.tabs.length === 3
    && integrationsInstalled.tabs[0]?.key === "installed"
    && integrationsInstalled.tabs[0]?.active === true
    && integrationsInstalled.filters === 4
    && integrationsInstalled.installedCards >= 1
    && integrationsInstalled.installedKinds.mcp >= 1
    && integrationsInstalled.summaryChips >= 4
    && integrationsInstalled.nativeSelects === 0
    && integrationsInstalled.overflowX <= 0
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
    && hubBase.catalogCards >= 11
    && hubBase.githubCatalog === true
    && hubBase.toolSearchCard === true
    && hubBase.overflowX <= 0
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
  const mobileViewsOk = mobileProviders.kpis === 4
    && mobileProviders.nativeSelects === 0
    && mobileProviders.clipped === 0
    && mobileProviders.overflowX <= 0
    && mobileProviderModal.open === true
    && mobileProviderModal.inViewport === true
    && mobileProviderModal.nativeSelects === 0
    && mobileProviderModal.overflowX <= 0
    && mobileIntegrationsInstalled.tabs === 3
    && mobileIntegrationsInstalled.activeTab === "installed"
    && mobileIntegrationsInstalled.clipped === 0
    && mobileIntegrationsInstalled.overflowX <= 0
    && mobileIntegrationsSkills.dropzone === true
    && mobileIntegrationsSkills.rows >= 1
    && mobileIntegrationsSkills.clipped === 0
    && mobileIntegrationsSkills.overflowX <= 0
    && mobileIntegrationsHub.catalogCards >= 11
    && mobileIntegrationsHub.toolSearch === true
    && mobileIntegrationsHub.clipped === 0
    && mobileIntegrationsHub.overflowX <= 0;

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
