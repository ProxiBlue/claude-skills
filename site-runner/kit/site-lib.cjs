// site-lib: shared pieces for a site runner (a small deterministic "app" that drives one website
// through Chrome DevTools Protocol). Copy the kit next to your runner; nothing here is site-specific.
//
// Learned on the Zeely runner (pb-paperclip, 2026-12-06):
//   - one Chrome profile per site, always --password-store=basic (cron has no keyring: Chrome
//     silently drops cookies it cannot decrypt, and the site looks logged out);
//   - attach to the owner's open login window when it is there, else start a headless copy of the
//     same profile, and kill only the copy we started;
//   - a popup we did not open is never clicked away: stop with an error code;
//   - prices and counters settle a moment after a setting changes: read until stable.
"use strict";
const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");

const sleep = ms => new Promise(r => setTimeout(r, ms));

// Every failure leaves as {ok:false, error:<code>, detail}. Codes the queue/alert layer knows:
// logged_out, unexpected_dialog, profile_busy, chrome_start_failed, page_not_loaded, option_missing,
// cost_over_cap, value_unreadable, timeout, usage, bad_job.
class Stop extends Error {
  constructor(code, detail) { super(`${code}: ${detail || ""}`); this.code = code; this.detail = detail || ""; }
}

// playwright-core: an explicit path, the project's own copy, or the host's pinned copy. Never npx.
function loadPlaywright() {
  const tries = [process.env.SITE_PLAYWRIGHT, "playwright-core",
    path.join(process.env.HOME || "", ".local/share/pb-paperclip/tools/look/node_modules/playwright-core")].filter(Boolean);
  for (const t of tries) { try { return require(t); } catch { /* next */ } }
  throw new Stop("usage", "playwright-core not found: set SITE_PLAYWRIGHT or npm install --prefix <tool dir> playwright-core@<exact version>");
}

function defaults(o = {}) {
  return {
    port: Number(o.port || process.env.SITE_CDP_PORT || 9333),
    profile: o.profile || process.env.SITE_PROFILE,
    chrome: o.chrome || process.env.SITE_CHROME || ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"].find(p => fs.existsSync(p)),
    headlessArgs: o.headlessArgs || [],
  };
}

// Attach to a Chrome already serving the debug port (the owner's login window), else start a
// headless copy of the profile. Returns {browser, started, close()}.
async function connect(o = {}) {
  const c = defaults(o);
  const { chromium } = loadPlaywright();
  const cdp = `http://127.0.0.1:${c.port}`;
  try { const browser = await chromium.connectOverCDP(cdp, { timeout: 4000 }); return wrap(browser, null); }
  catch { /* nothing on the port */ }
  if (!c.profile) throw new Stop("usage", "no Chrome on the debug port and no profile (SITE_PROFILE) to start one");
  const lk = lockState(c.profile);
  if (lk === "live" || lk === "foreign") throw new Stop("profile_busy", `a Chrome ${lk === "foreign" ? "on another machine " : ""}uses this profile without the debug port; close it or reopen it with login.sh`);
  clearStaleLock(c.profile);
  if (!c.chrome) throw new Stop("chrome_start_failed", "no Chrome binary found (set SITE_CHROME)");
  const child = spawn(c.chrome, ["--headless=new", `--user-data-dir=${c.profile}`, "--password-store=basic",
    "--remote-debugging-address=127.0.0.1", `--remote-debugging-port=${c.port}`, "--no-first-run",
    "--no-default-browser-check", "--window-size=1440,1000", ...c.headlessArgs, "about:blank"], { stdio: "ignore", detached: true });
  for (let i = 0; i < 40; i++) {
    await sleep(500);
    try { return wrap(await chromium.connectOverCDP(cdp, { timeout: 2000 }), child); } catch { /* retry */ }
  }
  try { process.kill(-child.pid); } catch { /* gone */ }
  throw new Stop("chrome_start_failed", "headless Chrome did not open its debug port");
}

// Chrome's profile lock is a symlink "SingletonLock -> <host>-<pid>". A killed Chrome or a power cut
// leaves it behind, and every later start would look "busy". -> "none" | "live" | "stale" | "foreign".
function lockState(profile) {
  let target;
  try { target = fs.readlinkSync(path.join(profile, "SingletonLock")); } catch { return "none"; }
  const m = target.match(/^(.*)-(\d+)$/);
  if (!m) return "live";                                  // unknown format: be careful
  if (m[1] !== require("os").hostname()) return "foreign"; // another machine: never touch
  try { process.kill(Number(m[2]), 0); return "live"; } catch (e) { return e.code === "EPERM" ? "live" : "stale"; }
}

function clearStaleLock(profile) {
  if (lockState(profile) !== "stale") return false;
  for (const f of ["SingletonLock", "SingletonCookie", "SingletonSocket"]) {
    try { fs.unlinkSync(path.join(profile, f)); } catch { /* already gone */ }
  }
  return true;
}

function alive(pid) { try { process.kill(pid, 0); return true; } catch { return false; } }

function wrap(browser, child) {
  return {
    browser, started: Boolean(child),
    async close() {
      if (child) {
        // Ask Chrome to quit so it removes its own lock; force only if it hangs.
        try { const s = await browser.newBrowserCDPSession(); await s.send("Browser.close"); } catch { /* already closing */ }
        for (let i = 0; i < 20 && alive(child.pid); i++) await sleep(250);
        if (alive(child.pid)) { try { process.kill(-child.pid, "SIGKILL"); } catch { /* gone */ } }
      }
      await browser.close().catch(() => {});            // over CDP this only disconnects
    },
  };
}

// The site's tab: reuse one whose URL contains `match`, else open `url`. `ready` is a selector that
// only exists when the app is usable; `loggedOut(page)` returns true on the login screen.
async function sitePage(browser, { match, url, ready, loggedOut, timeoutMs = 30000 }) {
  const ctx = browser.contexts()[0] || await browser.newContext();
  let page = ctx.pages().find(p => p.url().includes(match));
  if (!page) { page = await ctx.newPage(); }
  page.setDefaultTimeout(10000);
  if (!page.url().includes(match)) await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45000 });
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    if (loggedOut && await loggedOut(page)) throw new Stop("logged_out", "the site asks for a login: run login.sh and log in once");
    if (await page.locator(ready).count()) return page;
    await sleep(500);
  }
  throw new Stop("page_not_loaded", page.url());
}

// Stop on any visible dialog we did not open. `allow` = selectors of our own popovers that are open
// on purpose. Never click a dialog away: terms, consent and upsells are the owner's call.
async function assertNoDialog(page, { allow = [], shotDir } = {}) {
  const found = await page.evaluate(allow => [...document.querySelectorAll("[role=dialog],[role=alertdialog]")]
    .filter(d => d.getClientRects().length && !allow.some(sel => d.matches(sel) || d.querySelector(sel)))
    .map(d => d.innerText.replace(/\s+/g, " ").trim().slice(0, 300)), allow);
  if (found.length) {
    if (shotDir) await page.screenshot({ path: path.join(shotDir, "dialog.png") }).catch(() => {});
    throw new Stop("unexpected_dialog", found.join(" || "));
  }
}

// Open a menu by its test id and click one option by its test id; close the menu if it stays open.
async function pick(page, buttonTestId, optionTestId) {
  await page.getByTestId(buttonTestId).click();
  const opt = page.getByTestId(optionTestId);
  if (!(await opt.count())) { await page.keyboard.press("Escape"); throw new Stop("option_missing", optionTestId); }
  await opt.first().click();
  await sleep(300);
  if (await opt.first().isVisible().catch(() => false)) await page.keyboard.press("Escape");
}

// Read a value until it holds still (prices, balances, counters re-render after a change).
// `read` returns a number or null. Throws value_unreadable if it never settles.
async function settled(read, { reads = 4, intervalMs = 500, maxMs = 15000, what = "value" } = {}) {
  let last, same = 0;
  const t0 = Date.now();
  while (Date.now() - t0 < maxMs) {
    const v = await read();
    same = v != null && v === last ? same + 1 : 0;
    last = v;
    if (same >= reads - 1) return v;
    await sleep(intervalMs);
  }
  throw new Stop("value_unreadable", `${what} did not settle (last ${last})`);
}

// First standalone number in a text ("Studio 2,598 Ask AI" -> 2598).
function firstNumber(text) {
  const m = String(text || "").match(/(?:^|\s)(\d{1,3}(?:,\d{3})+|\d+)(?=\s|$)/);
  return m ? Number(m[1].replace(/,/g, "")) : null;
}

// Test ids of a prefix that were not there before (new results: images, jobs, rows).
async function newIds(page, prefix, known) {
  const ids = await page.locator(`[data-testid^="${prefix}"]`).evaluateAll(els => els.map(e => e.getAttribute("data-testid")));
  return ids.filter(i => !known.has(i));
}

async function download(url, outdir, name) {
  const res = await fetch(url);
  if (!res.ok) throw new Stop("download_failed", `${res.status} ${url}`);
  const type = (res.headers.get("content-type") || "").split(";")[0];
  const ext = { "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "video/mp4": "mp4", "video/webm": "webm",
    "application/pdf": "pdf", "text/csv": "csv", "application/json": "json" }[type] || (path.extname(new URL(url).pathname).slice(1) || "bin");
  const buf = Buffer.from(await res.arrayBuffer());
  const file = path.join(outdir, `${name}.${ext}`);
  fs.writeFileSync(file, buf);
  return { file, bytes: buf.length, contentType: type, url };
}

// Run a CLI main: one JSON line on stdout, exit 1 on failure. `main` gets argv and returns an object.
function cli(mod, main) {
  if (require.main !== mod) return;
  (async () => {
    try { process.stdout.write(JSON.stringify({ ok: true, ...(await main(process.argv.slice(2))) }) + "\n"); }
    catch (e) {
      process.stdout.write(JSON.stringify({ ok: false, error: e.code || "error", detail: e.detail || String(e.message || e).slice(0, 500) }) + "\n");
      process.exitCode = 1;
    }
  })();
}

module.exports = { Stop, sleep, loadPlaywright, connect, lockState, clearStaleLock, sitePage, assertNoDialog, pick, settled, firstNumber, newIds, download, cli };
