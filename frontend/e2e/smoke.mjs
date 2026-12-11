// Browser smoke test of the web UI against a FRESH local API (no admin yet):
// first-run setup, enrolment, sign-in, every page, branding, a dialog, theme,
// mobile layout, every page in the pseudo-language and in French, sign-out. Screenshots go to e2e/shots/ (also used for docs).
//
//   MAILSAFEHOUSE_E2E_BASE   API serving the built UI   (default http://localhost:8765)
//   MAILSAFEHOUSE_E2E_CLI    mailsafehouse executable, for setup-token (default ../backend/.venv/bin/mailsafehouse)
//   CHROME_PATH      Chrome/Chromium executable
//
// The mailsafehouse CLI needs the same MAILSAFEHOUSE_* environment as the API. See
// docs/development.md.
import { execFileSync } from "node:child_process";
import { createHmac } from "node:crypto";
import { mkdirSync } from "node:fs";
import puppeteer from "puppeteer-core";

const BASE = process.env.MAILSAFEHOUSE_E2E_BASE ?? "http://localhost:8765";
const CLI = process.env.MAILSAFEHOUSE_E2E_CLI ?? new URL("../../backend/.venv/bin/mailsafehouse", import.meta.url).pathname;
const CHROME =
  process.env.CHROME_PATH ??
  (process.platform === "darwin"
    ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    : "/usr/bin/chromium");
const OUT = new URL("./shots/", import.meta.url).pathname;
mkdirSync(OUT, { recursive: true });

function totp(secret, offset = 0) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of secret.replace(/=+$/, "")) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + offset));
  const h = createHmac("sha1", key).update(counter).digest();
  const o = h[19] & 15;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1e6).padStart(6, "0");
}

const errors = [];
const browser = await puppeteer.launch({
  executablePath: CHROME,
  headless: true,
});
const page = await browser.newPage();
await page.setViewport({ width: 1280, height: 860 });
page.on("console", (m) => m.type() === "error" && errors.push(`console: ${m.text()}`));
page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
const shot = (name) => page.screenshot({ path: `${OUT}${name}.png`, fullPage: true });
const scheme = (s) => page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: s }]);
const type = async (label, text) => {
  const id = await page.$$eval("label", (ls, l) => ls.find((x) => x.textContent.trim().replace(/\s*\*$/, "") === l)?.htmlFor, label);
  if (!id) throw new Error(`no field ${label}`);
  await page.$eval(`[id="${id}"]`, (el) => {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, "");
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await page.type(`[id="${id}"]`, text);
};
const clickText = async (sel, text) => {
  const els = await page.$$(sel);
  for (const el of els) if ((await el.evaluate((e) => e.textContent.trim())) === text) return el.click();
  throw new Error(`no ${sel} "${text}"`);
};
const waitText = async (text) => {
  try {
    await page.waitForFunction((t) => document.body.innerText.includes(t), { timeout: 8000 }, text);
  } catch (e) {
    await shot("FAIL");
    console.log("FAILED waiting for", text, "\n---\n", await page.evaluate(() => document.body.innerText));
    throw e;
  }
};

// 1. First visit goes to setup.
await scheme("light");
await page.goto(BASE + "/", { waitUntil: "networkidle0" });
await waitText("Setup token");
console.log("redirected to", new URL(page.url()).pathname);
await shot("01-setup-light");

// Wrong token shows an error.
await type("Setup token", "wrong");
await type("Password", "correct horse battery staple");
await type("Confirm password", "correct horse battery staple");
await clickText("button", "Continue");
await waitText("setup token");
await shot("02-setup-error");

const token = execFileSync(CLI, ["setup-token"], { encoding: "utf8" }).trim().split(/\s+/).pop();
await type("Setup token", token);
await clickText("button", "Continue");
await waitText("Store the recovery codes");
const secret = (await page.$eval(".mono-block code", (e) => e.textContent)).replace(/\s/g, "");
await shot("03-enrol");
await page.click("#codes-saved");
await type("Code from the authenticator", totp(secret, -1));
await clickText("button", "Activate account");
await waitText("All set");
await shot("04-setup-done");

// 2. Sign in (break-glass form shown directly while Entra is off).
await clickText("a", "Go to sign-in");
await waitText("Microsoft sign-in is not set up yet");
await scheme("dark");
await shot("05-login-dark");
await type("Username", "breakglass");
await type("Password", "correct horse battery staple");
await type("Authenticator code", totp(secret));
await clickText("button", "Sign in");
await waitText("Getting started");
await shot("06-overview-dark");
await scheme("light");
await shot("07-overview-light");

// 3. Pages.
for (const [label, name] of [["Modules", "08-modules"], ["Microsoft 365 tenant", "08b-tenant"], ["Backup storage", "08c-storage"], ["Notifications", "08f-notifications"], ["Alerts", "08g-alerts"], ["Backup jobs", "08d-jobs"], ["Browse backups", "08e-browse"], ["Users", "09-users"], ["Sign-in", "10-signin"], ["Branding", "11-branding"]]) {
  await clickText(".sidebar a", label);
  await page.waitForNetworkIdle();
  await shot(name);
}

// 4. Branding: change colour + name, save, toast, header shows name.
await type("Product name", "Contoso Backup");
await page.$eval('input[type="color"]', (el) => {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  set.call(el, "#b91c1c");
  el.dispatchEvent(new Event("input", { bubbles: true }));
});
await clickText("button", "Save branding");
await waitText("Branding saved.");
await shot("12-branding-saved");
const t0 = Date.now();
await page.waitForFunction(() => !document.querySelector(".toast"), { timeout: 10000 });
console.log(`toast auto-dismissed after ${((Date.now() - t0) / 1000).toFixed(1)}s`);
console.log("title:", await page.title(), "| brand var:", await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--brand")));

// 4b. Backup storage: create a repository with a generated passphrase, save the kit.
await clickText(".sidebar a", "Backup storage");
await page.waitForNetworkIdle();
await clickText("button", "Generate a strong passphrase");
await clickText("button", "Create repository");
await page.waitForSelector("dialog[open]");
await shot("12b-recovery-kit");
await clickText("button", "Download recovery kit");
await page.click("#kit-stored");
await clickText("button", "Done");
await page.waitForFunction(() => !document.querySelector("dialog[open]"));
await waitText("Recovery kit");
await shot("12c-storage-done");

// 4c. Enable Entra ID, create a backup job and queue it.
await clickText(".sidebar a", "Modules");
await page.waitForNetworkIdle();
await page.click(".module input[type=checkbox]");
await waitText("Entra ID enabled.");
await clickText(".sidebar a", "Backup jobs");
await page.waitForNetworkIdle();
await clickText("button", "New job");
await page.waitForSelector("dialog[open]");
await shot("12d-new-job");
await clickText("dialog button", "Create job");
await page.waitForFunction(() => !document.querySelector("dialog[open]"));
await waitText("Daily at ");
await clickText("button", "Run now");
await waitText("Nightly backup queued.");
await shot("12e-jobs");

// Open a backed-up area by searching for it, in the sidebar picker or, when
// Browse is narrow, in the picker dialog. Returns whether it was narrow.
const pickArea = async (search, name, shotName) => {
  const narrow = await page.$eval(".browse-area-select", (el) => el.checkVisibility());
  const scope = narrow ? "dialog[open] .area-picker" : ".browse-areas";
  if (narrow) await page.click(".browse-area-select");
  await page.waitForSelector(`${scope} input[type=search]`, { visible: true });
  await page.$eval(`${scope} input[type=search]`, (el) => { el.value = ""; });
  await page.type(`${scope} input[type=search]`, search);
  try {
    await page.waitForFunction(
      (sc, n) => {
        const names = [...document.querySelectorAll(`${sc} .area-name > span:first-child`)].map((e) => e.textContent);
        return names.length === 1 && names[0] === n;
      },
      { timeout: 8000 },
      scope,
      name,
    );
  } catch (e) {
    const names = await page.$$eval(`${scope} .area-name > span:first-child`, (els) => els.map((x) => x.textContent));
    throw new Error(`area picker (${scope}) searching "${search}" shows ${JSON.stringify(names)}, not only "${name}"`);
  }
  if (narrow) await page.screenshot({ path: `${OUT}${shotName ?? "area-picker"}.png` });
  await page.click(`${scope} a`);
  return narrow;
};

// 4d. Browse: seed two Entra runs (fake tenant), then browse, compare and diff.
const PY = new URL("../../backend/.venv/bin/python", import.meta.url).pathname;
execFileSync(PY, [new URL("./seed_browse.py", import.meta.url).pathname], {
  cwd: new URL("../../backend/", import.meta.url).pathname,
  env: { ...process.env, PYTHONPATH: new URL("../../backend/", import.meta.url).pathname },
  encoding: "utf8",
});
await clickText(".sidebar a", "Browse backups");
await page.waitForSelector("#area-heading");
await pickArea("users", "Users");
await waitText("Ada");
await shot("13a-browse-users");
// Wide screens use the full width; wrapped names start at the start edge.
await page.setViewport({ width: 1920, height: 1000 });
const align = await page.$eval("table .link-button", (b) => getComputedStyle(b).textAlign);
if (align !== "start") throw new Error(`name buttons are aligned ${align}`);
const wide = await page.$eval(".content", (c) => c.getBoundingClientRect().width);
if (wide < 1500) throw new Error(`content only ${wide}px wide at 1920px`);
await shot("13a2-browse-wide");
// Wide, the picker is in the sidebar.
if (await pickArea("users", "Users")) throw new Error("the area picker is not in the sidebar at 1920px");
await page.setViewport({ width: 1280, height: 860 });
await clickText(".segmented button", "Changes");
await waitText("Changed");
await shot("13b-browse-changes");
await clickText("td button, th button", "Bob");
await page.waitForSelector("dialog[open] table.diff");
await shot("13c-browse-diff");
await page.keyboard.press("Escape");
await pickArea("groups", "Groups");
await clickText(".segmented button", "Items");
await page.waitForFunction(() => [...document.querySelectorAll("th button")].some((b) => b.textContent === "Staff"));
await clickText("th button", "Staff");
await page.waitForSelector("dialog[open] pre.json");
await shot("13d-browse-json");
await page.keyboard.press("Escape");
// Find the mailbox by its address, as in a large organisation.
await pickArea("ada@", "Ada Lovelace", "13e0-browse-area-picker");
await clickText(".segmented button", "Items");
await page.waitForFunction(() => [...document.querySelectorAll("th button")].some((b) => b.textContent === "Hello"));
await shot("13e-browse-mailbox");
await clickText("th button", "Hello");
await page.waitForSelector("dialog[open] pre.mail-body");
await waitText("Q4 numbers");
await waitText("q4.csv");
const leaked = await page.evaluate(() => !!document.querySelector("dialog img, dialog script"));
if (leaked) throw new Error("email HTML reached the page");
await shot("13f-browse-email");
await page.keyboard.press("Escape");
await page.waitForFunction(() => !document.querySelector("dialog[open]"));
// Restore: pick two messages, open the dialog, choose a new folder (nothing is started:
// the smoke test has no Restore app).
const boxes = await page.$$("tbody .select-cell input");
if (boxes.length < 2) throw new Error("no selection checkboxes in the mailbox");
await boxes[0].click();
await boxes[1].click();
await waitText("2 selected");
await page.click(".browse-actions .button.primary");
await page.waitForSelector("dialog[open] .restore-form");
await waitText("2 selected items");
await page.waitForFunction(() => /\d+ messages? in \d+ folders?/.test(document.querySelector("dialog[open]").innerText));
await page.click("dialog[open] input[type=radio][id$='-folder']");
await page.waitForSelector("dialog[open] input[type=text], dialog[open] input:not([type])");
await page.click("dialog[open] input[type=radio][id$='-other']");
await page.waitForSelector("dialog[open] .area-picker input[type=search]");
await shot("13g-browse-restore");
await clickText("dialog[open] button", "Cancel");
await page.waitForFunction(() => !document.querySelector("dialog[open]"));

// 4d1. Mailbox at a point in time: folder tree, newest first, sort by header, any date.
await page.waitForSelector(".folder-tree");
const sortedBy = () => page.$eval("th[aria-sort]", (th) => [th.textContent.replace(/[↑↓↕]/g, ""), th.getAttribute("aria-sort")]);
let [col, dir] = await sortedBy();
if (col !== "Received" || dir !== "descending") throw new Error(`mail sorted by ${col} ${dir}`);
await page.evaluate(() => [...document.querySelectorAll(".sort-button")].find((b) => b.textContent.startsWith("Subject")).click());
await page.waitForFunction(() => document.querySelector("th[aria-sort]")?.textContent.startsWith("Subject"));
[col, dir] = await sortedBy();
if (dir !== "ascending") throw new Error(`subject sorted ${dir}`);
const subjects = await page.$$eval("tbody th[scope=row] button", (bs) => bs.map((b) => b.textContent));
if (subjects.join() !== [...subjects].sort().join()) throw new Error(`subjects out of order: ${subjects}`);
await shot("13g-browse-mailbox-sorted");
const asOf = await page.$$eval("label", (ls) => ls.find((l) => l.textContent.trim() === "As of")?.htmlFor);
await page.select(`[id="${asOf}"]`, "custom");
await page.waitForSelector('input[type="datetime-local"]');
await page.$eval('input[type="datetime-local"]', (el) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, "2020-01-01T00:00");
  el.dispatchEvent(new Event("input", { bubbles: true }));
});
await waitText("No backup was made before this time.");
await page.select(`[id="${asOf}"]`, "");
await waitText("Showing the backup of");

// 4d2. The tasks panel in the header lists recent runs and opens one.
await page.click(".tasks-button");
await page.waitForSelector(".tasks-panel:popover-open");
await page.waitForSelector(".tasks-panel .task-title");
await shot("13h-tasks-panel");
await page.click(".tasks-panel .task-title");
await page.waitForFunction(() => location.pathname === "/jobs" && location.search.startsWith("?run="));
await page.waitForSelector("dialog[open]");
if (await page.$(".tasks-panel:popover-open")) throw new Error("tasks panel stayed open");
await page.keyboard.press("Escape");
await page.waitForFunction(() => !document.querySelector("dialog[open]") && location.search === "");

// 4d2. Jobs: live progress of a running run; limit a job to part of a module.
await clickText(".sidebar a", "Backup jobs");
await waitText("Running now");
await waitText("about 25 min left");
await shot("12f-jobs-running");
await clickText(".now-run button", "Stop");
await clickText(".now-run button", "Stop run");
await page.waitForFunction(() =>
  ["Stop requested", "Stopped"].some((t) => document.body.innerText.includes(t)),
);
await shot("12h-jobs-stopping");
await clickText("button", "Edit");
await page.waitForSelector("dialog[open]");
await clickText("dialog label", "Entire organization, except selected categories");
await page.waitForFunction(() => [...document.querySelectorAll(".scope-items label")].some((l) => l.textContent.startsWith("Groups")));
await page.evaluate(() => [...document.querySelectorAll(".scope-items label")].find((l) => l.textContent.startsWith("Groups")).click());
await waitText("Leave out: 1 of");
await shot("12g-job-scope");
await clickText("dialog button", "Save job");
await page.waitForFunction(() => !document.querySelector("dialog[open]"));
await clickText("button", "Edit");
await page.waitForSelector("dialog[open]");
await waitText("Leave out: 1 of");
await page.keyboard.press("Escape");
await page.waitForFunction(() => !document.querySelector("dialog[open]"));

// 4d3. Retention: a 1-year policy with its preview; a hold with a reason.
await clickText(".sidebar a", "Retention");
await waitText("Keep restore points for");
await page.select('select[id^="ret-"]', "365");
await waitText("Nothing is old enough to be removed yet");
// Shorter than "forever": Save waits for the confirmation even when nothing expires today.
if (!(await page.$eval('form button[type="submit"]', (b) => b.disabled))) throw new Error("Save enabled without confirmation");
await page.click('input[id$="-ok"]');
await clickText("form button", "Save");
await waitText("Retention for Primary: 1 year");
await page.waitForFunction(() => [...document.querySelectorAll("#holds-h ~ * th, table th")].some((t) => t.textContent.startsWith("Ada Lovelace")));
await page.evaluate(() => {
  const row = [...document.querySelectorAll("tr")].find((r) => r.querySelector("th")?.textContent.startsWith("Ada Lovelace"));
  [...row.querySelectorAll("button")].find((b) => b.textContent === "Place hold").click();
});
await page.waitForSelector("dialog[open]");
await type("Reason", "Departed employee, keep for review");
await clickText("dialog button", "Place hold");
await waitText("Ada Lovelace is on hold.");
await waitText("Departed employee, keep for review");
await shot("16-retention");

// 4e. Notifications: SMTP settings, a failing test send shows the reason, alerts list.
await clickText(".sidebar a", "Notifications");
await page.waitForSelector("#recipients");
await clickText("label", "Send email notifications");
await page.type("#recipients", "admins@contoso.test");
await page.click("#m-smtp");
await page.waitForSelector("#smtp");
const fill = async (label, value) => {
  const id = await page.evaluate(
    (l) => [...document.querySelectorAll("label")].find((x) => x.textContent.trim() === l)?.htmlFor,
    label,
  );
  await page.type(`#${id}`, value);
};
await fill("Server", "127.0.0.1");
await page.evaluate(() => {
  const port = [...document.querySelectorAll("label")].find((x) => x.textContent.trim() === "Port").htmlFor;
  const el = document.getElementById(port);
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, "1");
  el.dispatchEvent(new Event("input", { bubbles: true }));
});
await fill("From address", "backup@contoso.test");
// Success toasts from earlier steps sit over the bottom-right Save button until they expire.
await page.waitForFunction(() => !document.querySelector(".toast"), { timeout: 15000 });
await clickText("button", "Save");
await waitText("Notification settings saved.");
await shot("14a-notifications");
await clickText(".card-head button", "Send test email");
await waitText("SMTP 127.0.0.1:1");
await shot("14b-test-failed");
await clickText(".sidebar a", "Alerts");
await waitText("Break-glass");
await shot("14c-alerts");

// 5. Users: open dialog, validation, Esc closes.
await clickText(".sidebar a", "Users");
await page.waitForNetworkIdle();
await clickText("button", "New break-glass admin");
await page.waitForSelector("dialog[open]");
await type("Password", "short");
await page.keyboard.press("Tab");
await shot("13-dialog-validation");
console.log("aria-invalid after blur:", await page.$eval("dialog input[type=password]", (e) => e.getAttribute("aria-invalid")));
await page.keyboard.press("Escape");
await page.waitForFunction(() => !document.querySelector("dialog[open]"));

// 6. Theme menu: force dark.
await page.select(".theme-select select", "dark");
await shot("14-users-forced-dark");
console.log("data-theme:", await page.evaluate(() => document.documentElement.dataset.theme));

// 7. Mobile layout.
await page.setViewport({ width: 390, height: 800 });
await shot("15-mobile");

// 7b. Every page at phone, tablet and laptop widths: nothing may stick out
// past the screen edge (wide tables scroll inside their own box instead).
const WIDTHS = [360, 768, 1024];
const overflowing = () =>
  page.evaluate(() => {
    const vw = document.documentElement.clientWidth;
    const scrolls = (el) => {
      for (let p = el.parentElement; p; p = p.parentElement) {
        const o = getComputedStyle(p).overflowX;
        if (o === "auto" || o === "scroll" || o === "hidden") return p !== document.documentElement && p !== document.body;
      }
      return false;
    };
    const out = new Set();
    if (document.documentElement.scrollWidth > vw + 1) {
      out.add(`page scrolls sideways (${document.documentElement.scrollWidth} > ${vw})`);
      // Name the widest leaf elements, wherever they are.
      const leaves = [...document.querySelectorAll("body *")]
        .filter((el) => el.getBoundingClientRect().right > vw + 1 && ![...el.children].some((c) => c.getBoundingClientRect().right > vw + 1))
        .sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right)
        .slice(0, 3);
      for (const el of leaves) {
        const path = [];
        for (let p = el; p && p !== document.body && path.length < 5; p = p.parentElement)
          path.unshift(p.tagName.toLowerCase() + (typeof p.className === "string" && p.className ? "." + p.className.trim().split(/\s+/)[0] : ""));
        out.add(`  widest: ${path.join(" > ")} [${Math.round(el.getBoundingClientRect().right)}] visible=${el.checkVisibility?.()}`);
      }
    }
    for (const el of document.querySelectorAll("body *")) {
      if (!el.checkVisibility?.() || el.closest("[popover]:not(:popover-open)")) continue;
      const r = el.getBoundingClientRect();
      if (r.width && (r.right > vw + 1 || r.left < -1) && !scrolls(el)) {
        const id = el.tagName.toLowerCase() + (el.className && typeof el.className === "string" ? "." + el.className.trim().split(/\s+/).join(".") : "");
        out.add(`${id} [${Math.round(r.left)}..${Math.round(r.right)}]`);
      }
    }
    return [...out].slice(0, 8);
  });
const sweepRoutes = [...(await page.$$eval(".sidebar a", (as) => as.map((a) => new URL(a.href).pathname))), "/browse?object=mailbox"];
mkdirSync(`${OUT}responsive`, { recursive: true });
const layoutProblems = [];
for (const width of WIDTHS) {
  await page.setViewport({ width, height: 900 });
  for (const path of sweepRoutes) {
    if (path.includes("?object=mailbox")) {
      await page.goto(BASE + "/browse", { waitUntil: "networkidle0" });
      await pickArea("ada@", "Ada Lovelace", `responsive/${width}-area-picker`);
      await page.waitForSelector(".folder-tree");
    } else {
      await page.goto(BASE + path, { waitUntil: "networkidle0" });
    }
    const name = path === "/" ? "overview" : path.replace(/^\//, "").replace(/[/?=]/g, "-");
    await page.screenshot({ path: `${OUT}responsive/${width}-${name}.png`, fullPage: true });
    for (const p of await overflowing()) layoutProblems.push(`${width}px ${path}: ${p}`);
  }
  await page.click(".tasks-button");
  await page.waitForSelector(".tasks-panel:popover-open");
  await page.screenshot({ path: `${OUT}responsive/${width}-tasks.png` });
  for (const p of await overflowing()) layoutProblems.push(`${width}px tasks panel: ${p}`);
  await page.keyboard.press("Escape");
  if (width < 1024) {
    // Phones: navigation and account settings are behind the Menu button.
    await page.click(".menu-button");
    await page.waitForSelector(".sidebar.open");
    await page.screenshot({ path: `${OUT}responsive/${width}-menu.png`, fullPage: true });
    for (const p of await overflowing()) layoutProblems.push(`${width}px menu: ${p}`);
    await clickText(".sidebar.open a", "Backup jobs");
    await page.waitForFunction(() => !document.querySelector(".sidebar.open"));
  }
}
if (layoutProblems.length) errors.push(`layout problems:\n  ${layoutProblems.join("\n  ")}`);
else console.log("layout: nothing overflows at", WIDTHS.join(", "), "px");
await page.setViewport({ width: 1280, height: 860 });

// 8. Translation. In the pseudo-language every translated string is accented
// and bracketed, so plain-ASCII interface text was never passed through t().
// Data (names, ids, code, dates, text marked data-source="server") is skipped.
await page.setViewport({ width: 1280, height: 860 });
await page.select(".theme-select select", "light");
const routes = await page.$$eval(".sidebar a", (as) => as.map((a) => new URL(a.href).pathname));
const SERVER_TEXT = [
  // Sent in English by the server until server-side messages are translated.
  /^Entra ID$/, /^Exchange Online$/, /^Users$/, /^Groups$/, /^Administrative units$/, /^App registrations$/,
  /^Enterprise apps and consents$/, /^Ada Lovelace$/, /^Primary$/, /^Contoso Backup$/, /^Microsoft 365 backup$/,
  /^Nightly backup$/, /^breakglass$/, /^Mail Safehouse/,
  // The same in every language.
  /^SMTP$/,
];
const untranslated = async () =>
  page.evaluate(() => {
    const UI = "h1,h2,h3,label,button,legend,summary,th[scope=col],option,.hint,.badge,p,dt,a,span.muted";
    const SKIP = "[data-source=server],time,code,pre,td,th[scope=row],.scope-items,.browse-areas,.who,.module-settings,.mail-body,.json,.lang-select option";
    const found = new Set();
    for (const el of document.querySelectorAll(UI)) {
      if (el.closest(SKIP) || !el.checkVisibility?.()) continue;
      for (const node of el.childNodes) {
        const s = node.nodeType === Node.TEXT_NODE ? node.textContent.trim() : "";
        if (/[A-Za-z]{3,}/.test(s) && !/[\u00C0-\u024F\u1E00-\u1EFF]/.test(s)) found.add(s);
      }
    }
    return [...found];
  });
await page.evaluate(() => localStorage.setItem("mailsafehouse.lang", "en-XA"));
const leftovers = new Map();
for (const path of routes) {
  await page.goto(BASE + path, { waitUntil: "networkidle0" });
  for (const s of await untranslated())
    if (!SERVER_TEXT.some((re) => re.test(s))) leftovers.set(s, path);
}
await shot("17-pseudo");
if (leftovers.size)
  errors.push(`untranslated text:\n${[...leftovers].map(([s, p]) => `  ${p}: ${s}`).join("\n")}`);

// French screenshots, for checking layout with longer text.
await page.evaluate(() => localStorage.setItem("mailsafehouse.lang", "fr"));
for (const [path, name] of [["/", "18a-fr-overview"], ["/jobs", "18b-fr-jobs"], ["/settings/retention", "18c-fr-retention"], ["/settings/notifications", "18d-fr-notifications"]]) {
  await page.goto(BASE + path, { waitUntil: "networkidle0" });
  await shot(name);
}
console.log("lang:", await page.evaluate(() => document.documentElement.lang));
await page.evaluate(() => localStorage.removeItem("mailsafehouse.lang"));
await page.goto(BASE + "/", { waitUntil: "networkidle0" });

// 9. Sign out returns to login.
await clickText("button", "Sign out");
await waitText("Sign in");
console.log("after sign-out:", new URL(page.url()).pathname);

await browser.close();
// Expected: 401 (session probe while signed out), 403 (wrong setup token),
// 502 (test email to a relay that is not there).
const unexpected = errors.filter((e) => !/status of (401|403|502)/.test(e));
console.log(unexpected.length ? `ERRORS:\n${unexpected.join("\n")}` : "smoke test passed");
process.exitCode = unexpected.length ? 1 : 0;
