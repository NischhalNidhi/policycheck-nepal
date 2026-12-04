"""T05-T10, T16, T17, T20, T22-T24: the whole path from address to sealed report, on the planted sites."""
import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import config, report, worker
from app.db import Cookie, Finding, RequestRow, Scan, Visit, session
from tests.end_to_end.conftest import GUARD_LOG, new_scan

ANSWER_SHEET = {   # R1, R2, R3, R5 - written before any code existed (see the build plan)
    "honest-shop.test": ["CONSISTENT", "CONSISTENT", "CONSISTENT", "CONSISTENT"],
    "early-tracker.test": ["CONSISTENT", "CONSISTENT", "POTENTIAL MISMATCH", "CONSISTENT"],
    "quiet-phone.test": ["CONSISTENT", "UNDISCLOSED", "NOT FOUND", "POTENTIAL MISMATCH"],
    "no-policy.test": ["NOT FOUND", "UNDISCLOSED", "UNCLEAR", "UNDISCLOSED"],
    "nepali-pasal.test": ["CONSISTENT", "CONSISTENT", "CONSISTENT", "UNDISCLOSED"],
}


# Realistic sites (written before the pages existed). See the README for the fault each one carries.
REALISTIC_SHEET = {
    "thamel-threads.test": ["CONSISTENT", "UNDISCLOSED", "POTENTIAL MISMATCH", "UNDISCLOSED"],
    "momo-ghar.test": ["POTENTIAL MISMATCH", "CONSISTENT", "UNCLEAR", "CONSISTENT"],
    "sagarmatha-khabar.test": ["CONSISTENT", "CONSISTENT", "NOT FOUND", "POTENTIAL MISMATCH"],
    "himal-health.test": ["UNCLEAR", "UNCLEAR", "CONSISTENT", "UNCLEAR"],
    "pokhara-treks.test": ["CONSISTENT", "CONSISTENT", "CONSISTENT", "CONSISTENT"],
}


def findings(sid):
    with session() as s:
        return {f.rule: f for f in s.exec(select(Finding).where(Finding.scan_id == sid)).all()}


def visits(sid):
    with session() as s:
        return {v.mode: v for v in s.exec(select(Visit).where(Visit.scan_id == sid)).all()}


def test_T16_answer_sheet_all_20_cells_and_nothing_left_this_laptop(scans):
    got = {}
    for host in ANSWER_SHEET:
        assert scans[host]["status"] == "done", host
        f = findings(scans[host]["id"])
        got[host] = [f[r].status for r in ("R1", "R2", "R3", "R5")]
    assert got == ANSWER_SHEET
    allowed = [json.loads(line) for line in GUARD_LOG.read_text().splitlines() if '"allowed": true' in line]
    assert allowed and all(e["ip"] == "127.0.0.1" for e in allowed)      # works with the internet switched off


def test_realistic_sites_answer_sheet(scans):
    got = {}
    for host in REALISTIC_SHEET:
        assert scans[host]["status"] == "done", host
        f = findings(scans[host]["id"])
        got[host] = [f[r].status for r in ("R1", "R2", "R3", "R5")]
    assert got == REALISTIC_SHEET
    thamel = findings(scans["thamel-threads.test"]["id"])
    assert "date of birth" in thamel["R2"].title and "Meta" in thamel["R5"].title and "Google" not in thamel["R5"].title
    assert "checkout" in findings(scans["momo-ghar.test"]["id"])["R1"].detail
    with session() as s:     # the long policies' retention promises are listed as "a browser cannot check this"
        for host in ("thamel-threads.test", "momo-ghar.test", "sagarmatha-khabar.test", "pokhara-treks.test"):
            assert s.exec(select(Finding).where(Finding.scan_id == scans[host]["id"], Finding.rule == "NO")).first(), host


def test_T05_do_not_scan_file_stops_the_scan(scans):
    assert scans["robots-block.test"]["status"] == "refused_robots"
    assert visits(scans["robots-block.test"]["id"]) == {}


def test_T06_each_visit_starts_with_an_empty_profile(scans):
    sid = scans["honest-shop.test"]["id"]
    v = visits(sid)
    with session() as s:
        names = {m: {c.name for c in s.exec(select(Cookie).where(Cookie.visit_id == v[m].id))} for m in v}
    assert "accepted_analytics" in names["accept"]
    assert "accepted_analytics" not in names["reject"] and "rejected" in names["reject"]


def test_T07_request_before_any_click_is_marked(scans):
    sid = scans["early-tracker.test"]["id"]
    with session() as s:
        rows = s.exec(select(RequestRow).where(RequestRow.visit_id == visits(sid)["none"].id,
                                               RequestRow.entity == "Google Analytics")).all()
    assert rows and all(r.before_choice for r in rows)


def test_T08_cookie_values_are_never_stored(scans):
    with session() as s:
        assert s.exec(select(Cookie).where(Cookie.name == "sid")).first() is not None   # the cookie was seen...
    secret = b"PLANTED-COOKIE-VALUE-7731"
    stored = [config.DB_PATH, config.DB_PATH.with_name(config.DB_PATH.name + "-wal")]
    stored += list(config.SCANS_DIR.glob("*/observations.json"))
    assert all(secret not in p.read_bytes() for p in stored if p.exists())           # ...but never its value


def test_T09_banner_whose_buttons_do_nothing_is_unclear(scans):
    sid = scans["no-policy.test"]["id"]
    v = visits(sid)
    assert v["accept"].click_confirmed is False and v["reject"].click_confirmed is False
    assert findings(sid)["R3"].status == "UNCLEAR"


def test_T10_nepali_buttons_found_and_clicked(scans):
    v = visits(scans["nepali-pasal.test"]["id"])
    assert v["accept"].button_text == "स्वीकार" and v["accept"].click_confirmed is True
    assert v["reject"].button_text == "अस्वीकार" and v["reject"].click_confirmed is True


def test_T22_promise_a_browser_cannot_check_is_listed_as_not_observable(scans):
    sid = scans["honest-shop.test"]["id"]
    assert findings(sid)["NO"].status == "NOT OBSERVABLE"
    with session() as s:
        r = report.build_report(s.get(Scan, sid))
    group = next(g for g in r["groups"] if g["title"] == "What a browser cannot see")
    assert "2 years" in group["findings"][0]["quote"]


def test_T23_reports_have_a_headline_fixes_and_never_judge_the_law(scans):
    from app import main as web
    with TestClient(web.app) as client:
        for host in ANSWER_SHEET:
            sid = scans[host]["id"]
            html = client.get(f"/report/{sid}").text
            assert 'class="report-headline">' in html and "</h1>" in html
            low = html.lower()
            assert "illegal" not in low and "breach" not in low
            for f in findings(sid).values():
                if f.status in ("POTENTIAL MISMATCH", "UNDISCLOSED", "NOT FOUND"):
                    assert f.fix, (host, f.rule)
    with session() as s:
        early = report.build_report(s.get(Scan, scans["early-tracker.test"]["id"]))
    assert early["headline"].startswith("This site loads 1 tracking service before you choose anything")


def test_T24_corrected_site_changes_the_finding(scans):
    assert findings(scans["early-tracker.test"]["id"])["R3"].status == "POTENTIAL MISMATCH"
    assert findings(scans["early-tracker-fixed.test"]["id"])["R3"].status == "CONSISTENT"


def test_T17_evidence_seal_breaks_when_one_byte_changes(scans):
    sid = scans["quiet-phone.test"]["id"]
    with session() as s:
        scan = s.get(Scan, sid)
    assert report.build_verify(scan)["ok"] is True
    shot = config.SCANS_DIR / sid / "visit_a_before.png"
    original = shot.read_bytes()
    try:
        shot.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        v = report.build_verify(scan)
        assert v["ok"] is False and v["signature_ok"] is True
        assert [r["name"] for r in v["rows"] if not r["ok"]] == ["file:visit_a_before.png"]
    finally:
        shot.write_bytes(original)
    assert report.build_verify(scan)["ok"] is True


def test_T20_report_in_under_5_minutes_and_endless_page_is_stopped(scans):
    assert scans["early-tracker.test"]["seconds"] < 300
    sid = new_scan("http://endless.test/")
    import time
    t = time.time()
    assert worker.process(sid, hard_limit=12) == "timed_out"      # the real limit is 300 s; shortened for the test
    assert time.time() - t < 40
    with session() as s:
        assert "limit" in s.get(Scan, sid).error
