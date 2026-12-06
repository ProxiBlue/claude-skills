#!/usr/bin/env node
// Learn a site's layout (build time, read-only). Attaches to the login window on the debug port,
// or starts a headless copy of SITE_PROFILE (then SITE_URL is opened first). Prints plain text for
// Claude to read. SITE_MATCH picks the site's tab when several are open.
//
//   SITE_CDP_PORT=9333 node explore.cjs page [url-part]       URL, title, accessibility snapshot (N=chars, default 6000)
//   node explore.cjs testids [regex]                          every data-testid (stable hooks), with tag and label
//   node explore.cjs menu <testid>                            open that menu/popover, list its items + test ids, close it
//   node explore.cjs goto <url>                               navigate the site tab, then `page`
//   node explore.cjs shot <file.png>                          screenshot of the site tab
//   node explore.cjs net <seconds>                            log the site's XHR/fetch calls while you click in the window
//
// Only `menu` clicks, and only to open and close a menu. Never use this to submit anything.
"use strict";
const { connect, sleep } = require("./site-lib.cjs");

(async () => {
  const [cmd, arg] = process.argv.slice(2);
  const conn = await connect();
  try {
    const ctx = conn.browser.contexts()[0];
    const pages = ctx.pages().filter(p => /^https?:/.test(p.url()));
    let page = pages.find(p => process.env.SITE_MATCH && p.url().includes(process.env.SITE_MATCH)) || pages[0] || ctx.pages()[0] || await ctx.newPage();
    page.setDefaultTimeout(8000);
    // A fresh headless copy opens on about:blank: go to the site first (SITE_URL), except for goto.
    if (cmd !== "goto" && !/^https?:/.test(page.url()) && process.env.SITE_URL) {
      await page.goto(process.env.SITE_URL, { waitUntil: "domcontentloaded", timeout: 45000 });
      await sleep(2000);
    }
    if (cmd === "goto") { await page.goto(arg, { waitUntil: "domcontentloaded", timeout: 45000 }); await sleep(3000); }
    if (cmd === "page" || cmd === "goto") {
      if (arg && cmd === "page") page = pages.find(p => p.url().includes(arg)) || page;
      console.log(`URL ${page.url()}\nTITLE ${await page.title()}`);
      console.log((await page.locator("body").ariaSnapshot()).slice(0, Number(process.env.N || 6000)));
    } else if (cmd === "testids") {
      const re = arg ? new RegExp(arg, "i") : null;
      const rows = await page.locator("[data-testid]").evaluateAll(els => els.map(e =>
        `${e.getAttribute("data-testid")}  <${e.tagName.toLowerCase()}${e.getAttribute("role") ? " role=" + e.getAttribute("role") : ""}> ` +
        (e.getAttribute("aria-label") || e.innerText || "").replace(/\s+/g, " ").trim().slice(0, 60)));
      console.log([...new Set(rows)].filter(r => !re || re.test(r)).join("\n") || "(no data-testid on this page: use roles and labels from `page`)");
    } else if (cmd === "menu") {
      await page.getByTestId(arg).first().click();
      await sleep(800);
      const info = await page.evaluate(() => {
        const roots = [...document.querySelectorAll("[role=menu],[role=listbox],[role=dialog],[data-radix-popper-content-wrapper]")]
          .filter(r => r.getClientRects().length);
        const r = roots[roots.length - 1];
        if (!r) return "(no popup opened)";
        const items = [...r.querySelectorAll("[role=menuitem],[role=option],[role=menuitemradio],[role=radio],[role=slider],[data-testid],button,input")]
          .map(e => `${e.getAttribute("data-testid") || "-"}  <${e.getAttribute("role") || e.tagName.toLowerCase()}> ` +
            `${(e.innerText || e.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim().slice(0, 80)}` +
            (e.getAttribute("role") === "slider" ? ` [min ${e.getAttribute("aria-valuemin")} max ${e.getAttribute("aria-valuemax")} now ${e.getAttribute("aria-valuenow")}]` : ""));
        return `popup role=${r.getAttribute("role") || "-"} testid=${r.getAttribute("data-testid") || "-"}\n` + [...new Set(items)].join("\n");
      });
      console.log(info);
      await page.keyboard.press("Escape");
    } else if (cmd === "shot") {
      await page.screenshot({ path: arg || "site.png" });
      console.log(`saved ${arg || "site.png"}`);
    } else if (cmd === "net") {
      const secs = Number(arg || 30);
      page.on("request", r => { if (["xhr", "fetch"].includes(r.resourceType())) console.log(`${r.method()} ${r.url().slice(0, 200)}`); });
      console.log(`listening ${secs}s: use the site window now`);
      await sleep(secs * 1000);
    } else {
      console.log("usage: explore.cjs page [url-part] | testids [regex] | menu <testid> | goto <url> | shot <file> | net <seconds>");
      process.exitCode = 2;
    }
  } finally { await conn.close(); }
})().catch(e => { console.error(`ERR ${e.code || ""} ${e.message}`); process.exit(1); });
