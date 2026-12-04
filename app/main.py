"""Web pages: home form, live status, report, evidence check."""
from __future__ import annotations

import ipaddress
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from sqlmodel import select

from app import config
from app.db import Scan, init_db, session
from app.report import build_report, build_verify
from app.worker import Worker
from guard_proxy.proxy import Guard

DEMO_SITES = [
    {"host": "honest-shop.test", "about": "English shop that does everything right."},
    {"host": "early-tracker.test", "about": "Promises consent first, loads analytics before any click."},
    {"host": "quiet-phone.test", "about": "Asks for a phone number the policy omits; says it does not share."},
    {"host": "no-policy.test", "about": "Nepali page with no policy and a banner whose buttons do nothing."},
    {"host": "nepali-pasal.test", "about": "Nepali policy and buttons; a payment service the policy never names."},
    {"host": "early-tracker-fixed.test", "about": "The corrected copy of early-tracker."},
    # Realistic sites: several pages and long policies, with faults common on real sites.
    {"host": "thamel-threads.test", "about": "Clothing store: Facebook pixel before consent, birthday field the policy omits."},
    {"host": "momo-ghar.test", "about": "Food delivery: no Reject button, checkout page with no policy link."},
    {"host": "sagarmatha-khabar.test", "about": "Nepali news site: ads with no banner, policy says nothing is shared."},
    {"host": "himal-health.test", "about": "Clinic booking: policy only as a PDF download."},
    {"host": "pokhara-treks.test", "about": "Trekking agency that does everything right, with a long policy."},
]


def demo_url(host: str) -> str:
    """Local .test name, or the public copy (https://pc-<name>.<domain>/) when PC_DEMO_DOMAIN is set."""
    return f"https://pc-{host.removesuffix('.test')}.{config.DEMO_DOMAIN}/" if config.DEMO_DOMAIN else host


def demo_sites() -> list[dict]:
    return [{**s, "url": demo_url(s["host"]), "public": bool(config.DEMO_DOMAIN)} for s in DEMO_SITES]


_recent: dict[str, list[float]] = {}      # visitor -> start times in the last hour
_inflight: dict[str, list[str]] = {}      # visitor -> scan ids that may still be waiting or running
_limit_lock = threading.Lock()
MAX_INFLIGHT_PER_VISITOR = 2


def over_limit(ip: str, now: float) -> bool:
    """At most SCANS_PER_HOUR scan requests per visitor per hour (kept in memory; resets on restart).
    Call with _limit_lock held."""
    for key in [k for k, ts in _recent.items() if not ts or now - ts[-1] >= 3600]:
        del _recent[key]
    times = [t for t in _recent.get(ip, []) if now - t < 3600]
    if len(times) >= config.SCANS_PER_HOUR:
        _recent[ip] = times
        return True
    _recent[ip] = times + [now]
    return False


def client_ip(request: Request) -> str:
    """Behind the Cloudflare tunnel every request arrives from 127.0.0.1 and Cloudflare sets the visitor's
    address (visitors cannot set it themselves). IPv6 visitors are grouped by their /64 network."""
    raw = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "unknown")
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    return str(ipaddress.ip_network(f"{addr}/64", strict=False)) if addr.version == 6 else str(addr)


STEPS = [("queued", "Waiting to start"), ("robots", "Checking the site allows scanning"),
         ("visit_a", "Visit A: opening the site with no click"), ("policy", "Finding and reading the privacy policy"),
         ("visit_b", "Visit B: clicking Accept"), ("visit_c", "Visit C: clicking Reject"),
         ("analysing", "Comparing the policy with what the browser saw"), ("done", "Report ready")]
REFUSALS = {
    "blocked": ("This address was refused",
                "It points into a private network, this computer itself, or a cloud control address, or it could not be looked up. "
                "PolicyCheck only visits public websites, so it cannot be used to reach machines it should not."),
    "refused_demo": ("Real websites are switched off",
                     "This copy runs in demo mode, so only the planted test sites (names ending in .test) can be scanned. "
                     "Real websites are switched on only after ethics approval."),
    "busy": ("The checker is busy",
             "Several scans are already waiting. Each scan runs one at a time on a small server, so please try again in a few minutes."),
    "rate_limited": ("Too many scans from your connection",
                     "To keep the small server fair for everyone, each visitor can start a few scans per hour. Please try again later."),
    "refused_robots": ("This site asked not to be scanned",
                       "Its robots.txt file (the site's do-not-scan instructions) disallows this tool, so the scan stopped "
                       "before opening any page."),
}
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")
SHOT_RE = re.compile(r"^visit_[abc]_(before|after)\.png$")

worker: Worker | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global worker
    init_db()
    if config.START_WORKER:
        worker = Worker()
        worker.start()
    yield
    if worker:
        worker.stop.set()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=str(config.ROOT / "app" / "static")), name="static")
templates = Environment(loader=FileSystemLoader(str(config.ROOT / "app" / "templates")), autoescape=True)

CSP = ("default-src 'none'; img-src 'self'; style-src 'self'; script-src 'none'; form-action 'self'; "
       "frame-ancestors 'none'; base-uri 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def render(name: str, status_code: int = 200, **ctx) -> HTMLResponse:
    return HTMLResponse(templates.get_template(name).render(**ctx), status_code=status_code)


def get_scan(token: str) -> Scan:
    if not TOKEN_RE.match(token):
        raise HTTPException(404)
    with session() as s:
        scan = s.get(Scan, token)
    if not scan or scan.expires < time.time():
        raise HTTPException(404)
    return scan


def home_page(error: str | None = None, status_code: int = 200) -> HTMLResponse:
    csrf = secrets.token_urlsafe(16)
    resp = render("home.html", status_code, csrf=csrf, demo=not config.ALLOW_REAL_SITES, demo_sites=demo_sites(), error=error)
    resp.set_cookie("pc_csrf", csrf, httponly=True, samesite="strict")
    return resp


@app.get("/", response_class=HTMLResponse)
def home():
    return home_page()


def normalise_url(raw: str) -> str | None:
    raw = (raw or "").strip()
    if not raw or len(raw) > 2000 or any(c.isspace() for c in raw):
        return None
    if "://" not in raw:
        raw = "http://" + raw
    try:
        parts = urlsplit(raw)
        parts.port                                     # raises ValueError for a bad port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        return None
    return parts._replace(fragment="").geturl()


def first_check(url: str) -> str | None:
    """Refuse before queueing. The guard proxy checks every request again during the scan."""
    parts = urlsplit(url)
    host = parts.hostname.lower()
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if host.endswith(".test") and not config.ALLOW_REAL_SITES:
        return None if (parts.scheme == "http" and port == 80) else "blocked"
    if not config.ALLOW_REAL_SITES:
        # Demo mode makes no name lookups at all. Literal private addresses still get the guard's answer.
        def no_lookup(h, p):
            raise OSError("no lookups in demo mode")
        literal = Guard(resolver=no_lookup).decide(host, port)
        return "blocked" if literal.reason == "private or local address" else "refused_demo"
    return None if Guard().decide(host, port).allowed else "blocked"


@app.post("/scan")
def start_scan(request: Request, url: str = Form(""), csrf: str = Form("")):
    cookie = request.cookies.get("pc_csrf", "")
    if not cookie or not secrets.compare_digest(cookie, csrf):
        return home_page("The form had expired. Please try again.", 400)
    clean = normalise_url(url)
    if not clean:
        return home_page("That does not look like a website address. Try something like " + ("early-tracker.test." if not config.ALLOW_REAL_SITES else "https://www.example.com."), 400)
    now = time.time()
    ip = client_ip(request)
    # Limits come first (before any name lookup), and refused requests are not stored.
    with _limit_lock:
        with session() as s:
            active = {sc.id for sc in s.exec(select(Scan).where(Scan.status.in_(("pending", "running")))).all()}
        mine = [sid for sid in _inflight.get(ip, []) if sid in active]
        if over_limit(ip, now):
            return home_page(" ".join(REFUSALS["rate_limited"]), 429)
        if len(active) >= config.MAX_WAITING or len(mine) >= MAX_INFLIGHT_PER_VISITOR:
            return home_page(" ".join(REFUSALS["busy"]), 503)
        scan = Scan(id=secrets.token_urlsafe(16), url=clean, created=now, expires=now + config.KEEP_DAYS * 86400,
                    location=config.SCAN_LOCATION, scanner_version=config.SCANNER_VERSION)
        _inflight[ip] = mine + [scan.id]          # holds the visitor's slot while the address is checked
    refusal = first_check(clean)                  # may look the name up; done outside the lock
    if refusal:
        scan.status, scan.step, scan.finished = refusal, "stopped", now
    with session() as s:
        s.add(scan)
        s.commit()
    return RedirectResponse(f"/scan/{scan.id}", status_code=303)


@app.get("/scan/{token}", response_class=HTMLResponse)
def scan_status(token: str):
    scan = get_scan(token)
    if scan.status == "done":
        return RedirectResponse(f"/report/{token}", status_code=303)
    refused = None
    if scan.status in REFUSALS:
        title, text = REFUSALS[scan.status]
        refused = {"title": title, "text": text}
    keys = [k for k, _ in STEPS]
    current = keys.index(scan.step) if scan.step in keys else (0 if scan.status == "pending" else 1)
    steps = [{"label": label, "state": "done" if i < current else "now" if i == current else "todo"}
             for i, (_, label) in enumerate(STEPS)]
    error = scan.error if scan.status in ("failed", "timed_out", "blocked") else None
    return render("status.html", scan=scan, steps=steps, refresh=scan.status in ("pending", "running"),
                  refused=refused, error=error)


@app.get("/report/{token}", response_class=HTMLResponse)
def report(token: str):
    scan = get_scan(token)
    if scan.status != "done":
        return RedirectResponse(f"/scan/{token}", status_code=303)
    return render("report.html", r=build_report(scan))


@app.get("/verify/{token}", response_class=HTMLResponse)
def verify(token: str):
    scan = get_scan(token)
    if scan.status != "done":
        return RedirectResponse(f"/scan/{token}", status_code=303)
    return render("verify.html", v=build_verify(scan))


@app.get("/evidence/{token}/{name}")
def evidence_file(token: str, name: str):
    scan = get_scan(token)
    path = config.SCANS_DIR / scan.id / name
    if not SHOT_RE.match(name) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png")
