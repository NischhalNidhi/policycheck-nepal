"""T01-T04: the guard refuses private addresses, redirects into them, and name tricks.
These run with the demo test list switched off, except where a planted first hop is needed (T03)."""
import asyncio
import threading
import urllib.error
import urllib.request

import pytest

from guard_proxy.proxy import Guard, GuardProxy, ip_is_public


@pytest.mark.parametrize("ip", ["192.168.1.1", "10.0.0.5", "172.16.3.4", "127.0.0.1", "169.254.169.254",
                                "100.64.0.1", "0.0.0.0", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1"])
def test_private_and_local_addresses_are_not_public(ip):
    assert ip_is_public(ip) is False


def test_public_address_is_public():
    assert ip_is_public("93.184.216.34") is True


def test_T01_private_network_address_refused():
    d = Guard().decide("192.168.1.1", 80)
    assert not d.allowed and d.reason == "private or local address"


def test_T02_localhost_and_cloud_metadata_refused():
    g = Guard(resolver=lambda h, p: ["127.0.0.1"])
    assert not g.decide("localhost", 80).allowed
    assert not g.decide("169.254.169.254", 80).allowed


def test_T04_name_that_changes_address_gets_one_lookup_only():
    answers = iter([["93.184.216.34"], ["127.0.0.1"]])
    calls = []

    def rebinding_resolver(host, port):
        calls.append(host)
        return next(answers)

    dialled = []

    async def fake_open(ip, port):
        dialled.append(ip)
        raise ConnectionRefusedError  # we only care which address was dialled

    proxy = GuardProxy(Guard(resolver=rebinding_resolver), opener=fake_open)

    async def run():
        server = await proxy.serve("127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET http://rebind.example/ HTTP/1.1\r\nHost: rebind.example\r\n\r\n")
        await writer.drain()
        await reader.read()
        server.close()

    asyncio.run(run())
    assert calls == ["rebind.example"]          # looked up exactly once
    assert dialled == ["93.184.216.34"]         # connected to the checked address, never the second answer


def test_guard_blocks_odd_ports_and_test_names_outside_demo_mode():
    assert not Guard(resolver=lambda h, p: ["93.184.216.34"]).decide("example.com", 22).allowed

    def no_such_name(host, port):
        raise OSError("not found")

    assert not Guard(resolver=no_such_name).decide("early-tracker.test", 80).allowed
    assert not Guard(demo_hosts=[]).decide("early-tracker.test", 443).allowed   # demo sites: plain http only


class _ProxyThread:
    def __init__(self, guard, log):
        self.proxy = GuardProxy(guard, log)
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(5)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.server = self.loop.run_until_complete(self.proxy.serve("127.0.0.1", 0))
        self.port = self.server.sockets[0].getsockname()[1]
        self.ready.set()
        self.loop.run_forever()


def _get(port, url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{port}"}))
    return opener.open(url, timeout=10)


def test_T01_proxy_refuses_and_logs_without_connecting(tmp_path):
    log = tmp_path / "guard.log"
    p = _ProxyThread(Guard(), log)
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(p.port, "http://192.168.1.1/")
    assert e.value.code == 403 and e.value.headers["X-PolicyCheck-Guard"] == "blocked"
    entry = log.read_text().strip().splitlines()[-1]
    assert '"allowed": false' in entry and "192.168.1.1" in entry


def test_T03_redirect_into_this_computer_is_refused(tmp_path):
    """First hop is a planted page (local server stand-in); its redirect to 127.0.0.1 must be refused."""
    import http.server

    class Redirect(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:8000/")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log = tmp_path / "guard.log"
    p = _ProxyThread(Guard(demo_hosts=[], demo_target=("127.0.0.1", srv.server_address[1])), log)
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(p.port, "http://redirect-home.test/")
    assert e.value.code == 403
    lines = log.read_text().splitlines()
    assert '"allowed": true' in lines[0] and "redirect-home.test" in lines[0]
    assert '"allowed": false' in lines[1] and "127.0.0.1" in lines[1]
    srv.shutdown()


@pytest.mark.parametrize("ip", ["64:ff9b::a9fe:a9fe", "::7f00:1", "fec0::1"])
def test_review_fix_ipv6_disguises_of_private_addresses_refused(ip):
    assert ip_is_public(ip) is False


def test_review_fix_robots_check_never_follows_ftp_redirect(tmp_path):
    """A hostile robots.txt redirect to ftp:// must not open a direct connection around the guard."""
    import http.server
    from scanner.scan import check_robots

    class FtpRedirect(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "ftp://127.0.0.1:21/x")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FtpRedirect)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    p = _ProxyThread(Guard(demo_hosts=[], demo_target=("127.0.0.1", srv.server_address[1])), tmp_path / "g.log")
    assert check_robots("http://ftp-trick.test/", f"http://127.0.0.1:{p.port}") == "allowed"   # redirect ignored, no crash
    srv.shutdown()
