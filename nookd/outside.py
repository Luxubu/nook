"""Opens a public address the way a stranger elsewhere would, without looking up its name.

A new address takes a few seconds to go live. If this Mac asked its own network for it too early, that network would
remember "doesn't exist" for up to half an hour, for Nook and for your browser. So Nook goes to one of Cloudflare's
servers that it can find already, and asks that for the address. All of them know every address.

Whether the name is live too is asked of the domain's own name servers. Some routers and VPNs answer for them, from
memory. Such an answer isn't marked as the owner's, and Nook ignores it. They also remember what they were asked, so
ask about the domain itself first, and about a new address only if the real name servers answer."""
import http.client
import secrets
import socket
import ssl
import struct
import urllib.error
import urllib.request

from . import cloudflare, config

HEADERS = {"User-Agent": "Mozilla/5.0 (Nook)", "Accept": "text/html"}
PORT = 53


def _question(id_, host):
    name = b"".join(bytes([len(part)]) + part.encode("ascii") for part in host.split("."))
    return struct.pack(">HHHHHH", id_, 0, 1, 0, 0, 0) + name + b"\0" + struct.pack(">HH", 1, 1)      # type A, internet


def _skip_name(data, at):
    while data[at]:
        if data[at] >= 0xC0:       # a pointer to an earlier name ends it
            return at + 2
        at += data[at] + 1
    return at + 1


def _answer(id_, data):
    """The addresses in a name server's answer. None if it isn't a proper one."""
    try:
        got, flags, questions, answers = struct.unpack(">HHHH", data[:8])
        if got != id_ or not flags & 0x8000 or not flags & 0x0400 or flags & 15 not in (0, 3):      # 0x0400: from the owner. 3: there is no such name
            return None
        at, found = 12, []
        for _ in range(questions):
            at = _skip_name(data, at) + 4
        for _ in range(answers):
            at = _skip_name(data, at)
            kind, _, _, size = struct.unpack(">HHIH", data[at:at + 10])
            if kind == 1 and size == 4:
                found.append(socket.inet_ntoa(data[at + 10:at + 14]))
            at += 10 + size
        return found
    except (struct.error, IndexError, OSError):
        return None


def look_up(host, servers):
    """Where the address leads, from the domain's own name servers. Empty if it isn't live yet, None if none of them answers."""
    for server in servers:
        id_ = secrets.randbelow(65536)
        try:
            to = socket.getaddrinfo(server, PORT, socket.AF_INET, socket.SOCK_DGRAM)[0][4]
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(3)
                s.connect(to)
                s.send(_question(id_, host))
                found = _answer(id_, s.recv(4096))
        except OSError:
            continue
        if found is not None:
            return found
    return None


class _Straight(http.client.HTTPSConnection):
    """A connection to this very address, without looking up the name. The certificate must still be the name's."""

    def __init__(self, host, address):
        super().__init__(host, timeout=10, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        self.sock = self._context.wrap_socket(socket.create_connection((self.address, self.port), self.timeout), server_hostname=self.host)


def visit(host, door):
    """What a stranger gets: (status, where they are sent). None if there is no answer. `door` is a name at Cloudflare that works already."""
    if config.OUTSIDE:
        try:
            with cloudflare.stay.open(urllib.request.Request(f"{config.OUTSIDE}/{host}", headers=HEADERS), timeout=10) as r:
                return r.status, None
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers.get("Location")
        except OSError:
            return None
    try:
        addresses = {x[4][0] for x in socket.getaddrinfo(door, 443, socket.AF_INET, socket.SOCK_STREAM)}
    except OSError:
        return None
    for address in sorted(addresses):
        c = _Straight(host, address)
        try:
            c.request("GET", "/", headers=HEADERS)
            r = c.getresponse()
            return r.status, r.headers.get("Location")
        except (OSError, http.client.HTTPException):
            continue
        finally:
            c.close()
    return None
