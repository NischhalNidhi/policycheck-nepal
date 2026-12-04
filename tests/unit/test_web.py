"""T01 (app level), T18: secret links, T19: escaping in the report template."""
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import config
from app import main as web
from app.db import Scan, init_db, session


@pytest.fixture(scope="module")
def client():
    init_db()
    with TestClient(web.app) as c:
        yield c


def _post(client, url):
    home = client.get("/")
    csrf = re.search(r'name="csrf" value="([^"]+)"', home.text).group(1)
    return client.post("/scan", data={"url": url, "csrf": csrf}, follow_redirects=False)


def _status_of(resp):
    token = resp.headers["location"].rsplit("/", 1)[1]
    with session() as s:
        return s.get(Scan, token)


def test_T01_private_address_marked_blocked_before_any_scan(client, monkeypatch):
    monkeypatch.setattr(config, "ALLOW_REAL_SITES", True)
    scan = _status_of(_post(client, "http://192.168.1.1"))
    assert scan.status == "blocked" and scan.step == "stopped"
    page = client.get(f"/scan/{scan.id}")
    assert "This address was refused" in page.text


def test_real_site_refused_in_demo_mode(client):
    scan = _status_of(_post(client, "http://192.168.1.1"))
    assert scan.status == "blocked"                       # the guard check comes first
    scan = _status_of(_post(client, "93.184.216.34"))
    assert scan.status == "refused_demo"


def test_form_without_csrf_is_rejected(client):
    r = client.post("/scan", data={"url": "early-tracker.test", "csrf": "wrong"})
    assert r.status_code == 400


def test_T18_wrong_or_guessed_link_code_is_not_found(client):
    assert client.get("/report/AAAAAAAAAAAAAAAAAAAAAA").status_code == 404
    assert client.get("/report/short").status_code == 404
    assert client.get("/verify/AAAAAAAAAAAAAAAAAAAAAA").status_code == 404
    scan = _status_of(_post(client, "early-tracker.test"))
    assert len(scan.id) == 22                              # 128-bit secret code
    assert client.get(f"/evidence/{scan.id}/..%2Fpolicycheck.db").status_code == 404


def test_T19_script_in_quote_is_shown_as_text(client):
    tpl = web.templates.get_template("report.html")
    f = {"rule": "R2", "rule_title": "t", "status_label": "Consistent", "status_class": "ok", "title": "t", "detail": "d",
         "fix": None, "quote": "<script>alert(1)</script>", "policy_url": "http://x.test/p", "requests": [], "fields": [],
         "screenshots": [], "legal": []}
    r = {"url": "http://x.test/", "scan_id": "x", "created_text": "now", "location": "here", "headline": "<b>h</b>",
         "verify_url": "/verify/x", "counts": {"problems": 0, "unclear": 0, "ok": 1, "not_observable": 0}, "policy": None,
         "groups": [{"title": "g", "intro": "i", "findings": [f]}]}
    html = tpl.render(r=r)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "<script>alert" not in html
    assert "<b>h</b>" not in html


def test_security_headers(client):
    h = client.get("/").headers
    assert "script-src 'none'" in h["content-security-policy"] and h["x-frame-options"] == "DENY"


def test_review_fix_bad_ports_and_https_test_sites(client):
    for bad in ("http://example.com:abc", "http://example.com:99999", "http://[::1"):
        assert _post(client, bad).status_code == 400
    assert _status_of(_post(client, "https://honest-shop.test")).status == "blocked"
    assert _status_of(_post(client, "internal-host.corp")).status == "refused_demo"   # no lookup in demo mode


def test_live_limits_and_public_demo_links(client, monkeypatch):
    monkeypatch.setattr(config, "DEMO_DOMAIN", "example.test")
    assert "https://pc-thamel-threads.example.test/" in client.get("/").text
    monkeypatch.setattr(config, "SCANS_PER_HOUR", 2)
    web._recent.clear(); web._inflight.clear()
    monkeypatch.setattr(web, "client_ip", lambda request: "203.0.113.9")
    monkeypatch.setattr(web, "MAX_INFLIGHT_PER_VISITOR", 99)
    first = [_post(client, "early-tracker.test").status_code for _ in range(2)]
    third = _post(client, "early-tracker.test")
    assert first == [303, 303] and third.status_code == 429 and "Too many scans" in third.text
    web._recent.clear()
    monkeypatch.setattr(config, "MAX_WAITING", 0)
    busy = _post(client, "early-tracker.test")
    assert busy.status_code == 503 and "busy" in busy.text


def test_ipv6_visitors_grouped_by_network():
    class R:
        def __init__(self, ip): self.headers, self.client = {"cf-connecting-ip": ip}, None
    assert web.client_ip(R("2001:db8:1:2::5")) == web.client_ip(R("2001:db8:1:2:ffff::9"))
    assert web.client_ip(R("203.0.113.7")) == "203.0.113.7"
