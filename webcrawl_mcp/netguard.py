import asyncio
import ipaddress
import socket
from contextlib import suppress
from urllib.parse import urlsplit, urlunsplit

CONNECT_TIMEOUT = 10
NAT64 = ipaddress.ip_network("64:ff9b::/96")


class BlockedAddress(Exception):
    pass


def is_public(address):
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            return is_public(str(ip.ipv4_mapped))
        # these formats can carry a private IPv4 address inside a public-looking IPv6 one
        if ip.sixtofour or ip.teredo or ip in NAT64:
            return False
    return ip.is_global and not ip.is_multicast


async def resolve(host, port, allow=is_public):
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    infos.sort(key=lambda info: info[0] != socket.AF_INET)
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses or not all(allow(address) for address in addresses):
        raise BlockedAddress(f"{host} is on a private or local network")
    return addresses


async def relay(reader, writer):
    with suppress(OSError):
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()


class GuardProxy:
    """Local proxy that connects only to the exact addresses it has checked."""

    def __init__(self, allow=is_public):
        self.allow = allow
        self.server = None

    async def start(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0, limit=2**18)
        return f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"

    def stop(self):
        if self.server:
            self.server.close()

    async def connect(self, host, port):
        error = OSError("no address")
        for address in await resolve(host, port, self.allow):
            try:
                return await asyncio.wait_for(asyncio.open_connection(address, port), CONNECT_TIMEOUT)
            except (OSError, TimeoutError) as e:
                error = e
        raise error

    async def handle(self, reader, writer):
        upstream = None
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            request, *headers = head.rstrip("\r\n").split("\r\n")
            method, target, version = request.split(" ")
            tunnel = method == "CONNECT"
            parts = urlsplit(f"//{target}" if tunnel else target)
            try:
                remote, upstream = await self.connect(parts.hostname, parts.port or (443 if tunnel else 80))
            except BlockedAddress:
                writer.write(b"HTTP/1.1 403 Blocked\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            except (OSError, TimeoutError):
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return

            if tunnel:
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            else:
                # one request per connection, so a later one can't reuse the wrong server
                path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
                kept = [h for h in headers if h.split(":")[0].lower() not in ("connection", "proxy-connection")]
                lines = [f"{method} {path} {version}", *kept, "Connection: close", "", ""]
                upstream.write("\r\n".join(lines).encode("latin-1"))
            await asyncio.gather(relay(reader, upstream), relay(remote, writer))
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            for w in (upstream, writer):
                if w:
                    w.close()
