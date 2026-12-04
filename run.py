"""Starts the guard proxy, the planted test sites and the web app, then opens the home page.

Usage:  .venv\\Scripts\\python run.py        (or just run.bat)
Stop with Ctrl+C.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import webbrowser

from app import config

LOG_DIR = config.DATA_DIR / "logs"


def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(config.ROOT / ".browsers"))
    py = sys.executable
    demo = [] if config.ALLOW_REAL_SITES else ["--demo"]
    procs = [
        subprocess.Popen([py, "-m", "guard_proxy.proxy", "--port", str(config.GUARD_PORT), *demo,
                          "--planted-port", str(config.PLANTED_PORT), "--log", str(LOG_DIR / "guard.log")], cwd=config.ROOT),
        subprocess.Popen([py, "-m", "tests.planted_sites.server", "--port", str(config.PLANTED_PORT)], cwd=config.ROOT),
        subprocess.Popen([py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(config.APP_PORT)],
                         cwd=config.ROOT),
    ]
    url = f"http://127.0.0.1:{config.APP_PORT}"
    print(f"\nPolicyCheck Nepal is starting at {url}  (Ctrl+C to stop)\n", flush=True)
    time.sleep(3)
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(1)
        print("One part stopped unexpectedly; shutting down.")
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
