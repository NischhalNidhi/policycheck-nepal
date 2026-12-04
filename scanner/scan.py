"""The scanner: the only program that opens the target site.

It is handed a job file (address, output folder, guard address) and nothing else: no database,
no keys. All browser traffic goes through the guard proxy. It writes observations.json and
screenshots into the output folder, then exits.

Run:  python -m scanner.scan --job path/to/job.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
import urllib.robotparser
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

from scanner.forms import FIELDS_JS, classify_field
from scanner.policy_links import PRIVACY_LINK_RE, find_policy_links, guess_urls, same_site

UA_TOKEN = "PolicyCheckNepal"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Safari/537.36 PolicyCheckNepal/0.1 (student research tool)")
PAGE_TIMEOUT_MS = 15_000
SETTLE_MS = 1_500
MAX_EXTRA_PAGES = 5

# Order matters: reject is checked first, because the Nepali "अस्वीकार" (reject) contains "स्वीकार" (accept).
REJECT_RE = re.compile(r"reject|decline|deny|refuse|disagree|only necessary|necessary only|अस्वीकार|अस्वीकृत|असहमत", re.I)
ACCEPT_RE = re.compile(r"accept|agree|allow|got it|^\s*ok\s*$|i understand|स्वीकार|सहमत", re.I)

BANNER_JS = r"""
() => {
  const sels = ['#onetrust-banner-sdk', '#CybotCookiebotDialog', '.cc-window', '[id*="cookie" i]', '[class*="cookie" i]',
                '[id*="consent" i]', '[class*="consent" i]', '[id*="gdpr" i]', '[class*="gdpr" i]',
                '[role="dialog"]', '[aria-modal="true"]', '[role="alertdialog"]'];
  const words = /cookie|consent|कुकी|सहमति/i;
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
                      return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0'; };
  for (const sel of sels) {
    for (const el of document.querySelectorAll(sel)) {
      if (el.tagName === 'BODY' || el.tagName === 'HTML') continue;
      if (vis(el) && words.test(el.innerText || '') && el.querySelector('button, a, [role="button"], input[type="button"], input[type="submit"]')) {
        el.setAttribute('data-pc-banner', '1');
        return {state: 'found', method: 'selector ' + sel};
      }
    }
  }
  const text = document.body ? document.body.innerText : '';
  return {state: words.test(text) ? 'unclear' : 'none', method: words.test(text) ? 'consent wording without a banner we recognise' : 'no consent wording on the page'};
}
"""

BANNER_VISIBLE_JS = r"""
() => { const el = document.querySelector('[data-pc-banner="1"]'); if (!el || !el.isConnected) return false;
        const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0'; }
"""

ANCHORS_JS = r"""
() => Array.from(document.querySelectorAll('a[href]')).slice(0, 400).map(a => ({
  text: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 200),
  href: a.href, in_footer: !!a.closest('footer')}))
"""


def step(name: str) -> None:
    print(f"STEP {name}", flush=True)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class WebOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to http and https. urllib would otherwise follow ftp:// around the guard."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme not in ("http", "https"):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_robots(url: str, proxy: str) -> str:
    """Returns 'allowed', 'disallowed' or 'blocked' (the guard refused the address)."""
    parts = urlsplit(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.ProxyHandler({"http": proxy, "https": proxy}), urllib.request.HTTPHandler(),
                    urllib.request.HTTPSHandler(), WebOnlyRedirects(), urllib.request.HTTPErrorProcessor(),
                    urllib.request.HTTPDefaultErrorHandler()):
        opener.add_handler(handler)
    req = urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(req, timeout=10) as resp:
            body = resp.read(512 * 1024).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.headers.get("X-PolicyCheck-Guard") == "blocked":
            return "blocked"
        return "allowed"                      # no robots.txt (404 etc.) means no restriction
    except urllib.error.URLError as e:
        if "403" in str(e.reason):            # the guard refused the https tunnel
            return "blocked"
        return "allowed"
    except Exception:
        return "allowed"
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(body.splitlines())
    return "allowed" if parser.can_fetch(UA_TOKEN, url) else "disallowed"


class Visit:
    """One fresh browser profile, one consent choice: none, accept or reject."""

    def __init__(self, browser, mode: str, out: Path):
        self.mode = mode
        self.out = out
        self.letter = {"none": "a", "accept": "b", "reject": "c"}[mode]
        self.ctx = browser.new_context(user_agent=USER_AGENT, viewport={"width": 1280, "height": 800},
                                       accept_downloads=False, service_workers="block", locale="en-US")
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(PAGE_TIMEOUT_MS)
        self.start = time.monotonic()
        self.choice_t: float | None = None
        self.requests: list[dict] = []
        self.errors: list[str] = []
        self.page.on("request", self._on_request)

    def _on_request(self, req) -> None:
        if len(self.requests) >= 2000:          # a hostile page can fire endless requests
            return
        try:
            page_url = req.frame.url if req.frame else ""
        except Exception:
            page_url = ""
        self.requests.append({"url": req.url[:2000], "method": req.method, "type": req.resource_type,
                              "page_url": page_url[:2000], "t": time.monotonic() - self.start})

    def goto(self, url: str) -> int | None:
        try:
            resp = self.page.goto(url, wait_until="load", timeout=PAGE_TIMEOUT_MS)
            self.page.wait_for_timeout(SETTLE_MS)
            if resp is not None and resp.headers.get("x-policycheck-guard") == "blocked":
                return -1
            return resp.status if resp else None
        except PWError as e:
            msg = str(e).splitlines()[0][:200]
            self.errors.append(f"{url}: {msg}")
            if "ERR_TUNNEL_CONNECTION_FAILED" in msg:
                return -1
            if "Download is starting" in msg:
                return -2                         # a file such as a PDF, not a web page
            if "ERR_ABORTED" in msg and self._is_file(url):
                return -2                         # the headless browser aborts PDFs instead of downloading them
            return None

    def _is_file(self, url: str) -> bool:
        """Ask the server (through the same guard) what the address holds."""
        try:
            resp = self.ctx.request.head(url, timeout=PAGE_TIMEOUT_MS, max_redirects=5)
            ctype = (resp.headers.get("content-type") or "").lower()
            if resp.ok and ctype:
                return not ctype.startswith(("text/html", "application/xhtml"))
        except PWError:
            pass
        return urlsplit(url).path.lower().endswith((".pdf", ".doc", ".docx", ".odt", ".rtf"))

    def shot(self, name: str) -> dict:
        path = self.out / f"visit_{self.letter}_{name}.png"
        try:
            self.page.screenshot(path=str(path), timeout=PAGE_TIMEOUT_MS)
            return {"file": path.name, "sha256": sha256_file(path)}
        except PWError as e:
            self.errors.append(f"screenshot: {str(e).splitlines()[0][:200]}")
            return {"file": None, "sha256": None}

    def detect_banner(self) -> dict:
        try:
            return self.page.evaluate(BANNER_JS)
        except PWError:
            return {"state": "unclear", "method": "page could not be inspected"}

    def click_choice(self, want: str) -> dict:
        """Click Accept or Reject inside the banner, then confirm the click really changed the page."""
        result = {"button_text": None, "click_confirmed": False}
        buttons = self.page.locator('[data-pc-banner="1"]').locator(
            'button, a, [role="button"], input[type="button"], input[type="submit"]')
        target = None
        for i in range(min(buttons.count(), 20)):
            b = buttons.nth(i)
            try:
                text = (b.inner_text(timeout=2000) or b.get_attribute("value") or "").strip()
            except PWError:
                continue
            is_reject = bool(REJECT_RE.search(text))
            is_accept = bool(ACCEPT_RE.search(text)) and not is_reject
            if (want == "reject" and is_reject) or (want == "accept" and is_accept):
                target, result["button_text"] = b, text[:80]
                break
        if target is None:
            return result
        before = self.out / f"visit_{self.letter}_before.png"
        self.choice_t = time.monotonic() - self.start
        try:
            target.click(timeout=3000)
        except PWError as e:
            self.errors.append(f"click: {str(e).splitlines()[0][:200]}")
            return result
        self.page.wait_for_timeout(1200)
        after = self.shot("after")
        try:
            still_visible = self.page.evaluate(BANNER_VISIBLE_JS)
        except PWError:                        # the button navigated; check the new page
            try:
                self.page.wait_for_load_state("load", timeout=PAGE_TIMEOUT_MS)
                still_visible = self.page.evaluate(BANNER_VISIBLE_JS)
            except PWError:
                still_visible = True
        changed = after["sha256"] is not None and before.exists() and after["sha256"] != sha256_file(before)
        result["click_confirmed"] = (not still_visible) and changed
        result["screenshot_after"] = after
        return result

    def cookies(self) -> list[dict]:
        # Names and domains only. Cookie values are never written anywhere.
        return [{"name": c["name"], "domain": c["domain"], "expires": c.get("expires", -1)}
                for c in self.ctx.cookies()]

    def finish(self) -> dict:
        reqs = []
        for r in self.requests:
            before_choice = self.choice_confirmed is not True or self.choice_t is None or r["t"] < self.choice_t
            reqs.append({**{k: v for k, v in r.items() if k != "t"}, "t_ms": int(r["t"] * 1000),
                         "before_choice": before_choice})
        cookies = self.cookies()
        self.ctx.close()
        return {"requests": reqs, "cookies": cookies, "errors": self.errors}

    choice_confirmed: bool | None = None


def page_facts(visit: Visit, base_url: str) -> dict:
    try:
        anchors = visit.page.evaluate(ANCHORS_JS)
        raw_fields = visit.page.evaluate(FIELDS_JS)
    except PWError:
        anchors, raw_fields = [], []
    fields = []
    for f in raw_fields:
        kind = classify_field(f)
        if kind:
            fields.append({"kind": kind, "label": f.get("label") or f.get("name") or f.get("placeholder") or "",
                           "selector": f.get("selector", "")})
    return {"page_url": visit.page.url, "anchors": anchors, "fields": fields,
            "has_policy_link": bool(find_policy_links(anchors, base_url))}


def fetch_policy(browser, out: Path, url: str, anchors: list[dict]) -> dict | None:
    candidates = find_policy_links(anchors, url)
    found_via = "link"
    if not candidates:
        candidates, found_via = guess_urls(url), "guessed address"
    reader = Visit(browser, "none", out)
    try:
        for cand in candidates[:5]:
            code = reader.goto(cand)
            if code == -2:                                   # a PDF or other file: found, but not readable here
                return {"url": cand, "found_via": found_via, "html": "", "status": 200, "file": True}
            if code is None or code == -1 or code >= 400:
                continue
            try:
                html = reader.page.content()
                text = reader.page.locator("body").first.inner_text(timeout=5000)
            except PWError:
                continue
            if found_via == "guessed address" and not re.search(r"privacy|गोपनीयता|personal (data|information)", text, re.I):
                continue
            return {"url": reader.page.url, "found_via": found_via, "html": html[:1_000_000], "status": code}
        return None
    finally:
        reader.ctx.close()


def run(job: dict) -> dict:
    url, out, proxy = job["url"], Path(job["out"]), job["proxy"]
    out.mkdir(parents=True, exist_ok=True)
    obs = {"target": url, "started": time.time(), "visits": [], "pages": [], "policy": None, "errors": []}

    step("robots")
    robots = check_robots(url, proxy)
    obs["robots"] = robots
    if robots != "allowed":
        obs["refused"] = "robots" if robots == "disallowed" else "blocked"
        return obs

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            proxy={"server": proxy, "bypass": "<-loopback>"},   # "<-loopback>" stops Chrome skipping the guard for local addresses
            args=["--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                  "--webrtc-ip-handling-policy=disable_non_proxied_udp",
                  "--disable-quic", "--no-pings", "--disable-sync",
                  "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",   # no name lookups outside the guard
                  "--disable-features=HttpsUpgrades,HttpsFirstBalancedModeAutoEnable,WebRtcAllowInputVolumeAdjustment"],
        )
        try:
            # Visit A: no click. Also find the policy and the pages that collect data.
            step("visit_a")
            a = Visit(browser, "none", out)
            status = a.goto(url)
            if status == -1:
                obs["refused"] = "blocked"
                a.finish()
                return obs
            if status is None or status == -2:
                obs["fatal"] = "The site could not be opened: " + (a.errors[-1] if a.errors else "no response")
                a.finish()
                return obs
            banner_a = a.detect_banner()
            shot_a = a.shot("before")
            home = page_facts(a, url)
            obs["pages"].append({k: v for k, v in home.items() if k != "anchors"})
            internal = []
            for anchor in home["anchors"]:
                href = (anchor.get("href") or "").split("#", 1)[0]
                if (href.startswith("http") and same_site(href, url) and href.rstrip("/") != url.rstrip("/")
                        and not PRIVACY_LINK_RE.search(href + " " + (anchor.get("text") or ""))
                        and href not in internal):
                    internal.append(href)
            for extra in internal[:MAX_EXTRA_PAGES]:
                if a.goto(extra) not in (None, -1):
                    facts = page_facts(a, url)
                    obs["pages"].append({k: v for k, v in facts.items() if k != "anchors"})

            a.choice_confirmed = None
            visit_a = a.finish()
            obs["visits"].append({"mode": "none", "banner_state": banner_a["state"], "banner_method": banner_a["method"],
                                  "button_text": None, "click_confirmed": None, "screenshot_before": shot_a,
                                  "screenshot_after": None, **visit_a})

            # The policy is read in its own fresh profile, and its traffic is thrown away, so a policy
            # hosted by another company never adds requests to Visit A.
            step("policy")
            obs["policy"] = fetch_policy(browser, out, url, home["anchors"])

            # Visits B and C: fresh profiles, click Accept / Reject, then reload to see what the choice changed.
            for mode in ("accept", "reject"):
                step("visit_b" if mode == "accept" else "visit_c")
                v = Visit(browser, mode, out)
                v.goto(url)
                banner = v.detect_banner()
                shot = v.shot("before")
                click = {"button_text": None, "click_confirmed": None, "screenshot_after": None}
                if banner["state"] == "found":
                    click = v.click_choice(mode)
                    v.choice_confirmed = click["click_confirmed"]
                    if click["click_confirmed"]:
                        v.goto(url)
                obs["visits"].append({"mode": mode, "banner_state": banner["state"], "banner_method": banner["method"],
                                      "button_text": click.get("button_text"), "click_confirmed": click.get("click_confirmed"),
                                      "screenshot_before": shot, "screenshot_after": click.get("screenshot_after"),
                                      **v.finish()})
        finally:
            browser.close()
    obs["finished"] = time.time()
    return obs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", required=True, type=Path)
    args = parser.parse_args()
    job = json.loads(args.job.read_text(encoding="utf-8"))
    try:
        obs = run(job)
    except Exception as e:                                   # report the failure instead of crashing silently
        obs = {"target": job.get("url"), "fatal": f"{type(e).__name__}: {str(e).splitlines()[0][:300] if str(e) else ''}"}
    out = Path(job["out"]) / "observations.json"
    out.write_text(json.dumps(obs, ensure_ascii=False), encoding="utf-8")
    step("scanner_done")
    sys.exit(0)


if __name__ == "__main__":
    main()
