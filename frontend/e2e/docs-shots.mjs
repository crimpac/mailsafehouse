// Screenshots for the documentation, from the mock API (made-up Contoso data).
//
//   npm run docs-shots        (from frontend/; needs python3 and Chrome)
//
// Starts scripts/mockapi.py and the Vite dev server on spare ports, walks
// through first-run setup, the setup wizard and the main pages, and writes
// docs/images/*.webp. Run it again after changing a page the docs show.
//
//   CHROME_PATH   Chrome/Chromium executable
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const ROOT = fileURLToPath(new URL("../../", import.meta.url));
const OUT = `${ROOT}docs/images/`;
const MOCK_PORT = 8199;
const WEB_PORT = 5299;
const MOCK = `http://127.0.0.1:${MOCK_PORT}`;
const WEB = `http://localhost:${WEB_PORT}`;
const CHROME =
  process.env.CHROME_PATH ??
  (process.platform === "darwin"
    ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    : "/usr/bin/chromium");
mkdirSync(OUT, { recursive: true });

const children = [
  spawn("python3", [`${ROOT}scripts/mockapi.py`, String(MOCK_PORT)], { stdio: "inherit" }),
  spawn("npx", ["vite", "--port", String(WEB_PORT), "--strictPort"], {
    cwd: `${ROOT}frontend`,
    env: { ...process.env, MAILSAFEHOUSE_DEV_API: MOCK },
    stdio: "ignore",
  }),
];
const stop = () => children.forEach((c) => c.kill());
process.on("exit", stop);

async function ready(url) {
  for (let i = 0; i < 100; i++) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`${url} did not start`);
}
await ready(`${MOCK}/api/v1/system`);
await ready(WEB);

const flags = (f) =>
  fetch(`${MOCK}/__mock`, { method: "POST", body: JSON.stringify(f) }).then((r) => r.json());

const browser = await puppeteer.launch({ executablePath: CHROME, headless: true });
const page = await browser.newPage();
// Narrow enough that text stays readable when the docs scale it down.
await page.setViewport({ width: 1100, height: 760, deviceScaleFactor: 2 });
await page.emulateMediaFeatures([
  { name: "prefers-color-scheme", value: "light" },
  { name: "prefers-reduced-motion", value: "reduce" },
]);
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));

const settle = () => new Promise((r) => setTimeout(r, 400));
const go = async (path) => {
  await page.goto(`${WEB}${path}`, { waitUntil: "networkidle0" });
  await settle();
};
const made = [];
/** Save the page (the whole height when `full`), or one element. */
const shot = async (name, { full = false, element } = {}) => {
  await settle();
  // No caret or focus ring in pictures.
  await page.evaluate(() => document.activeElement instanceof HTMLElement && document.activeElement.blur());
  const target = element ? await page.waitForSelector(element) : page;
  await target.screenshot({ path: `${OUT}${name}.webp`, type: "webp", quality: 82, ...(element ? {} : { fullPage: full }) });
  made.push(name);
};
const click = async (selector, text) => {
  const handle = await page.waitForFunction(
    (sel, txt) => [...document.querySelectorAll(sel)].find((e) => e.textContent.trim().startsWith(txt)),
    { timeout: 5000 },
    selector,
    text,
  ).catch(async () => {
    const seen = await page.$$eval(selector, (es) => es.map((e) => e.textContent.trim()).filter(Boolean));
    throw new Error(`no ${selector} "${text}" on ${page.url()}; there are: ${seen.join(" | ")}`);
  });
  await handle.asElement().click();
  await settle();
};
/** Click the n-th (from 0) element matching `selector` whose text starts with `text`. */
const clickNth = async (selector, text, n) => {
  await page.waitForSelector(selector);
  const all = await page.$$(selector);
  const matching = [];
  for (const h of all) if ((await h.evaluate((e) => e.textContent.trim())).startsWith(text)) matching.push(h);
  if (!matching[n]) throw new Error(`no ${selector} "${text}" number ${n + 1}`);
  await matching[n].click();
  await settle();
};
const fill = async (label, text) => {
  const id = await page.$$eval(
    "label",
    (ls, l) => ls.find((x) => x.textContent.trim().replace(/\s*\*$/, "").startsWith(l))?.htmlFor,
    label,
  );
  if (!id) throw new Error(`no field ${label}`);
  await page.click(`[id="${id}"]`, { count: 3 }); // select what is there, to replace it
  await page.keyboard.press("Backspace");
  await page.type(`[id="${id}"]`, text);
};

try {
  // -- first run -----------------------------------------------------------
  await flags({ first_run: true, wizard: "idle" });
  await go("/");
  await fill("Setup token", "msh-4QX7-PL2M-9DKA");
  await fill("Display name", "Break-glass 1");
  await fill("Username", "breakglass");
  await fill("Password", "correct horse battery staple");
  await fill("Confirm password", "correct horse battery staple");
  await shot("setup-account");
  await click("button", "Continue");
  await shot("setup-authenticator", { full: true });

  // -- setup wizard --------------------------------------------------------
  await flags({ first_run: false, wizard: "waiting" });
  await go("/setup/wizard");
  await shot("wizard-sign-in");
  await flags({ wizard: "signed_in" });
  await go("/setup/wizard");
  await shot("wizard-found", { full: true });
  await click("button", "Next");
  for (const m of ["Exchange Online", "OneDrive", "Entra ID"]) await click("label", m);
  await shot("wizard-modules", { full: true });
  await click("button", "Next");
  await fill("Who gets alerts", "it-team@contoso.com");
  await shot("wizard-alerts", { full: true });
  await click("button", "Next");
  await shot("wizard-people", { full: true });
  await click("button", "Next");
  await shot("wizard-review", { full: true });
  await flags({ wizard: "provisioning" });
  await go("/setup/wizard");
  await shot("wizard-applying", { full: true });
  await flags({ wizard: "storage" });
  await go("/setup/wizard");
  await shot("wizard-storage", { full: true });
  await flags({ wizard: "job" });
  await go("/setup/wizard");
  await shot("wizard-job", { full: true });

  // -- everyday pages ------------------------------------------------------
  await flags({ wizard: "done" });
  await go("/");
  await shot("overview");
  await go("/jobs");
  await shot("jobs", { full: true });
  await clickNth("button", "Details", 1); // a finished run
  await shot("run-details", { element: "dialog[open]" });
  await go("/browse?object=1");
  await shot("browse");
  await click("button.link-button", "Q4 budget review");
  await shot("browse-message", { element: "dialog[open]" });
  await go("/browse?object=1");
  await click("button", "Restore mailbox");
  await shot("restore", { element: "dialog[open]" });
  await go("/users");
  await shot("users", { full: true });
} finally {
  await browser.close();
  stop();
}

if (errors.length) {
  console.error(`Page errors:\n${errors.join("\n")}`);
  process.exitCode = 1;
}
console.log(`Wrote ${made.length} screenshots to docs/images/: ${made.join(", ")}`);
