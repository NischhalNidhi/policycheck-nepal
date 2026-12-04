"""Guard proxy: the only way out for the scanner's browser.

For every request it (1) looks the host name up once, (2) checks the address is public,
(3) connects to that same address. A name that changes its address after the check
(DNS rebinding) gains nothing, because there is no second lookup.

Run:  python -m guard_proxy.proxy --port 8899 [--demo] [--log guard.log]
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent

# Ranges a scan must never reach: home/office networks, this computer, cloud control addresses, and so on.
BLOCKED_NETWORKS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "::/96", "64:ff9b::/96", "64:ff9b:1::/48", "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8",
)]
# The server's own public addresses (set on the server, e.g. PC_EXTRA_BLOCKED=203.0.113.5,2001:db8::1), so a scan
# can never be pointed back at the machine it runs on.
BLOCKED_NETWORKS += [ipaddress.ip_network(n.strip(), strict=False)
                     for n in __import__("os").environ.get("PC_EXTRA_BLOCKED", "").split(",") if n.strip()]
ALLOWED_PORTS = {80, 443}
HEADER_LIMIT = 64 * 1024


def ip_is_public(ip_text: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_text.strip("[]"))
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if any(ip in net for net in BLOCKED_NETWORKS if net.version == ip.version):
        return False
    return ip.is_global


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


@dataclass
class Decision:
    allowed: bool
    ip: str | None
    port: int
    reason: str


class Guard:
    """Decides whether a host may be reached. The resolver can be swapped for a stand-in in tests."""

    def __init__(self, resolver: Callable[[str, int], list[str]] = system_resolver,
                 demo_hosts: Iterable[str] | None = None, demo_target: tuple[str, int] = ("127.0.0.1", 8100)):
        self.resolver = resolver
        self.demo_hosts = None if demo_hosts is None else {h.lower() for h in demo_hosts}
        self.demo_target = demo_target

    def decide(self, host: str, port: int) -> Decision:
        host = (host or "").strip().lower().rstrip(".").strip("[]")
        if not host:
            return Decision(False, None, port, "no host name")
        # Demo mode only: planted test sites and fake tracker stand-ins go to the local test server.
        if self.demo_hosts is not None and (host.endswith(".test") or host in self.demo_hosts):
            if port != 80:
                return Decision(False, None, port, "demo sites use plain http on port 80 only")
            return Decision(True, self.demo_target[0], self.demo_target[1], "demo test list")
        if port not in ALLOWED_PORTS:
            return Decision(False, None, port, "port not allowed")
        try:
            ipaddress.ip_address(host)
            addresses = [host]
        except ValueError:
            try:
                addresses = self.resolver(host, port)        # the one and only lookup
            except Exception:
                return Decision(False, None, port, "name lookup failed")
        if not addresses:
            return Decision(False, None, port, "name lookup returned nothing")
        ip = addresses[0]
        if not ip_is_public(ip):
            return Decision(False, ip, port, "private or local address")
        return Decision(True, ip, port, "public address")


def load_demo_hosts() -> list[str]:
    path = ROOT / "data" / "demo_hosts.txt"
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")]


class GuardProxy:
    def __init__(self, guard: Guard, log_path: Path | None = None,
                 opener: Callable = asyncio.open_connection):
        self.guard = guard
        self.log_path = log_path
        self.opener = opener          # swappable so tests can see which address was dialled

    def log(self, **entry) -> None:
        if self.log_path:
            entry["t"] = round(time.time(), 3)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15)
        except Exception:
            writer.close()
            return
        if len(head) > HEADER_LIMIT:
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, _version = lines[0].split(" ", 2)
        except ValueError:
            await self._reply(writer, 400, "Bad request")
            return
        if method.upper() == "CONNECT":
            host, _, port_text = target.rpartition(":")
            try:
                port = int(port_text or 443)
            except ValueError:
                await self._reply(writer, 400, "Bad request")
                return
            await self._tunnel(reader, writer, host, port)
        else:
            await self._forward(reader, writer, method, target, lines[1:])

    async def _reply(self, writer, code: int, text: str) -> None:
        body = f"PolicyCheck guard: {text}\n".encode()
        writer.write(f"HTTP/1.1 {code} {text}\r\nX-PolicyCheck-Guard: blocked\r\n"
                     f"Content-Type: text/plain\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
        try:
            await writer.drain()
        finally:
            writer.close()

    async def _connect(self, decision: Decision, host: str, method: str):
        self.log(method=method, host=host, port=decision.port, ip=decision.ip,
                 allowed=decision.allowed, reason=decision.reason)
        if not decision.allowed:
            return None
        return await asyncio.wait_for(self.opener(decision.ip, decision.port), timeout=10)

    async def _tunnel(self, reader, writer, host: str, port: int) -> None:
        decision = self.guard.decide(host, port)
        try:
            upstream = await self._connect(decision, host, "CONNECT")
        except Exception:
            upstream = None
        if upstream is None:
            await self._reply(writer, 403, "Forbidden")
            return
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()
        await self._pipe(reader, writer, *upstream)

    async def _forward(self, reader, writer, method: str, target: str, header_lines: list[str]) -> None:
        try:
            url = urlsplit(target)
            port = url.port or 80
        except ValueError:
            url, port = None, 0
        if url is None or url.scheme != "http" or not url.hostname:
            await self._reply(writer, 400, "Bad request")
            return
        decision = self.guard.decide(url.hostname, port)
        try:
            upstream = await self._connect(decision, url.hostname, method)
        except Exception:
            upstream = None
        if upstream is None:
            await self._reply(writer, 403, "Forbidden")
            return
        up_reader, up_writer = upstream
        path = (url.path or "/") + (f"?{url.query}" if url.query else "")
        kept = [h for h in header_lines if h and h.split(":", 1)[0].strip().lower()
                not in ("proxy-connection", "connection", "keep-alive", "proxy-authorization")]
        request = f"{method} {path} HTTP/1.1\r\n" + "".join(h + "\r\n" for h in kept) + "Connection: close\r\n\r\n"
        up_writer.write(request.encode("latin-1"))
        await up_writer.drain()
        await self._pipe(reader, writer, up_reader, up_writer)

    @staticmethod
    async def _pipe(c_reader, c_writer, u_reader, u_writer) -> None:
        async def copy(src, dst):
            try:
                while data := await src.read(65536):
                    dst.write(data)
                    await dst.drain()
            except Exception:
                pass
            finally:
                try:
                    dst.close()
                except Exception:
                    pass
        await asyncio.gather(copy(c_reader, u_writer), copy(u_reader, c_writer))

    async def serve(self, host: str, port: int):
        return await asyncio.start_server(self.handle, host, port)


def main() -> None:
    parser = argparse.ArgumentParser(description="PolicyCheck guard proxy")
    parser.add_argument("--port", type=int, default=8899)
    parser.add_argument("--demo", action="store_true", help="route planted test sites to the local test server")
    parser.add_argument("--planted-port", type=int, default=8100)
    parser.add_argument("--log", type=Path, default=None)
    args = parser.parse_args()
    guard = Guard(demo_hosts=load_demo_hosts() if args.demo else None,
                  demo_target=("127.0.0.1", args.planted_port))
    proxy = GuardProxy(guard, args.log)

    async def run():
        server = await proxy.serve("127.0.0.1", args.port)
        print(f"guard proxy listening on 127.0.0.1:{args.port} (demo={args.demo})", flush=True)
        async with server:
            await server.serve_forever()

    asyncio.run(run())


if __name__ == "__main__":
    main()
