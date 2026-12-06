#!/usr/bin/env node
// <SITE> runner, from the site-runner kit. Copy this file and site-lib.cjs into the tool's own
// folder, rename, and fill every TODO(site) from what explore.cjs showed you.
//
//   node runner.cjs check                                  logged in? (+ a read-only figure, e.g. balance)
//   node runner.cjs run <job.json> <outdir> --max-cost N   one job, results saved under <outdir>
//
// stdout: one JSON line, {"ok":true,...} or {"ok":false,"error":<code>,"detail":...}; exit 1 on failure.
// The queue layer (cron) validates jobs, applies caps and alerts the owner on runner faults.
"use strict";
const fs = require("fs");
const path = require("path");
const lib = require("./site-lib.cjs");
const { Stop, sleep } = lib;

const SITE = {
  match: "app.example.com",                         // TODO(site): part of the app's URL
  url: "https://app.example.com/workspace",         // TODO(site): page the jobs run on
  ready: '[data-testid="workspace-root"]',          // TODO(site): exists only when the app is usable
  loggedOut: async page => page.url().includes("/login"),   // TODO(site): how a logged-out session looks
  ownPopovers: ['[data-testid="duration-slider"]'], // TODO(site): our own popovers that are role=dialog
};
const open = () => lib.connect({ profile: process.env.SITE_PROFILE });

// TODO(site): a read-only figure that proves the session works (balance, account name, count).
async function readFigure(page) {
  return lib.firstNumber(await page.locator('[role="banner"]').innerText().catch(() => ""));
}

async function run(page, job, outdir, maxCost) {
  const t0 = Date.now();
  const guard = () => lib.assertNoDialog(page, { allow: SITE.ownPopovers, shotDir: outdir });
  await guard();

  // 1. Settings: only through stable hooks (data-testid, then role+name). Never by text position.
  // TODO(site): e.g. await lib.pick(page, "model-select", `model-select-option-${job.modelId}`);
  // 2. Inputs: clear and fill.
  // TODO(site): const box = page.getByRole("textbox", { name: "Prompt" }).filter({ visible: true }).first();
  //             await box.fill(job.prompt);
  await guard();

  // 3. Irreversible step: read the site's own price/consequence, settled, and refuse over the cap.
  const go = page.getByTestId("submit");             // TODO(site)
  const cost = await lib.settled(async () => lib.firstNumber(await go.innerText()), { what: "price" });
  if (cost > maxCost) throw new Stop("cost_over_cap", `site shows ${cost}, cap ${maxCost}`);
  if (await go.isDisabled()) throw new Stop("submit_disabled", await go.innerText());

  // 4. Submit once, then detect results by NEW ids (never "the first image on the page").
  const known = new Set(await lib.newIds(page, "result-", new Set()));   // TODO(site): result id prefix
  const before = await readFigure(page);
  await go.click();
  await sleep(2500);
  await guard();                                     // terms/upsell popups appear right after a click

  const limitMs = Number(process.env.SITE_TIMEOUT_MIN || 6) * 60000;
  while (Date.now() - t0 < limitMs) {
    await sleep(4000);
    await guard();
    const fresh = await lib.newIds(page, "result-", known);
    if (fresh.length) {
      // TODO(site): wait until each result is really ready (media loaded, status "done"), then map
      // the shown (resized/CDN) URL to the original and download it.
      const files = [];
      // files.push(await lib.download(originalUrl, outdir, id));
      const after = await readFigure(page);
      return { cost, before, after, files, seconds: Math.round((Date.now() - t0) / 1000) };
    }
  }
  await page.screenshot({ path: path.join(outdir, "timeout.png") }).catch(() => {});
  throw new Stop("timeout", `no result after ${limitMs / 60000} min; the action may have happened, check the site`);
}

lib.cli(module, async ([cmd, jobPath, outdir, ...rest]) => {
  if (cmd === "run") {
    const i = rest.indexOf("--max-cost");
    const maxCost = i < 0 ? NaN : Number(rest[i + 1]);
    if (!jobPath || !outdir || !(maxCost > 0)) throw new Stop("usage", "run <job.json> <outdir> --max-cost N");
    fs.mkdirSync(outdir, { recursive: true });
    const job = JSON.parse(fs.readFileSync(jobPath, "utf8"));
    const conn = await open();
    try { return await run(await lib.sitePage(conn.browser, SITE), job, outdir, maxCost); }
    finally { await conn.close(); }
  }
  if (cmd === "check") {
    const conn = await open();
    try {
      const page = await lib.sitePage(conn.browser, SITE);
      return { figure: await lib.settled(() => readFigure(page), { what: "figure", reads: 2 }) };
    } finally { await conn.close(); }
  }
  throw new Stop("usage", "check | run <job.json> <outdir> --max-cost N");
});
