"""T21: every screen at phone and tablet width, with the browser console watched."""
import re

import pytest
from playwright.sync_api import sync_playwright

WIDTHS = {"phone": (390, 844), "tablet": (820, 1180)}


def pages_to_check(base, scans):
    from fastapi.testclient import TestClient
    from app import main as web
    with TestClient(web.app) as client:
        home = client.get("/")
        csrf = re.search(r'name="csrf" value="([^"]+)"', home.text).group(1)
        refused = client.post("/scan", data={"url": "http://192.168.1.1", "csrf": csrf}, follow_redirects=False)
    urls = ["/", refused.headers["location"]]
    for host in ("early-tracker.test", "no-policy.test", "nepali-pasal.test", "quiet-phone.test", "honest-shop.test"):
        urls += [f"/report/{scans[host]['id']}"]
    urls += [f"/verify/{scans['early-tracker.test']['id']}"]
    return [base + u for u in urls]


def test_T21_screens_fit_phone_and_tablet_with_a_clean_console(web_app, scans):
    problems = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for label, (w, h) in WIDTHS.items():
            ctx = browser.new_context(viewport={"width": w, "height": h})
            page = ctx.new_page()
            errors = []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("requestfailed", lambda r: errors.append(f"failed: {r.url}"))
            for url in pages_to_check(web_app, scans):
                errors.clear()
                resp = page.goto(url, wait_until="load")
                if resp.status >= 400:
                    problems.append(f"{label} {url}: HTTP {resp.status}")
                overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                if overflow > 1:
                    problems.append(f"{label} {url}: {overflow}px wider than the screen")
                css_ok = page.evaluate("() => getComputedStyle(document.body).fontFamily.length > 0 && document.styleSheets.length > 0")
                if not css_ok:
                    problems.append(f"{label} {url}: stylesheet missing")
                if errors:
                    problems.append(f"{label} {url}: console: {errors[:3]}")
            ctx.close()
        browser.close()
    assert problems == []
