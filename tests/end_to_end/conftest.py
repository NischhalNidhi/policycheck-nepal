"""Starts the guard proxy (demo mode) and the planted sites, then scans every planted site once."""
import os
import socket
import subprocess
import sys
import time

import pytest

from app import config
from app.db import Scan, init_db, session

SITES = ["honest-shop.test", "early-tracker.test", "quiet-phone.test", "no-policy.test", "nepali-pasal.test",
         "early-tracker-fixed.test", "robots-block.test",
         # realistic sites: long policies, several pages, common real-world faults
         "thamel-threads.test", "momo-ghar.test", "sagarmatha-khabar.test", "himal-health.test", "pokhara-treks.test"]
GUARD_LOG = config.DATA_DIR / "guard.log"


def _wait_port(port, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise RuntimeError(f"port {port} did not open")


@pytest.fixture(scope="session")
def services():
    py, root = sys.executable, str(config.ROOT)
    procs = [
        subprocess.Popen([py, "-m", "guard_proxy.proxy", "--port", str(config.GUARD_PORT), "--demo",
                          "--planted-port", str(config.PLANTED_PORT), "--log", str(GUARD_LOG)], cwd=root),
        subprocess.Popen([py, "-m", "tests.planted_sites.server", "--port", str(config.PLANTED_PORT)], cwd=root),
    ]
    _wait_port(config.GUARD_PORT)
    _wait_port(config.PLANTED_PORT)
    yield
    for p in procs:
        p.terminate()


def new_scan(url: str) -> str:
    import secrets
    sid = secrets.token_urlsafe(16)
    now = time.time()
    with session() as s:
        s.add(Scan(id=sid, url=url, created=now, expires=now + 86400, status="running",
                   location=config.SCAN_LOCATION, scanner_version=config.SCANNER_VERSION))
        s.commit()
    return sid


@pytest.fixture(scope="session")
def scans(services):
    """{host: {"id": scan_id, "status": final status, "seconds": duration}}"""
    from app import worker
    init_db()
    out = {}
    for host in SITES:
        sid = new_scan(f"http://{host}/")
        t = time.time()
        status = worker.process(sid)
        out[host] = {"id": sid, "status": status, "seconds": time.time() - t}
    return out


@pytest.fixture(scope="session")
def web_app(scans):
    """The real web app on its own port, for checks in a real browser."""
    env = {**os.environ, "PC_NO_WORKER": "1"}
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                          "--port", str(config.APP_PORT), "--log-level", "warning"], cwd=str(config.ROOT), env=env)
    _wait_port(config.APP_PORT)
    yield f"http://127.0.0.1:{config.APP_PORT}"
    p.terminate()
