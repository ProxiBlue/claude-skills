#!/usr/bin/env bash
# site-runner kit self-test: drives tests/fixture.html in a throwaway headless Chrome profile.
# Needs Chrome/Chromium and playwright-core (see site-lib.cjs loadPlaywright). No real site, no login.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KIT="$DIR/kit"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ok   $1"; }
fail() { FAIL=$((FAIL+1)); echo "  FAIL $1${2:+ :: $2}"; }
check() { local n="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$n"; else fail "$n"; fi; }

TMP="$(mktemp -d)"; SRV=""
cleanup() { [ -n "$SRV" ] && kill "$SRV" 2>/dev/null; pkill -f -- "--user-data-dir=$TMP/profile" 2>/dev/null; rm -rf "$TMP"; }
trap cleanup EXIT
cp "$DIR/tests/fixture.html" "$TMP/index.html"
python3 -c "
import struct,zlib
raw=b'\x00\xff\x00\x00'
def ch(t,d): return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
open('$TMP/pixel.png','wb').write(b'\x89PNG\r\n\x1a\n'+ch(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+ch(b'IDAT',zlib.compress(raw))+ch(b'IEND',b''))"
WEB=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
CDP=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
(cd "$TMP" && exec python3 -m http.server "$WEB" --bind 127.0.0.1 >/dev/null 2>&1) & SRV=$!
for i in $(seq 1 20); do curl -sf "http://127.0.0.1:$WEB/" >/dev/null && break; sleep 0.2; done
export SITE_CDP_PORT=$CDP SITE_PROFILE="$TMP/profile" SITE_MATCH="127.0.0.1:$WEB"
mkdir -p "$SITE_PROFILE"

out="$(cd "$KIT" && WEB=$WEB TMP=$TMP timeout 120 node - <<'JS'
const lib = require("./site-lib.cjs");
const t = (name, cond) => console.log((cond ? "ok" : "FAIL") + "\t" + name);
(async () => {
  const conn = await lib.connect();
  t("connect starts a headless copy when nothing is on the port", conn.started === true);
  try {
    const url = `http://127.0.0.1:${process.env.WEB}/`;
    const page = await lib.sitePage(conn.browser, { match: `127.0.0.1:${process.env.WEB}`, url, ready: '[data-testid="workspace-root"]',
      loggedOut: async p => p.url().includes("/login") });
    t("sitePage waits for the ready hook", (await page.title()) === "Fixture App");
    t("firstNumber reads 1,234 from the banner", lib.firstNumber(await page.getByRole("banner").innerText()) === 1234);
    t("firstNumber: none -> null", lib.firstNumber("no digits here") === null);

    await lib.pick(page, "model-select", "model-select-option-B");
    t("pick clicks the option and the menu closes", (await page.getByTestId("model-select").innerText()) === "AI model B"
      && !(await page.getByTestId("model-select-menu").isVisible()));
    const price = await lib.settled(async () => lib.firstNumber(await page.getByTestId("submit").innerText()), { what: "price" });
    t("settled waits for the late price (8, not 2)", price === 8);
    let code = "";
    try { await lib.pick(page, "model-select", "model-select-option-Z"); } catch (e) { code = e.code; }
    t("pick: missing option -> option_missing", code === "option_missing");
    t("pick: menu closed again after a missing option", !(await page.getByTestId("model-select-menu").isVisible()));

    await page.getByTestId("duration").click();
    let threw = false;
    try { await lib.assertNoDialog(page, { allow: ['[data-testid="duration-slider"]'] }); } catch { threw = true; }
    t("assertNoDialog: our own popover is allowed", threw === false);
    code = "";
    try { await lib.assertNoDialog(page); } catch (e) { code = e.code; }
    t("assertNoDialog: same popover without allow -> stop", code === "unexpected_dialog");
    await page.keyboard.press("Escape");

    await page.getByTestId("show-terms").click();
    code = ""; let detail = "";
    try { await lib.assertNoDialog(page, { allow: ['[data-testid="duration-slider"]'] }); } catch (e) { code = e.code; detail = e.detail; }
    t("assertNoDialog: foreign terms dialog -> unexpected_dialog", code === "unexpected_dialog" && /Accept our new terms/.test(detail));
    t("assertNoDialog never clicks Accept (dialog still open)", await page.locator("#terms").isVisible());
    await page.evaluate(() => { document.getElementById("terms").hidden = true; });

    const known = new Set(await lib.newIds(page, "result-", new Set()));
    await page.getByTestId("submit").click();
    let fresh = [];
    for (let i = 0; i < 20 && !fresh.length; i++) { await lib.sleep(300); fresh = await lib.newIds(page, "result-", known); }
    t("newIds finds the late result by its new id", fresh.length === 1 && fresh[0] === "result-1");
    const bal = await lib.settled(async () => lib.firstNumber(await page.getByRole("banner").innerText()), { what: "balance", reads: 2 });
    t("balance after the action", bal === 1232);
    const f = await lib.download(`${url}pixel.png`, process.env.TMP, "out");
    t("download keeps the type and bytes", f.contentType === "image/png" && f.file.endsWith("out.png") && f.bytes > 50);
    code = "";
    try { await lib.download(`${url}missing.png`, process.env.TMP, "x"); } catch (e) { code = e.code; }
    t("download: 404 -> download_failed", code === "download_failed");
    code = "";
    try { await lib.settled(async () => Math.random(), { maxMs: 1200, intervalMs: 200 }); } catch (e) { code = e.code; }
    t("settled: never stable -> value_unreadable", code === "value_unreadable");
  } finally { await conn.close(); }
  let up = true;
  try { const r = await fetch(`http://127.0.0.1:${process.env.SITE_CDP_PORT}/json/version`); up = r.ok; } catch { up = false; }
  t("close() kills the headless Chrome it started", up === false);
})().catch(e => { console.log("FAIL\tunexpected error: " + e.message); });
JS
)"
while IFS=$'\t' read -r r name; do [ -z "$r" ] && continue; [ "$r" = ok ] && ok "$name" || fail "$name"; done <<<"$out"

# explore.cjs against the same fixture (starts its own headless copy, then closes it)
check "headless Chrome left no profile lock behind" bash -c '! [ -L "$1/SingletonLock" ]' _ "$SITE_PROFILE"
export SITE_URL="http://127.0.0.1:$WEB/"
ex="$(cd "$KIT" && timeout 60 node explore.cjs goto "http://127.0.0.1:$WEB/" 2>&1)"
check "explore goto: prints URL and snapshot" grep -q "TITLE Fixture App" <<<"$ex"
ex="$(cd "$KIT" && timeout 60 node explore.cjs testids model 2>&1)"
check "explore testids: lists stable hooks (filtered)" bash -c 'grep -q "^model-select  <button>" <<<"$1" && ! grep -q "^submit" <<<"$1"' _ "$ex"
ex="$(cd "$KIT" && timeout 60 node explore.cjs menu model-select 2>&1)"
check "explore menu: lists option test ids" bash -c 'grep -q "model-select-option-B" <<<"$1" && grep -q "role=menu" <<<"$1"' _ "$ex"

# Profile locks: a live Chrome (this host, pid alive) or another machine's lock is never fought over;
# a dead pid on this host (killed Chrome, power cut) is cleared.
HOST="$(hostname)"
try_connect() { (cd "$KIT" && SITE_PROFILE="$1" timeout 40 node -e 'const l=require("./site-lib.cjs"); l.connect().then(async c=>{console.log("connected"); await c.close();}).catch(e=>console.log(e.code))' 2>&1); }
mkdir -p "$TMP/live" "$TMP/foreign" "$TMP/stale"
sleep 300 & LIVE=$!
ln -s "$HOST-$LIVE" "$TMP/live/SingletonLock"
ln -s "otherhost-1234" "$TMP/foreign/SingletonLock"
DEAD=$(bash -c 'echo $$'); ln -s "$HOST-$DEAD" "$TMP/stale/SingletonLock"; ln -s "x" "$TMP/stale/SingletonCookie"
check "lock: live pid on this host -> profile_busy" grep -qx "profile_busy" <<<"$(try_connect "$TMP/live")"
check "lock: other machine -> profile_busy" grep -qx "profile_busy" <<<"$(try_connect "$TMP/foreign")"
check "lock: dead pid on this host is cleared and Chrome starts" grep -qx "connected" <<<"$(try_connect "$TMP/stale")"
check "lock: stale cookie link removed too" bash -c '! [ -L "$1/SingletonCookie" ] || [ "$(readlink "$1/SingletonCookie")" != x ]' _ "$TMP/stale"
kill "$LIVE" 2>/dev/null

# runner template: CLI contract without a site
rt="$(cd "$KIT" && node runner-template.cjs 2>/dev/null)"
check "template: no command -> JSON usage error" python3 -c "import json,sys; d=json.loads(sys.argv[1]); assert d['ok'] is False and d['error']=='usage'" "$rt"
rt="$(cd "$KIT" && node runner-template.cjs run /nonexistent.json /tmp/x 2>/dev/null)"
check "template: run without --max-cost refused" python3 -c "import json,sys; d=json.loads(sys.argv[1]); assert d['error']=='usage'" "$rt"
check "template: require() does not start the CLI" bash -c "cd '$KIT' && [ -z \"\$(node -e 'require(\"./runner-template.cjs\")')\" ]"
check "login.sh: shell syntax" bash -n "$KIT/login.sh"
check "login.sh: basic password store" grep -q -- "--password-store=basic" "$KIT/login.sh"
check "site-lib: headless uses basic password store" grep -q '"--password-store=basic"' "$KIT/site-lib.cjs"
check "site-lib: debug port bound to 127.0.0.1" grep -q '"--remote-debugging-address=127.0.0.1"' "$KIT/site-lib.cjs"

echo "kit.test.sh: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
