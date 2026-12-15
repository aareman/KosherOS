"""Signing in to a hotel's or an airport's Wi-Fi, through the filter (#352).

Such a network answers every web request with its own sign-in page until
somebody signs in. On KosherOS that page did not open: names are looked up at
a family-safe resolver on the internet, which the network has not let the
computer reach yet, and the page itself usually lives at a private address,
which the proxy refuses.

kosherd finds the sign-in page itself. It asks the network's own resolver (the
one DHCP named) for one fixed address, fetches it, and follows what the network
answers instead. The names found on the way are the only ones the network may
look up and the only private addresses the filter lets through, they are held
against the category lists first, and everything goes away again the moment the
internet answers. The page goes through the filter like any other page.

What a network can do with this: anybody can run a hotspot that claims to be a
hotel. It gets to show pages on names of its choosing, filtered like the rest,
for OPEN_SECONDS out of every hour, whatever the network is called. An account
that may only open approved sites has these pages read in full, under the
filter's strictest settings (kosher_filter.PORTAL_UID).

No GLib in here: the daemon supplies what it read from NetworkManager and runs
check() on a thread, and the tests supply a network.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import logging
import re
import secrets
import socket
import ssl
import struct
import subprocess
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from . import categories, dns, webguard

log = logging.getLogger(__name__)

# The address NetworkManager itself checks (Fedora's
# 20-connectivity-fedora.conf), so nobody new hears from the computer.
CHECK_URL = "http://fedoraproject.org/static/hotspot.txt"
CHECK_ANSWER = "OK"

OWN_RESOLVER = ("127.0.0.1",)

MAX_REDIRECTS = 8
MAX_BODY = 256 * 1024
# Names a sign-in page may bring along: its own files, a payment page.
MAX_HOSTS = 24
TIMEOUT = 5

# At most this long open, counted over the last hour and over every network:
# renaming a hotspot does not start the clock again.
OPEN_SECONDS = 20 * 60
BUDGET_SECONDS = 60 * 60
# How often to look whether the person is through, while the page is open.
POLL_SECONDS = 5
# What the proxy and the firewall are given runs out by itself this soon
# after kosherd last renewed it, so a kosherd that stopped leaves no private
# address open. (The resolver's file has no expiry; kosherd empties it when it
# starts.)
LEASE_SECONDS = 60


# -- asking the network's own resolver --------------------------------------------

def dns_query(name: str, ident: int) -> bytes:
    labels = b"".join(bytes([len(part)]) + part.encode("ascii") for part in name.split("."))
    return struct.pack("!HHHHHH", ident, 0x0100, 1, 0, 0, 0) + labels + b"\0" \
        + struct.pack("!HH", 1, 1)


def _skip_name(data: bytes, at: int) -> int:
    while True:
        length = data[at]
        if length == 0:
            return at + 1
        if length & 0xC0:
            return at + 2
        at += 1 + length


def dns_answer(data: bytes, ident: int) -> list[str]:
    """The IPv4 addresses in an answer to `ident`; none for anything else."""
    try:
        got, flags, questions, answers = struct.unpack("!HHHH", data[:8])
        if got != ident or not flags & 0x8000 or flags & 0x000F:
            return []
        at = 12
        for _ in range(questions):
            at = _skip_name(data, at) + 4
        found = []
        for _ in range(answers):
            at = _skip_name(data, at)
            kind, klass, _ttl, size = struct.unpack("!HHIH", data[at:at + 10])
            at += 10
            if (kind, klass, size) == (1, 1, 4):
                found.append(socket.inet_ntoa(data[at:at + 4]))
            at += size
        return found
    except (IndexError, struct.error, OSError):
        return []


def resolve(name: str, servers) -> str:
    """One address for `name` from the network's resolvers, or ""."""
    try:
        return str(ipaddress.ip_address(name.strip("[]")))
    except ValueError:
        pass
    name = webguard.hostname(name)
    if not name:
        return ""
    for server in servers:
        ident = secrets.randbelow(0x10000)
        family = socket.AF_INET6 if ":" in server else socket.AF_INET
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.settimeout(2)
                s.connect((server, 53))     # answers from anybody else are dropped
                s.send(dns_query(name, ident))
                for address in dns_answer(s.recv(4096), ident):
                    if not webguard.local_service_address(address):
                        return address
        except OSError:
            continue
    return ""


# -- fetching, as far as it takes to find the page ------------------------------------

@dataclass
class Answer:
    status: int
    location: str = ""
    body: str = ""


def fetch(url: str, address: str) -> Answer:
    """GET `url` from `address`. Reads the start of the body, sends nothing
    but the request, and checks certificates as usual."""
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    sock = socket.create_connection((address, port), TIMEOUT)
    try:
        if parts.scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parts.hostname)
        connection = http.client.HTTPConnection(parts.hostname, port, timeout=TIMEOUT)
        connection.sock = sock
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        connection.request("GET", path, headers={
            "Host": parts.netloc.rpartition("@")[2], "User-Agent": "Mozilla/5.0 (X11; Linux x86_64)",
            "Accept": "text/html,*/*", "Connection": "close"})
        response = connection.getresponse()
        body = response.read(MAX_BODY).decode("utf-8", "replace")
        return Answer(response.status, response.getheader("Location") or "", body)
    finally:
        sock.close()


class _Page(HTMLParser):
    """Where a page sends the browser, and what it asks for."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refresh = ""
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "meta" and a.get("http-equiv", "").lower() == "refresh":
            target = re.search(r"url\s*=\s*['\"]?([^'\"]+)", a.get("content", ""), re.I)
            if target and not self.refresh:
                self.refresh = target.group(1).strip()
        # Not <a href>: a link to the hotel's own site or a map is not
        # needed to sign in, and the list is what the network may look up.
        for name in {"script": ("src",), "img": ("src",), "link": ("href",), "iframe": ("src",),
                     "form": ("action",), "input": ("src",)}.get(tag, ()):
            if a.get(name):
                self.links.append(a[name])


_SCRIPT_TARGET = re.compile(
    r"""location(?:\.href)?\s*(?:=|\.(?:replace|assign)\()\s*['"]([^'"]+)['"]""")


def read_page(body: str) -> tuple[str, list[str]]:
    """(where the page goes on its own, or ""; the addresses it uses)."""
    page = _Page()
    try:
        page.feed(body)
    except Exception:  # noqa: BLE001 - a page nobody wrote by hand
        log.debug("sign-in page did not parse", exc_info=True)
    script = _SCRIPT_TARGET.search(body)
    return page.refresh or (script.group(1) if script else ""), page.links


# -- finding the sign-in page -------------------------------------------------------------

@dataclass
class Found:
    """`state` is "online", "sign-in" or "offline"."""

    state: str
    url: str = ""
    hosts: list[str] = field(default_factory=list)
    # (IPv4 address, port) of pages on a port that is not 80 or 443.
    ports: list[tuple[str, int]] = field(default_factory=list)


def _web(url: str):
    """The parts of an http(s) address with a host, or None."""
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        return None
    return parts if parts.scheme in ("http", "https") and parts.hostname else None


def _join(base: str, target: str) -> str:
    """The web address `target` means on the page `base`, or ""."""
    try:
        url = urljoin(base, target.strip())
    except ValueError:
        return ""
    return url if _web(url) else ""


def find(servers, *, resolve=resolve, fetch=fetch, refused=lambda host: False) -> Found:
    """Ask for CHECK_URL the way the network answers it and follow along.

    `refused` says whether a name is in a category nobody is let into: such a
    name is neither followed nor handed on.
    """
    # The computer's own way out first. Where it works there is nothing to
    # sign in to, and an office network that answers this address with a page
    # of its own is not taken for a hotel.
    check_host = urlsplit(CHECK_URL).hostname
    own = resolve(check_host, OWN_RESOLVER)
    if own:
        try:
            answer = fetch(CHECK_URL, own)
            if answer.status == 200 and answer.body.strip() == CHECK_ANSWER:
                return Found("online")
        except (OSError, http.client.HTTPException, ValueError):
            pass

    url, first = CHECK_URL, ""
    hosts: list[str] = []
    ports: list[tuple[str, int]] = []

    def take(target: str, *, look_up: bool) -> str:
        """Note a page's host; its address if it can be reached, else ""."""
        parts = _web(target)
        if parts is None or len(hosts) >= MAX_HOSTS:
            return ""
        host = parts.hostname.lower().rstrip(".")
        if refused(host):
            log.warning("wifi sign-in: %s is blocked for everybody; not followed", host)
            return ""
        address = resolve(host, servers) if look_up else "-"
        if not address or (address != "-" and webguard.local_service_address(address)):
            return ""
        if host not in hosts:
            hosts.append(host)
        if look_up and ":" not in address and parts.port not in (None, 80, 443) \
                and (address, parts.port) not in ports:
            ports.append((address, parts.port))
        return address

    for step in range(MAX_REDIRECTS + 1):
        address = take(url, look_up=True)
        if not address:
            break
        try:
            answer = fetch(url, address)
        except (OSError, http.client.HTTPException, ValueError) as e:
            # The person's browser may still open it (and will say if its
            # certificate is bad), so what was found up to here stands.
            log.info("wifi sign-in: %s did not answer: %s", urlsplit(url).hostname, e)
            if step == 0:
                return Found("offline")
            first = first or url
            break
        if step == 0 and answer.status == 200 and answer.body.strip() == CHECK_ANSWER:
            return Found("online")
        goes, uses = read_page(answer.body)
        if 300 <= answer.status < 400 and answer.location:
            goes = answer.location
        for link in uses:
            target = _join(url, link)
            # A port of its own has to be opened by address (Found.ports).
            if target:
                take(target, look_up=_web(target).port not in (None, 80, 443))
        goes = _join(url, goes) if goes else ""
        if not goes:
            first = first or url
            break
        url = goes
        # Opened at the first page the network sent us to, not the last: its
        # redirects can set a cookie the next page wants.
        first = first or url
    if not first or urlsplit(first).hostname not in hosts:
        return Found("offline")
    if first != CHECK_URL:
        hosts = [h for h in hosts if h != check_host]
    return Found("sign-in", first, hosts, ports)


# -- what is let through meanwhile --------------------------------------------------------

def render_servers(hosts, servers) -> str:
    """dnsmasq's servers-file: the network's resolver, for these names only."""
    lines = ["# Written by kosherd while a Wi-Fi sign-in is open (wifiportal.py); "
             "empty otherwise."]
    for host in hosts:
        name = webguard.hostname(host)
        if name:            # an address needs no looking up
            lines += [f"server=/{name}/{server}" for server in servers]
    return "\n".join(lines) + "\n"


def render_proxy(hosts, now: float) -> str:
    """What the proxy reads: the names and addresses, and until when."""
    return json.dumps({"hosts": list(hosts), "until": int(now + LEASE_SECONDS) if hosts else 0}) \
        + "\n"


def checked_servers(servers) -> list[str]:
    """DHCP's resolvers as plain addresses: they go into a dnsmasq line."""
    kept = []
    for server in servers or ():
        try:
            address = ipaddress.ip_address(str(server))
        except ValueError:
            continue
        if not webguard.local_service_address(str(address)) and str(address) not in kept:
            kept.append(str(address))
    return kept[:3]


class SignIn:
    """The sign-in, from noticing the network to the internet answering.

    `write(hosts, servers, ports)` puts the exception in force (all empty:
    takes it away); `tell(url)` opens the window in the session ("" closes
    it). check() blocks on the network, so the daemon calls it on a thread,
    one at a time.
    """

    def __init__(self, *, write, tell, find=find, refused=lambda host: False,
                 clock=time.monotonic):
        self._write, self._tell = write, tell
        self._find, self._refused, self._clock = find, refused, clock
        self.url = ""
        self.network = ""
        self.state = ""         # what the last look found
        self._since = 0.0
        self._spent: list[tuple[float, float]] = []     # (from, to) it was open

    @property
    def open(self) -> bool:
        return bool(self.url)

    def _used(self, now: float) -> float:
        start = now - BUDGET_SECONDS
        self._spent = [(a, b) for a, b in self._spent if b > start]
        used = sum(b - max(a, start) for a, b in self._spent)
        return used + (now - self._since if self.open else 0)

    def check(self, network: str, servers) -> bool:
        """Look at the network once. True while a sign-in is open, when the
        caller should look again in POLL_SECONDS."""
        servers = checked_servers(servers)
        self.state = ""
        if self.open and network != self.network:
            self.close()
        if not network or not servers:
            self.close()
            return False
        if self._used(self._clock()) >= OPEN_SECONDS:
            if self.open:
                log.info("wifi sign-in: not finished in time")
            self.close()
            return False
        found = self._find(servers, refused=self._refused)
        self.state = found.state
        if found.state == "online":
            self.close()
            return False
        if found.state == "offline":
            # Some networks go quiet for a moment in the middle of a
            # sign-in: the page stays until its time is up, but nothing is
            # renewed.
            return self.open
        self._write(found.hosts, servers, found.ports)
        if not self.open:
            self.network, self._since, self.url = network, self._clock(), found.url
            log.info("wifi sign-in: this network wants a sign-in at %s",
                     urlsplit(found.url).hostname)
            self._tell(self.url)
        return True

    def close(self) -> None:
        if not self.open:
            return
        self._spent.append((self._since, self._clock()))
        self.url = self.network = ""
        self._write([], [], [])
        self._tell("")


# Read by all three resolvers (servers-file= in each dnsmasq configuration),
# again on every SIGHUP, which also empties their caches.
SERVERS_PATH = Path("/etc/kosher/wifi-sign-in.servers")
# Beside the proxy's rules; kosher_filter.PolicyCache.portal_hosts reads it.
PROXY_PATH = Path("/var/lib/kosher-mitm/wifi-sign-in.json")
DNS_SERVICES = ("kosher-dns.service", "kosher-dns-open.service", "kosher-dns-dnsfilter.service")


def render_nft(ports) -> str:
    """A network's sign-in page on a port of its own (8080, say): the name-only
    accounts have just 80 and 443 read, so this sends that one address and
    port to their proxy listener too (nft.py, @portal4)."""
    lines = ["flush set inet kosher portal4\n"]
    for address, port in ports:
        lines.append(f"add element inet kosher portal4 {{ {ipaddress.IPv4Address(address)} . "
                     f"{int(port)} timeout {LEASE_SECONDS}s }}\n")
    return "".join(lines)


def put_in_force(hosts, servers, ports, *, write_file, run=subprocess.run,
                 now=time.time) -> None:
    """Give the resolvers, the proxy and the firewall this and nothing more;
    with nothing, take the last one away. `write_file` is apply._write_atomic."""
    text = render_servers(hosts, servers)
    try:
        changed = SERVERS_PATH.read_text() != text
    except OSError:
        changed = True
    write_file(PROXY_PATH, render_proxy(hosts, now()))
    res = run(["nft", "-f", "-"], input=render_nft(ports), capture_output=True, text=True)
    if res.returncode != 0:
        log.warning("wifi sign-in: the firewall refused its set: %s", res.stderr.strip())
    if changed:
        write_file(SERVERS_PATH, text)
        for service in DNS_SERVICES:
            run(["systemctl", "kill", "--signal=HUP", service], capture_output=True, text=True)


def refused_for_everybody(host: str) -> bool:
    """A name no network gets to look up, whoever is signed in."""
    # The search engines and YouTube: KosherOS answers those names itself,
    # with their safe-search addresses, and a hotel does not need them.
    if any(host in names for names in dns.SAFESEARCH_CNAMES.values()):
        return True
    bundle = categories.load_any()
    return bool(bundle.blocked_categories_of(host, categories.DEFAULT_BLOCKED))
