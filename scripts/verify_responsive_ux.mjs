// 7-breakpoint responsive proportions, zero-CLS stability, overlap & RTL UX audit for ORX.
// Usage: node scripts/verify_responsive_ux.mjs http://127.0.0.1:8080
import { createRequire } from "node:module";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const baseUrl = (process.argv[2] || "http://127.0.0.1:8080").replace(/\/$/, "");
const playwrightPath = process.env.FORGECORP_PLAYWRIGHT_PATH
  || path.join(os.homedir(), ".local/share/mise/installs/playwright/1.66.1/node_modules/playwright");
const require = createRequire(import.meta.url);
let chromium;
try { ({ chromium } = require("playwright")); }
catch { ({ chromium } = require(playwrightPath)); }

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

const VIEWPORTS = [
  { key: "fhd1920", width: 1920, height: 1080, isMobile: false },
  { key: "desktop1440", width: 1440, height: 900, isMobile: false },
  { key: "laptop1280", width: 1280, height: 720, isMobile: false },
  { key: "split1024", width: 1024, height: 768, isMobile: false },
  { key: "tablet768", width: 768, height: 1024, isMobile: false },
  { key: "mobile390", width: 390, height: 844, isMobile: true },
  { key: "mobile360", width: 360, height: 780, isMobile: true },
];

const report = {
  ok: true,
  url: baseUrl,
  consoleErrors: [],
  pageErrors: [],
  failedRequests: [],
  httpErrors: [],
  viewports: {},
  cls: {},
  jitter: {},
  rtl: {},
  screenshots: [],
};

function track(page, label) {
  page.on("console", (msg) => {
    if (msg.type() === "error") report.consoleErrors.push(`[${label}] ${msg.text()}`);
  });
  page.on("pageerror", (err) => report.pageErrors.push(`[${label}] ${String(err)}`));
  page.on("requestfailed", (req) => {
    const errText = req.failure()?.errorText || "";
    if (!/ERR_ABORTED/i.test(errText)) report.failedRequests.push({ page: label, url: req.url(), error: errText });
  });
  page.on("response", (res) => {
    if (res.status() >= 400) report.httpErrors.push({ page: label, url: res.url(), status: res.status() });
  });
}

async function shot(page, file) {
  await page.screenshot({ path: file, fullPage: false });
  report.screenshots.push(file);
}

async function navigateTo(page, viewKey, isMobileViewport) {
  if (viewKey === "home") {
    await page.locator('.topbar [aria-label="New thread"]').click();
    await page.waitForSelector(".home .hero-logo", { timeout: 8000 });
    return;
  }
  if (viewKey === "boardroom") {
    if (isMobileViewport) await page.locator(".mobile-bottom-nav .bottom-btn", { hasText: "Meet" }).click();
    else await page.locator('.desktop-rail .rail-btn[aria-label="Boardroom"]').click();
    await page.waitForSelector(".floor .meet-tile", { timeout: 8000 });

    return;
  }
  if (viewKey === "board") {
    if (isMobileViewport) await page.locator(".mobile-bottom-nav .bottom-btn", { hasText: /^Board$/ }).click();
    else await page.locator('.desktop-rail .rail-btn[aria-label="Sprint board"]').click();
    await page.waitForSelector(".kanban", { timeout: 8000 });
    return;
  }
  const ariaLabelMap = {
    worktrees: "Worktrees & diffs",
    providers: "Providers",
    agents: "Providers",
    integrations: "Integrations",
    hub: "Integrations",
    skills: "Integrations",
  };
  const label = ariaLabelMap[viewKey];
  if (isMobileViewport) {
    await page.locator('.mobile-only[aria-label="Open navigation"]').click();
    await page.waitForSelector(".mobile-nav-sheet", { timeout: 5000 });
    await page.locator(`.mobile-nav-sheet .rail-btn[aria-label="${label}"]`).click();
    await page.waitForFunction(() => !document.querySelector(".mobile-nav-sheet"), null, { timeout: 5000 });
  } else {
    await page.locator(`.desktop-rail .rail-btn[aria-label="${label}"]`).click();
  }
  if (viewKey === "worktrees") await page.waitForSelector(".worktree-grid, .empty-card", { timeout: 8000 });
  if (viewKey === "providers") {
    await page.waitForSelector(".prov-card", { timeout: 8000 });
    await page.locator('.prov-tab[data-tab="providers"]').click();
    await page.waitForTimeout(150);
  }
  if (viewKey === "agents") {
    await page.waitForSelector(".prov-tab", { timeout: 8000 });
    await page.locator('.prov-tab[data-tab="agents"]').click();
    await page.waitForSelector(".agent-card", { timeout: 8000 });
  }
  if (viewKey === "integrations") {
    await page.waitForSelector(".int-tab", { timeout: 8000 });
    await page.locator('.int-tab[data-tab="installed"]').click();
    await page.waitForTimeout(150);
  }
  if (viewKey === "hub") {
    await page.waitForSelector(".int-tab", { timeout: 8000 });
    await page.locator('.int-tab[data-tab="hub"]').click();
    await page.waitForSelector(".catalog-card", { timeout: 8000 });
  }
  if (viewKey === "skills") {
    await page.waitForSelector(".int-tab", { timeout: 8000 });
    await page.locator('.int-tab[data-tab="skills"]').click();
    await page.waitForSelector(".skill-row", { timeout: 8000 });
  }
}


function geometry() {
  const all = selector => Array.from(document.querySelectorAll(selector)).filter(el => el.getBoundingClientRect().width);
  const box = el => el.getBoundingClientRect();
  const issues = new Set();
  const rect = sel => all(sel).map(box);
  const gap = (a,b) => Math.min(a.right-b.left,b.right-a.left,a.bottom-b.top,b.bottom-a.top);
  const pairs = (a,b) => {
    for (const r of rect(a)) for (const s of rect(b)) if (gap(r,s) > .5) issues.add(a+" vs "+b);
  };
  const canvas = box(document.querySelector(".canvas-body"));
  const dock = rect(".meet-dock")[0];
  const tiles = rect(".meet-tile");
  const gallery = rect(".meet-gallery")[0];
  pairs(".tab-scroll",".workspace-badge,.drawer-toggle");
  pairs(".workspace-badge",".drawer-toggle");
  pairs(".meet-tile",".meet-captions,.meet-dock");
  pairs(".meet-captions",".meet-dock");
  pairs(".mobile-bottom-nav",".composer-dock,.toast,.int-notice");
  pairs(".page-head h2",".page-head button");
  pairs(".glass-select-menu",".glass-modal-head,.glass-modal-foot");
  for (const r of rect(".glass-modal,.glass-select-menu,.profile-pop,.int-tools-drawer"))
    if (r.left<-.5 || r.top<-.5 || r.right>innerWidth+.5 || r.bottom>innerHeight+.5) issues.add("overlay bounds");
  const overflow = document.documentElement.scrollWidth-innerWidth;
  const brokenImages = [...document.images].filter(i=>!i.naturalWidth).length;
  const nativeSelects = document.querySelectorAll("select").length;
  const header = rect(".topbar")[0];
  if(!header || header.left<0 || header.right>innerWidth) issues.add("header bounds");
  const stage = rect(".meet-stage,.page,.home-composer")[0];
  if(stage && (stage.width>1220 || Math.abs(stage.left+stage.right-canvas.left-canvas.right)>3)) issues.add("stage balance");
  const menu = all(".glass-select-menu")[0];
  if(menu){
    const r=box(menu);
    if(r.height<30 || !menu.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))) issues.add("covered select");
  }
  if(dock && (innerWidth<=768 || innerWidth>=1280)) {
    for(const r of rect(".meet-dock button")) if(r.left<dock.left-.5 || r.right>dock.right+.5) issues.add("dock control outside toolbar");
  }
  const rows = new Map();
  let maxRowDiff = 0, minCardWidth = null;
  for (const el of all(".prov-card,.agent-card,.installed-card,.catalog-card,.ext-card,.meet-gallery .meet-tile,.connect-agent-card")) {
    const r = box(el);
    if(!el.matches(".meet-tile")) minCardWidth = Math.min(minCardWidth ?? Infinity,r.width);
    const siblings = rows.get(el.parentElement) || [];
    for(const prev of siblings) {
      if(Math.abs(prev.top-r.top)<1) maxRowDiff=Math.max(maxRowDiff,Math.abs(prev.height-r.height));
      if(gap(prev,r)>.5) issues.add("card overlap");
    }
    siblings.push(r);
    rows.set(el.parentElement,siblings);
  }
  const fold = dock && gallery ? [gallery.top-canvas.top,dock.bottom-canvas.bottom] : null;
  const targets = all(".bottom-btn,.meet-dock button,.topbar .icon-btn,.prov-tab,.int-tab,.btn.primary,.drawer-tab,.glass-modal-head button,.send-btn");
  const small = innerWidth<=390 ? [...new Set(targets.filter(e=>Math.min(box(e).width,box(e).height)<36).map(e=>e.className))] : [];
  const clipped = [...new Set(all("button,h1,h2,h3,.meta-chip,.badge,.pill,.glass-modal-head,.page-head,.dock-group,.skill-row,.catalog-card,.agent-card,.prov-card").filter(e=>e.textContent.trim() && !e.matches("[data-tip],.hero-logo-wrap") && (e.scrollWidth>e.clientWidth+1 || e.scrollHeight>e.clientHeight+1)).map(e=>e.className||e.tagName))];
  return {overflow,brokenImages,nativeSelects,maxRowDiff,minCardWidth,fold,tiles:tiles.length,small,clipped,issues:[...issues]};
}
// Measure composited backdrop pixels with the glyphs hidden but layout unchanged.
async function themes(page) {
  const samples = [];
  await page.locator(".drawer-tab",{hasText:"Customize"}).click();
  for(const scene of ["clouds","aurora","minimal","orbital"]){
    await page.locator(".scene-option",{hasText:new RegExp(scene,"i")}).first().click();
    for(const accent of ["ice","ocean","emerald","obsidian"]){
      await page.locator(".swatch",{hasText:new RegExp(accent,"i")}).first().click();
      await page.waitForFunction(([s,a])=>document.documentElement.dataset.scene===s && document.documentElement.dataset.accent===a,[scene,accent]);
      await page.waitForTimeout(450);
      const selector=".workspace-badge .workspace-label,.meet-captions .cc-text,.drawer-tab,.dock-label,.stage-status .meta-chip,.composer textarea,.tab-title";
      const data=await page.evaluate(sel=>[...document.querySelectorAll(sel)].flatMap(el=>{
        const r=el.getBoundingClientRect(),x=Math.floor(r.x+r.width/2),y=Math.floor(r.y+r.height/2);
        if(!r.width || !el.contains(document.elementFromPoint(x,y))) return [];
        const color=getComputedStyle(el,el.matches("textarea")?"::placeholder":null).color;
        return [{x,y,cls:el.className,fg:color.match(/[\d.]+/g).map(Number)}];
      }),selector);
      const png=await page.screenshot({style:selector+" { -webkit-text-fill-color: transparent !important; text-shadow:none !important }",type:"png"});
      const ratios=await page.evaluate(async({data,url})=>{
        const img=new Image();img.src=url;await img.decode();
        const canvas=document.createElement("canvas");canvas.width=img.width;canvas.height=img.height;
        const ctx=canvas.getContext("2d",{willReadFrequently:true});ctx.drawImage(img,0,0);
        const lum=c=>c.slice(0,3).reduce((s,v,i)=>s+[.2126,.7152,.0722][i]*(v<=10?v/3294.6:((v/255+.055)/1.055)**2.4),0);
        return data.map(({x,y,cls,fg})=>{
          const bg=Array.from(ctx.getImageData(x,y,1,1).data), alpha=fg[3]??1;
          const a=lum(fg.map((v,i)=>v*alpha+bg[i]*(1-alpha))), b=lum(bg);
          return [cls,(Math.max(a,b)+.05)/(Math.min(a,b)+.05)];
        });
      },{data,url:"data:image/png;base64,"+png.toString("base64")});
      samples.push({scene,accent,ratios});
    }
  }
  return samples;
}
async function sample(page) {
  return page.evaluate(async () => {
    const selector = ".meet-tile,.meet-dock,.composer-dock,.prov-card,.agent-card,.catalog-card,.installed-card,.skill-row,.worktree-card,.kcol,.home,.drawer.open,.topbar";
    const read = () => [...document.querySelectorAll(selector)].flatMap(el => {
      const r = el.getBoundingClientRect();
      return [r.left,r.top,r.width,r.height];
    });
    const start=read();
    let maxDelta=0, changed=false;
    for(let n=1;n<=32;n++) {
      await new Promise(resolve=>setTimeout(resolve,250));
      const next=read();
      if(next.length!==start.length) changed=true;
      else next.forEach((x,i)=>{maxDelta=Math.max(maxDelta,Math.abs(start[i]-x))});
    }
    return {frames:33,elements:start.length/4,maxDelta,changed};
  });
}
async function exercise(page,view,result) {
  const find = (sel,hasText) => page.locator(sel,{hasText}).first();
  const click = async (sel,text) => find(sel,text).click();
  const settle = () => page.waitForTimeout(385);
  const record = async name => {
    await page.evaluate(n=>{window.mode=n},name);
    await settle();
    // Wait through entrance springs. Keep PerformanceObserver running while they settle.
    await page.waitForFunction(()=>[...document.querySelectorAll(".glass-modal,.int-tools-drawer,.glass-select-menu")].every(el=>{
      const transform=getComputedStyle(el).transform;
      if(transform==="none") return true;
      const m = new DOMMatrix(transform);
      return m.isIdentity || (Math.abs(m.m41)<.1 && Math.abs(m.m42)<.1 && Math.abs(m.a-1)<.0001);
    }),null,{timeout:3000});
    result[name]=await page.evaluate(geometry);
  };
  const close = async () => {
    await page.keyboard.press("Escape");
    await page.locator(".glass-modal").waitFor({state:"hidden"});
  };
  if(view==="boardroom"){
    await click('[data-testid="layout-toggle"]');
    await page.waitForSelector(".meet-spotlight-main");
    await record("spotlight");
    await click('[data-testid="layout-toggle"]');
    await page.waitForSelector(".meet-gallery");
    for(const id of ["cc","decisions"]) {
      await click('[data-testid="'+id+'-toggle"]');
      await record(id+"-toggle");
      await click('[data-testid="'+id+'-toggle"]');
      await settle();
    }
    await click('[data-testid="bridge-toggle"]');
    await page.waitForSelector(".bridge-modal");
    await record("bridge");
    await close();
  }
  if(view==="providers"){
    await click(".prov-pool-toggle");
    await page.waitForSelector(".prov-pool");
    await record("pool");
    await click(".prov-pool-toggle");
    await settle();
  }
  if(view==="integrations"){
    await click(".mcp-gate-bar button","Connect Agents");
    await page.waitForSelector(".connect-agents-modal");
    await record("connectAgents");
    await close();
    await click(".mcp-gate-bar button","Custom MCP");
    await settle();
    await click(".glass-modal .glass-select-trigger");
    await page.waitForSelector(".glass-select-menu");
    await record("select");
    await page.keyboard.press("Escape");
    await settle();
    if(await find(".glass-modal").isVisible()) await close();
    await click('[data-install-name="orx-preview"] .btn',"Try Tool");
    await page.waitForSelector(".try-tool-panel");
    await record("tools");
    await click('.int-tools-head [aria-label="Close tools drawer"]');
  }
  if(view==="hub"){
    await click('[data-kind-filter="mcp"]');
    await record("filter");
    await click('[data-kind-filter="all"]');
    const search=find(".catalog-search input");
    await search.pressSequentially("GitHub",{delay:35});
    await page.waitForFunction(()=>document.querySelector(".catalog-card[data-connector=github]") &&
      !document.querySelector(".catalog-result-count")?.textContent.includes("Searching") &&
      document.querySelectorAll(".catalog-card").length<24);
    await record("search");
    await click('[data-connector="github"] .catalog-connect-btn');
    await page.waitForSelector(".glass-modal");
    await record("connect");
    await close();
    await click(".catalog-clear-btn");
    await page.waitForFunction(()=>document.querySelectorAll(".catalog-card").length>=24);
  }
}
const out = process.env.ORX_SHOTS || fs.mkdtempSync(path.join(os.tmpdir(),"orx-responsive-"));
fs.mkdirSync(out,{recursive:true});
const browser = await chromium.launch({executablePath:process.env.FORGECORP_CHROMIUM_EXEC || findCachedChromium()});
const views = ["home","boardroom","board","worktrees","providers","agents","integrations","hub","skills","settings"];
async function run({width,height},dir,closed) {
  const key = width+"-"+dir+(closed?"-closed":"");
  const page = await browser.newPage({viewport:{width,height},locale:dir==="rtl"?"ar-EG":"en-US",serviceWorkers:"block"});
  page.setDefaultTimeout(4500);
  track(page,key);
  await page.addInitScript(dir=>{
    localStorage.setItem("forgecorp.ui.v1", JSON.stringify({dir}));
    window.shifts = [];
    new PerformanceObserver(l=>{for(const s of l.getEntries()) if(!s.hadRecentInput) window.shifts.push([s.value,window.mode,s.startTime,s.sources.map(x=>[x.node?.className?.toString().slice(0,40),x.previousRect.y,x.currentRect.y])])}).observe({type:"layout-shift",buffered:true});
  },dir);
  // Keep synthetic long thread names in this isolated browser context only.
  await page.route("**/api/threads",route=>route.request().method()==="POST"?
    route.fulfill({json:{...route.request().postDataJSON(),id:"orx-preview",title:dir==="rtl"?"مراجعة خطة الإطلاق وحالة التكاملات":"Release readiness and integration review",messages:[],created_at:new Date().toISOString()}}):route.fulfill({json:{threads:[meeting]}}));
  // Avoid races with thread rotation during the matrix. All other reads remain live.
  const meeting = {id:"orx-meeting",title:"Design review",kind:"boardroom",mode:"boardroom",messages:[],created_at:new Date().toISOString()};
  await page.route("**/api/threads/orx-meeting",r=>r.fulfill({json:meeting}));
  // Render Try Tool even on a clean install without connecting or invoking a real tool.
  await page.route("**/api/integrations/summary",async route=>{
    const response=await route.fetch();
    const json=await response.json();
    json.connections=[{slug:"orx-preview",name:"Release notes",kind:"rest_spec",category:"Development",enabled:true,status:"connected",tool_count:1,tools:[{name:"list_notes",description:"List release notes",inputSchema:{type:"object",properties:{}}}]},...(json.connections||[])];
    await route.fulfill({response,json});
  });
  const result = report.viewports[key] = {};
  let view;
  try {
    await page.goto(baseUrl,{waitUntil:"networkidle"});
    await page.waitForSelector(".floor .meet-tile");
    await page.evaluate(()=>document.fonts.ready);
    await page.waitForTimeout(650);
    (report.startupShifts ??= {})[key]=await page.evaluate(()=>window.shifts.splice(0));
    if(width>768){
      const avatar = page.locator(".desktop-rail .rail-avatar");
      await avatar.hover();
      await page.waitForTimeout(295);
      await avatar.click();
      await page.waitForSelector(".profile-pop");
      const menu=await page.locator(".profile-pop").evaluate(el=>{
        const r=el.getBoundingClientRect();
        return r.left>=0 && r.right<=innerWidth && r.top>=0 && r.bottom<=innerHeight &&
          el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
      });
      if(!menu) throw Error("Profile menu clipped or covered");
      await avatar.click();
    }
    if(width>=1180){
      await page.locator(".drawer-toggle").click();
      await page.waitForTimeout(350);
      if(!closed) await page.locator(".drawer-toggle").click();
    } else {
      await page.locator(".drawer-toggle").click();
      await page.locator(".drawer-head .icon-btn").click();
    }
    await page.waitForTimeout(400);
    for(view of views) {
      await page.evaluate(v=>{window.mode=v},view);
      if(view==="settings"){
        if(!await page.locator(".drawer.open").count()) await page.locator(".drawer-toggle").click();
        await page.locator(".drawer-tab",{hasText:"Customize"}).click();
      } else await navigateTo(page,view,width<=768);
      await page.mouse.move(1,1);
      await page.waitForTimeout(450);
      await page.evaluate(()=>Promise.all([...document.images].filter(i=>i.loading!=="lazy").map(i=>i.decode().catch(()=>{}))));
      result[view]=await page.evaluate(geometry);
      if(["home","boardroom","providers","hub","settings"].includes(view)){
        const name=path.join(out,key+"-"+view);
        await shot(page,name+".png");
        if(view==="boardroom" || view==="hub") await page.screenshot({path:name+"-full.png",fullPage:true});
      }
      await exercise(page,view,result);
      if(width===1440 && !closed && dir==="ltr") {
        await page.mouse.move(1,1);
        await page.waitForTimeout(650);
        report.jitter[view]=await sample(page);
      }
      if(width===1440 && !closed && dir==="ltr" && view==="settings"){ await navigateTo(page,"boardroom",false); report.colors=await themes(page); }
    }
  } catch(err) {
    result.failure = view+" "+String(err).slice(0,370);
    await shot(page,path.join(out,key+"-error.png"));
  } finally {
    report.cls[key]=await page.evaluate(()=>window.shifts);
    fs.writeFileSync(path.join(out,key+".json"),JSON.stringify(result));
    console.error(key,result.failure||"done",JSON.stringify(report.cls[key]),JSON.stringify(Object.entries(result).filter(([,m])=>m.issues?.length||m.small?.length||m.clipped?.length)));
    await page.close();
  }
}
try {
  const queue=[...VIEWPORTS].sort((a,b)=>Number(b.width===1440)-Number(a.width===1440)).flatMap(v=>["ltr","rtl"].flatMap(d=>(v.width===1440?[false,true]:[false]).map(c=>[v,d,c])));
  await Promise.all(Array.from({length:3},async()=>{while(queue.length) await run(...queue.shift())}));
} finally { await browser.close(); }
const entries=Object.entries(report.viewports);
const metrics=entries.flatMap(([,views])=>Object.values(views).filter(v=>typeof v==="object"));
report.checks={
  matrix: entries.length===16 && entries.every(([,r])=>!r.failure && views.every(view=>r[view])),
  errors:[report.consoleErrors,report.pageErrors,report.failedRequests,report.httpErrors].every(list=>!list.length),
  zeroOverflow:metrics.every(m=>m.overflow===0),
  media:metrics.every(m=>!m.brokenImages && !m.nativeSelects),
  geometry:metrics.every(m=>!m.issues.length && m.maxRowDiff<=1 && (m.minCardWidth===null || m.minCardWidth>=260)),
  touch:metrics.every(m=>!m.small.length),
  clipping:metrics.every(m=>!m.clipped.length),
  fold:entries.filter(([k])=>parseInt(k)>=1280).every(([,r])=>r.boardroom?.fold?.[0]>=0 && r.boardroom.fold[1]<=0),
  contrast:report.colors?.length===16 && report.colors.every(c=>c.ratios.length && c.ratios.every(([,v])=>v>=4.5)),
  cls:entries.every(([k])=>report.cls[k]?.length===0),
  jitter:Object.keys(report.jitter).length===views.length && Object.values(report.jitter).every(s=>s.elements>0 && s.frames===33 && !s.changed && s.maxDelta===0)
};
report.ok=Object.values(report.checks).every(Boolean);
console.log(JSON.stringify(report,null,2));
if(!report.ok) process.exitCode=1;
