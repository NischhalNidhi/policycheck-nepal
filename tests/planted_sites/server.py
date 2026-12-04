"""Local test server for the planted sites and the fake tracker stand-ins. Routes by Host name.

Run:  python -m tests.planted_sites.server --port 8100
"""
from __future__ import annotations

import argparse
import mimetypes
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SITES = Path(__file__).resolve().parent
PLANTED_COOKIE = "sid=PLANTED-COOKIE-VALUE-7731; Path=/"   # T08: this value must never reach the database

STANDIN_JS = {
    "www.google-analytics.com": ("/analytics.js",
        "document.cookie='_ga=GA1.1.standin; path=/';"
        "new Image().src='http://www.google-analytics.com/g/collect?v=2&en=page_view&dl='+encodeURIComponent(location.href);"),
    "www.googletagmanager.com": ("/gtag/js", "/* stand-in tag manager */"),
    "securepubads.g.doubleclick.net": ("/tag/js/gpt.js",
        "new Image().src='http://securepubads.g.doubleclick.net/pagead/ping?ad=1';"),
    "connect.facebook.net": ("/en_US/fbevents.js",
        "new Image().src='http://connect.facebook.net/tr?id=standin&ev=PageView';"),
    "khalti.com": ("/static/khalti-checkout.js", "window.KhaltiCheckout=function(){};"),
    "analytics.tiktok.com": ("/i18n/pixel/events.js",
        "new Image().src='http://analytics.tiktok.com/api/v2/pixel?event=Pageview';"),
    "esewa.com.np": ("/epay/esewa.js", "window.eSewaCheckout=function(){};"),
    "static.hotjar.com": ("/c/hotjar-standin.js",
        "new Image().src='http://static.hotjar.com/api/v2/client/sites/standin/visit-data';"),
}
GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,"
       b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;")


class Handler(BaseHTTPRequestHandler):
    server_version = "PlantedSites/0.1"

    def log_message(self, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8", extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        self._send(200, b"<p>Thank you.</p>")

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        path = self.path.split("?", 1)[0]
        if host in STANDIN_JS:
            js_path, js = STANDIN_JS[host]
            if path == js_path:
                return self._send(200, js.encode(), "application/javascript")
            return self._send(200, GIF, "image/gif")
        if host == "redirect-home.test":
            return self._send(302, b"", extra={"Location": "http://127.0.0.1:8000/"})
        if host == "endless.test":
            return self._endless()
        site = SITES / host
        if not host.endswith(".test") or not site.is_dir():
            return self._send(404, b"<h1>Not found</h1>")
        rel = path.lstrip("/") or "index.html"
        if ".." in rel or "\\" in rel:
            return self._send(400, b"bad path")
        for cand in (site / rel, site / (rel + ".html"), site / rel / "index.html"):
            if cand.is_file():
                ctype = mimetypes.guess_type(cand.name)[0] or "application/octet-stream"
                if ctype.startswith("text/"):
                    ctype += "; charset=utf-8"
                extra = {"Set-Cookie": PLANTED_COOKIE} if cand.name == "index.html" else None
                body = cand.read_bytes()
                if cand.suffix == ".html":
                    # The pages name the real https tracker addresses (as published online); offline, the guard sends
                    # those names here over plain http, so point them at the stand-ins.
                    for standin in STANDIN_JS:
                        body = body.replace(f"https://{standin}/".encode(), f"http://{standin}/".encode())
                return self._send(200, body, ctype, extra)
        return self._send(404, b"<h1>Not found</h1>")

    def _endless(self):
        """A page that never finishes loading."""
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        try:
            self.wfile.write(b"<!doctype html><title>Endless</title><p>Loading forever")
            while True:
                time.sleep(1)
                self.wfile.write(b".")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return


class Server(ThreadingHTTPServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8100)
    args = parser.parse_args()
    srv = Server(("127.0.0.1", args.port), Handler)
    print(f"planted sites on 127.0.0.1:{args.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
