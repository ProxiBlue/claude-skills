---
name: site-runner
description: Build a small deterministic "app" that drives one website for us through a real Chrome profile, when the site has no usable API or MCP - learn the site's layout once (Claude explores at build time), then a runner replays it with no AI at runtime, behind caps, a popup guard and owner alerts. Use for "automate this site", "drive the web app", "there's no API for it", "make a bot/runner for <site>", "use my paid <service> account from the agents", "I don't want to click it myself", or when repairing an existing runner after the site changed. Worked example - the Zeely runner in pb-paperclip.
---

# Site runner: drive a website that has no API

A site runner is a small script that drives one website through Chrome DevTools Protocol, the way a
person would, so agents (Paperclip, cron, a project session) can use a service the owner pays for
without the owner clicking ("i do not want to be a meatproxy", Lucas 2026-12-06).

**How it works.** Claude learns the site once at build time (page structure, stable `data-testid`
hooks, menus, prices). The runner then replays fixed steps with no AI calls at runtime: cheap,
fast, testable, and it cannot be talked into doing something else. When the site changes, the
runner stops with an error code, the owner gets an inbox alert, and a Claude session re-learns that
one step (repair loop below). Stagehand (`act()` with `cacheDir`) does the same thing with AI calls
paid per API use: only worth it for a site that changes weekly.

Kit (copy it next to the tool, keep it with the tool's repo):

| File | What |
|---|---|
| `kit/site-lib.cjs` | connect (attach to the login window, else headless copy of the profile), profile-lock handling, `sitePage`, `assertNoDialog`, `pick`, `settled`, `firstNumber`, `newIds`, `download`, `cli` |
| `kit/explore.cjs` | build-time explorer: `page`, `testids`, `menu`, `goto`, `shot`, `net` |
| `kit/login.sh` | opens the site's profile in a normal window for the owner's one-time login |
| `kit/runner-template.cjs` | `check` + `run <job> <outdir> --max-cost N`, with every `TODO(site)` to fill |
| `tests/kit.test.sh` | self-test on a local fixture page (33 checks, no real site): run it after changing the kit |

## When NOT to use it

- The site has an API, MCP or export: use that (ask the vendor first; Zeely said no, so we built one).
- You only need to read a public page: `curl` raw (fleet webfetch rule).
- A one-off task while the owner watches: Claude in Chrome or the chrome-devtools MCP.

## Hard rules (owner and safety)

1. **Terms first.** Read the site's terms of use and acceptable-use policy (curl raw, grep `automat|bot|script|scrap|robot|unofficial`). Write what they say in the tool's README. A clear ban stops the build: tell the owner. A grey area is the owner's call, in his words.
2. **The owner logs in.** Never type a password, one-time code or card number; never create the account; never accept terms, consent or cookie banners for him. `login.sh` opens the window, he logs in once.
3. **Never get past bot checks.** CAPTCHA, "are you human", rate-limit pages: stop with an error code and alert. No stealth plugins, no CAPTCHA solvers, no fingerprint tricks.
4. **Never click a popup we did not open.** `assertNoDialog` stops with `unexpected_dialog` and a screenshot. Our own popovers (menus, sliders that use `role=dialog`) go in the `allow` list.
5. **Money stays manual.** The runner may spend only the plan's own prepaid credits, under caps. Purchases, top-ups, paid ad launches, payments, plan changes: never automated. Read the price the site shows, settled, and refuse above the job's estimate (`cost_over_cap`).
6. **Caps and ledger outside the agents' reach.** Monthly cap, per-job max, per-pass max, a reserve, a pause file, a lock: in a host dir that no agent mounts (e.g. `~/.local/share/pb-<site>/`). Agents only file jobs.
7. **One job at a time, paced.** A few per pass from cron. Never a loop that hammers the site.
8. **Profile and port stay local.** One Chrome profile per site, dir `0700`; debug port bound to `127.0.0.1`; one port per site (Zeely 9333). The profile holds a live login: never copy it into a container or a repo.
9. **Host-only by default.** Chrome and the login live on the host. Agents reach the runner through a queue (Paperclip issues, files), never by holding the browser.

## Build it

0. **Ask first, check terms.** Vendor API/MCP? (one support message by the owner). Terms (rule 1). Owner OK on the grey area.
1. **Profile + login.** `kit/login.sh ~/.local/share/pb-<site>/chrome-profile https://app.<site>/ <port>`. Owner logs in.
2. **Explore (read-only).** With the login window open:
   ```bash
   export SITE_CDP_PORT=<port> SITE_PROFILE=~/.local/share/pb-<site>/chrome-profile SITE_MATCH=app.<site> SITE_URL=https://app.<site>/<page>
   node kit/explore.cjs page                 # structure, roles, labels
   node kit/explore.cjs testids 'generate|model|price|asset'
   node kit/explore.cjs menu <button-testid> # each menu's options and their test ids, prices
   node kit/explore.cjs net 60               # optional: watch the app's calls while the owner clicks once
   ```
   Find: the "ready" hook, the logged-out look, every setting's button + option ids, the input box,
   the action button and where its price shows, how a new result appears (new id), how to get the
   full-size file (thumbnails are often CDN-resized URLs), and a free read-only figure (balance).
   Prefer `data-testid` > role + accessible name > nothing else. Never text position or CSS classes.
3. **Runner.** Copy `site-lib.cjs` + `runner-template.cjs` into the tool, fill each `TODO(site)`. Keep the
   `{ok,error,detail}` contract and error codes; the queue layer depends on them.
4. **One cheap live run** with the smallest real job, watched. Check the file, the price spent, the figure after.
5. **Queue layer** (cron, host): job source (e.g. Paperclip issues with a JSON document), validation and
   cost estimate from a config table, caps/ledger/pause/lock (rule 6), results back to the job, owner
   approval status. On a runner fault (`logged_out`, `unexpected_dialog`, `profile_busy`,
   `chrome_start_failed`, `page_not_loaded`): **one** owner inbox alert per fault code, closed by itself
   on the next good pass. **Weekly keep-alive** `check` (free) keeps the session fresh and finds a
   logout before a job needs it.
6. **Tests.** Job validation, cost and caps, alert state machine, runner CLI contract, URL mapping (pure,
   no browser). Plus the kit self-test. Add them to the repo's test runner.
7. **Agent instructions.** A short skill or doc for the agents: how to file a job, fields, limits, and
   the honesty rules for that site's output. Attach it only to agents that need it.
8. **cron** through `cron-guard.sh`, log to `/tmp/pb-<site>-sync.log`. Test the pass under a cron-like env
   first: `env -i HOME=$HOME PATH=/usr/bin:/bin <command>`, with the login window open AND closed.
9. **Record** in the tool's README: terms verdict, ports, paths, caps, repair steps; and a memory entry.

## Repair loop (the site changed)

The runner stops with `option_missing`, `value_unreadable`, `timeout` or `page_not_loaded`, and the
alert names it. A Claude session then: opens `login.sh`, runs `explore.cjs` on the failing step only,
updates that selector or wait, adds a test for it, runs one watched live job, commits. Never "retry
until it works".

## Gotchas (all hit on Zeely, 2026-12-06)

- **Cookies vanish under cron.** Chrome encrypts cookies with the desktop keyring (`os_crypt: portal`);
  cron has none, so they are dropped and the site looks logged out. Always `--password-store=basic`,
  from the first login (a profile made without it needs a fresh profile and a new login).
- **Stale profile lock.** A killed Chrome or a power cut leaves `SingletonLock -> <host>-<pid>`; every
  later start says busy. `site-lib` clears it only when that pid is dead on this host, and closes its
  own Chrome politely (`Browser.close`) so it removes its lock.
- **Prices re-render late.** Read with `settled()` before comparing to the cap (Zeely showed 30, then 12).
- **Our own popovers are dialogs.** Sliders and pickers use `role=dialog`; Escape may not close them.
  Allow-list them, close them explicitly, check the button label shows the new value.
- **Duplicate names.** The same accessible name twice (mode tab "Image" and filter tab "Image") breaks
  `getByRole` strict mode: use the test id.
- **New results by new ids,** never "the first image": diff the result-tile ids before/after.
- **Thumbnails are resized.** Map CDN URLs to the original (`/cdn-cgi/image/<opts>/<path>` and
  `/cdn-cgi/media/<opts>/<absolute-url>` on Cloudflare); a video tile's poster image is not the video.
- **Exploration timeouts short.** Long waits hide a dialog the owner can see; use `timeout 40` on
  explore commands and short polling. Never `pkill -f <pattern>` from a shell whose own command line
  contains the pattern (it kills itself).
- **cron PATH has no nvm node.** Resolve node explicitly (`ZEELY_NODE`, `which node`, newest `~/.nvm`).

## Worked example: Zeely (pb-paperclip, 2026-12-06)

`scripts/zeely/zeely.cjs` (runner), `scripts/zeely_sync.py` (queue from Paperclip "Zeely:" issues, caps,
ledger in `~/.local/share/pb-zeely`, alerts, keep-alive), `org/zeely/` (config, README with the terms
verdict, agent skill `zeely_brief`), `scripts/zeely/login.sh`, `tests/zeely.test.sh`. First live job:
PBM-1866, brief to attached image in 31 s for 2 credits.
