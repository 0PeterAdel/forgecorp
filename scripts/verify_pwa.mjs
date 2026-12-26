// Real-browser verification for the ForgeCorp mobile PWA.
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

const report = {
  ok: true,
  url: baseUrl,
  viewport: { width: 390, height: 844 },
  consoleErrors: [],
  pageErrors: [],
  failedRequests: [],
  httpErrors: [],
  websockets: [],
  views: {},
  overflowX: null,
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
const context = await browser.newContext({
  viewport: { width: 390, height: 844 },
  deviceScaleFactor: 2,
  isMobile: true,
  hasTouch: true,
  locale: "en-US",
});
const page = await context.newPage();
page.on("console", (msg) => {
  if (msg.type() === "error") report.consoleErrors.push(msg.text());
});
page.on("pageerror", (error) => report.pageErrors.push(String(error)));
page.on("requestfailed", (request) => {
  report.failedRequests.push({ url: request.url(), error: request.failure()?.errorText });
});
page.on("response", (response) => {
  if (response.status() >= 400) report.httpErrors.push({ url: response.url(), status: response.status() });
});
page.on("websocket", (ws) => {
  report.websockets.push(ws.url());
  ws.on("socketerror", (err) => report.pageErrors.push(`ws error ${ws.url()}: ${err}`));
});

try {
  await page.goto(baseUrl, { waitUntil: "networkidle", timeout: 20000 });
  await page.waitForSelector("#view-board.active", { timeout: 8000 });
  await page.waitForFunction(() => document.querySelector("#live-dot")?.classList.contains("live"), null, { timeout: 8000 });
  report.views.board = {
    title: await page.locator("#view-board h1").innerText(),
    liveDot: await page.locator("#live-dot").evaluate((el) => el.classList.contains("live")),
    summary: await page.locator("#board-summary").innerText(),
    kanbanColumns: await page.locator("#kanban .kcol").count(),
    approvalsRendered: await page.locator("#approval-list .card").count(),
    eventFeed: (await page.locator("#event-feed").innerText()).slice(0, 200),
  };
  report.overflowX = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  report.screenshots.push("/tmp/forgecorp-pwa-board-390x844.png");
  await page.screenshot({ path: "/tmp/forgecorp-pwa-board-390x844.png", fullPage: true });

  // Boardroom view + real /ws/boardroom connection + text turn.
  await page.locator('.bottom-nav .nav-btn[data-view="boardroom"]').click();
  await page.waitForSelector("#view-boardroom.active", { timeout: 5000 });
  await page.waitForFunction(() => document.querySelectorAll("#persona-floor .persona").length >= 4, null, { timeout: 8000 });
  await page.waitForTimeout(500);
  await page.fill("#text-input", "CTO plan the launch sprint");
  await page.locator("#text-form button[type=submit]").click();
  await page.waitForFunction(() => document.querySelectorAll("#transcript-feed .bubble").length >= 2, null, { timeout: 8000 });
  report.views.boardroom = {
    title: await page.locator("#view-boardroom h1").innerText(),
    personas: await page.locator("#persona-floor .persona").count(),
    voiceMode: await page.locator("#voice-mode").innerText(),
    transcriptBubbles: await page.locator("#transcript-feed .bubble").count(),
    transcript: (await page.locator("#transcript-feed").innerText()).slice(0, 300),
  };
  report.screenshots.push("/tmp/forgecorp-pwa-boardroom-390x844.png");
  await page.screenshot({ path: "/tmp/forgecorp-pwa-boardroom-390x844.png", fullPage: true });

  // Fleet & Memory view.
  await page.locator('.bottom-nav .nav-btn[data-view="fleet"]').click();
  await page.waitForSelector("#view-fleet.active", { timeout: 5000 });
  await page.waitForFunction(() => document.querySelectorAll("#fleet-health .health").length >= 2, null, { timeout: 15000 });
  report.views.fleet = {
    title: await page.locator("#view-fleet h1").innerText(),
    healthCards: await page.locator("#fleet-health .health").count(),
    cooldowns: await page.locator("#cooldown-list .card").count(),
    worktrees: await page.locator("#worktree-list .card").count(),
    playbooks: await page.locator("#playbook-list article").count(),
  };
  report.screenshots.push("/tmp/forgecorp-pwa-fleet-390x844.png");
  await page.screenshot({ path: "/tmp/forgecorp-pwa-fleet-390x844.png", fullPage: true });

  // Desktop sidebar check.
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.waitForTimeout(250);
  report.desktopSidebarVisible = await page.locator(".sidebar").isVisible();
  report.bottomNavHiddenDesktop = !(await page.locator(".bottom-nav").isVisible());

  report.ok = report.consoleErrors.length === 0
    && report.pageErrors.length === 0
    && report.httpErrors.length === 0
    && report.failedRequests.length === 0
    && report.overflowX <= 0
    && report.websockets.some((url) => url.endsWith("/ws/events"))
    && report.websockets.some((url) => url.endsWith("/ws/boardroom"))
    && report.views.boardroom.transcriptBubbles >= 2
    && report.desktopSidebarVisible === true
    && report.bottomNavHiddenDesktop === true;
} catch (error) {
  report.ok = false;
  report.failure = String(error && error.stack ? error.stack : error);
} finally {
  await browser.close();
}

console.log(JSON.stringify(report, null, 2));
process.exit(report.ok ? 0 : 1);
