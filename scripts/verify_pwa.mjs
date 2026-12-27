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
    && glassSelectInfo.afterKeyboard?.includes("Boardroom Meet")
    && glassSelectInfo.closedOnEscape === true
    && glassSelectInfo.restored?.includes("Direct Chat");
  const scenesOk = sceneInfo.buttons === 6 && sceneInfo.storedOrbital === "orbital";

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
    && mobileOk
    && report.screenshots.every((file) => fs.existsSync(file));
  if (!report.ok) {
    report.checks = { desktopHomeOk, desktopSceneOk, tooltipOk, scenesOk, glassSelectOk, desktopBoardroomOk, mobileOk };
  }
} catch (error) {
  report.ok = false;
  report.failure = String(error && error.stack ? error.stack : error);
} finally {
  await browser.close();
}

console.log(JSON.stringify(report, null, 2));
process.exit(report.ok ? 0 : 1);
