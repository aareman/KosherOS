"""Render the device policy into an nftables ruleset.

Design (see docs/architecture.md):

- One `table inet kosher`, replaced atomically on every policy change.
- All processes below UID_MIN (system daemons, root, dnsmasq) are unrestricted;
  human users are dispatched by `meta skuid` to a per-mode chain. Unknown human
  UIDs fall through to mode_none — FAIL CLOSED.
- DNS from every human user is redirected to the local dnsmasq (127.0.0.1:53)
  in the nat/output hook, so nobody can pick their own resolver.
- Whitelist and basic modes send web traffic through a name-check listener:
  HTTP Host / TLS SNI is checked before forwarding, without decrypting HTTPS.
  An address shared by an approved and an unapproved name grants nothing.
- evasion_block kills DoT (853), QUIC/HTTP3 (udp 443 — also DoH3/ECH), and a
  curated list of DoH-on-tcp-443 provider IPs.
- The supervised modes are DEFAULT-DENY (issue #33, F1). A filtered account's
  every TCP port is redirected into its own proxy listener — web on 8080 is
  still web — except the resolver's 53, the named non-web protocols
  (DIRECT_TCP_PORTS: mail), the protocols where the server speaks first
  (SERVER_FIRST_TCP_PORTS: ssh and the like, which would hang in the
  proxy) and the account's own extra_ports; what still reaches the mode
  chain is refused. An account with developer tools on may also use SSH
  to the major git hosts (GIT_SSH_HOSTS, the @git4/@git6 sets). dnsfilter,
  uses name-only web checks on 80/443 and permits named direct protocols to
  addresses its resolver handed out. Other TCP is refused. Loopback is
  never redirected. UDP cannot be inspected, so it is a decision: NTP, and
  high ports for video calls (UserPolicy.video_calls, on by default).
"""

from __future__ import annotations

import ipaddress

from . import devenvproxy
from . import syncthing as st
from .dns import SAFESEARCH_ADDRESSES
from .policy import INSPECTED_MODES, PROXIED_MODES, UNFILTERED_MODES, Policy

SAFESEARCH_ELEMENTS = tuple(sorted(set(SAFESEARCH_ADDRESSES.values())))

# First human UID. Everything below is trusted system territory.
UID_MIN = 1000

TABLE = "inet kosher"

MODE_CHAINS = {
    "none": "mode_none",
    "whitelist": "mode_whitelist",
    "dnsfilter": "mode_dnsfilter",
    "filtered": "mode_filtered",
    "unfiltered": "mode_unfiltered",
}

# mitmproxy listens here; filtered users' web traffic is redirected to it.
MITM_PORT = 8080  # legacy single port; kept for tools that still name it

# One loopback port PER FILTERED USER, so the proxy knows who is connecting
# from the port it accepted on. Before this, every user was redirected to
# one port and the proxy worked the owner out by scanning /proc/net/tcp for
# the client's source port — a lookup a browser's connection churn could
# get wrong (a TIME_WAIT ghost, two sockets sharing a port), and a wrong
# owner meant the wrong policy. nftables already dispatches by skuid; the
# port simply carries that decision to the proxy. Deterministic, per boot
# and across it, with nothing to race.
MITM_PORT_BASE = 30000
# The Nix build users' own listener (#123). A fixed-output build fetches as
# nixbld, on behalf of an account the firewall cannot name, so its web goes
# through the proxy as a supervised identity of its own — categories, bare
# addresses and DoH blocked, no picture scoring — rather than to an
# address set nobody can keep honest. Below the per-user ports, fixed.
BUILDER_PORT = 29999
# A temporary Wi-Fi sign-in permits web traffic, never an arbitrary tunnel.
MAX_CAPTIVE_MINUTES = 10
# Label connections admitted by the exception; their mark holds the uid,
# so both outbound traffic and inbound replies can check that uid's expiry.
DIRECT_LABEL = 126  # direct connections belong to one applied policy revision
CAPTIVE_LABEL = 127  # nft label numbers are bit indices (0-127)


def mitm_ports(policy: Policy) -> dict[int, int]:
    """uid -> the proxy port that user's web traffic is redirected to.

    Sequential from MITM_PORT_BASE: inspected users in uid order, then
    name-only users in uid order. Rendered into the nft
    ruleset, the proxy's rules file and its listener list from this one
    function, so the three can never disagree.
    """
    inspected = sorted(u.uid for u in policy.effective_users()
                       if u.mode in INSPECTED_MODES)
    names = sorted(u.uid for u in policy.effective_users()
                   if u.mode in PROXIED_MODES and u.mode not in INSPECTED_MODES)
    return {uid: MITM_PORT_BASE + i for i, uid in enumerate(inspected + names)}

# The KosherOS search front end (the page users get) and the metasearch
# engine behind it. Only the front end filters, so the backend must not be
# reachable by a person: its raw results carry the very snippets the
# filter exists to withhold.
SEARCH_PORT = 8888
SEARCH_BACKEND_PORT = 8889

# The resolver that answers everyone else: family DNS plus safe-search
# redirects. Unfiltered users get a second, plain resolver instead, because
# one machine-wide resolver cannot give different answers per user.
OPEN_DNS_PORT = 5354

# The resolver that answers dnsfilter accounts, and only them: the family
# resolver plus their category blocks (#183). The proxy decides a filtered
# account's categories, and it can only show its block page for a name
# that resolved to the real site, so those blocks cannot sit in the
# resolver that filtered accounts and the proxy itself use. Every address
# this one hands out goes into the dns4/dns6 sets, which are where a
# dnsfilter account may open a connection to (#189).
DNSFILTER_DNS_PORT = 5356

# A root daemon delegates YouTube metadata fetching to this restricted
# service identity. The proxy admits one endpoint, not arbitrary web.
CHANNEL_SEARCH_PORT = 29998

# Private and link-local IPv6, which @lan4 does not cover.
LAN6 = ("fc00::/7", "fe80::/10")

# Known DoH-on-tcp-443 resolver IPs (indistinguishable from HTTPS, so blocked
# by address). Curated, shipped with the OS image, portal-refreshed later.
# Cloudflare's own resolvers are listed too: the family filter must be reached
# via *our* dnsmasq on port 53, not via a user's direct DoH connection to the
# unfiltered 1.1.1.1 endpoints.
DEFAULT_DOH_BLOCK4 = (
    "1.1.1.1",
    "1.0.0.1",
    "8.8.8.8/31",       # dns.google
    "8.8.4.4",
    "9.9.9.9",          # quad9
    "149.112.112.112",
    "208.67.222.222",   # opendns
    "208.67.220.220",
    "94.140.14.0/24",   # adguard-dns
    "94.140.15.0/24",
)

# Official public resolver addresses, in addition to HTTP shape checks.
# developers.cloudflare.com/1.1.1.1/ip-addresses/
# developers.google.com/speed/public-dns/docs/using
DEFAULT_DOH_BLOCK6 = ("2606:4700:4700::1111", "2606:4700:4700::1001",
                      "2001:4860:4860::8888", "2001:4860:4860::8844")

LAN4 = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")

# What a supervised account may reach that is not the web and so cannot go
# through the proxy: mail. IMAPS, SMTPS and submission — named protocols
# with a reason, not "ports the web might use". Everything else that is
# TCP goes to the proxy (filtered) or is refused (dnsfilter); an account
# that genuinely needs more gets it in `extra_ports`, an advanced setting.
DIRECT_TCP_PORTS = (465, 587, 993)
# Protocols where the SERVER speaks first: the client waits for a greeting
# before it sends a byte. mitmproxy picks a connection's protocol from the
# client's first bytes, so in the proxy these hang with neither side
# moving (#164: `gh repo clone` over SSH sat there forever). They are not
# redirected; they reach the mode chain, which refuses them at once, so
# the program says "Connection refused" instead of waiting. ftp, ssh,
# smtp, pop3, imap. extra_ports still opens any of them for an account.
SERVER_FIRST_TCP_PORTS = (21, 22, 25, 110, 143)
# Git over SSH for accounts with developer tools on, to these hosts only.
# dnsmasq adds their addresses to @git4/@git6 as they resolve (dns.py), as
# it does for the whitelists. Port 22 is otherwise closed: `ssh -D` to a
# server of one's own is a tunnel around the filter. The machines of the
# family's own are the administrator's call, through the account's SSH
# list (#257, below).
GIT_SSH_HOSTS = ("github.com", "gitlab.com", "codeberg.org", "bitbucket.org")
GIT_SSH_PORT = 22
# SSH to other machines (#257): the machines an account may open port 22
# to, and nothing else — a name (dnsmasq fills the account's own sets as
# it resolves, as for the whitelists), an address or a range (in the sets
# from the start), or `tailnet`, every machine on this computer's tailnet
# (Tailscale's own ranges). Or anywhere, for the account an administrator
# trusts with a way around the filter: the switch says so in words.
# An entry may name its port, for a server whose SSH is not on 22 (a
# Forgejo on 222): `git.example.org:222`, `[fd00::5]:222`, `tailnet:2222`.
# Only that machine's port is opened; the port elsewhere stays as it was.
SSH_PORT = 22
# Never on an entry: DNS and the web are what the filter reads.
SSH_PORTS_REFUSED = (53, 80, 443)
TAILNET_RANGES4 = ("100.64.0.0/10",)
TAILNET_RANGES6 = ("fd7a:115c:a1e0::/48",)
# A KosherOS test machine's network (#307, testvm.py). Its traffic leaves
# through passt running as the kosher-testvm system user, never as the
# developer who started it, so none of the developer's own rules apply —
# least of all the proxy, whose inspection the guest's own filter is
# being tested against. What it gets instead is the dnsfilter resolver
# (family DNS) and the web, mail and the git hosts' SSH at the addresses
# that resolver handed out: no typed addresses, no home network, no
# tailnet, no loopback service but the resolver. Its forwarded SSH port
# on loopback belongs to the developer who started it (@testvm_fwd).
TEST_VM_TCP_PORTS = (80, 443)


def ssh_entry(entry: str) -> tuple[str, int]:
    """An SSH list entry's machine and port: ("git.example.org", 222) for
    `git.example.org:222`, the port 22 when none is given. An IPv6 address
    takes a port only in brackets, `[fd00::5]:222`. ValueError for a port
    that is not a number from 1 to 65535."""
    entry = entry.strip().lower()
    host, port = entry, None
    if entry.startswith("["):
        host, _, rest = entry[1:].partition("]")
        if rest:
            if not rest.startswith(":"):
                raise ValueError(f"{entry!r}: a port follows the brackets as :PORT")
            port = rest[1:]
    elif entry.count(":") == 1:
        host, port = entry.split(":")
    if port is None:
        return host, SSH_PORT
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ValueError(f"{entry!r}: the port must be a number from 1 to 65535")
    return host, int(port)


def ssh_ports(hosts) -> list[int]:
    """The ports an account's list opens, 22 first if it is among them."""
    ports = {ssh_entry(h)[1] for h in hosts}
    return sorted(ports, key=lambda p: (p != SSH_PORT, p))


def ssh_entry_kind(entry: str) -> str:
    """What an SSH list entry is: "tailnet", "v4" or "v6" (an address or a
    range), or "name". A port on it makes no difference."""
    entry = ssh_entry(entry)[0]
    if entry == "tailnet":
        return "tailnet"
    try:
        net = ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return "name"
    return "v4" if net.version == 4 else "v6"


def ssh_set_names(uid: int, port: int = SSH_PORT) -> tuple[str, str]:
    """An account's sets for one port: ssh4_1000 for 22, as before ports
    could be named, and ssh4_1000_222 for another."""
    suffix = "" if port == SSH_PORT else f"_{port}"
    return f"ssh4_{uid}{suffix}", f"ssh6_{uid}{suffix}"


def ssh_set_elements(hosts, port: int = SSH_PORT) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The addresses and ranges an account's list puts in its sets for one
    port from the start (names arrive later, from dnsmasq): (v4, v6)."""
    v4: list[str] = []
    v6: list[str] = []
    for h in hosts:
        host, p = ssh_entry(h)
        if p != port:
            continue
        kind = ssh_entry_kind(host)
        if kind == "tailnet":
            v4 += TAILNET_RANGES4
            v6 += TAILNET_RANGES6
        elif kind == "v4":
            v4.append(str(ipaddress.ip_network(host, strict=False)))
        elif kind == "v6":
            v6.append(str(ipaddress.ip_network(host, strict=False)))
    return tuple(dict.fromkeys(v4)), tuple(dict.fromkeys(v6))
# UDP cannot be inspected at all. Below this a port is a named service and
# the account gets only NTP; above it is where video calls live, and that
# is a per-account switch (UserPolicy.video_calls), on by default.
UDP_HIGH = 1024
UDP_LOW_ALLOWED = (123,)
# Syncthing's ports (#213; syncthing.py). For every supervised account
# the only thing that may use them is Syncthing itself: its own system
# service, matched by cgroup, for an account allowed to have it. They are
# never redirected into the proxy (Syncthing's TLS is pinned, so it could
# only fail there) and are refused for everything else the account runs.
SYNCTHING_TCP = st.OUT_TCP
SYNCTHING_UDP = st.OUT_UDP
SYNCTHING_CGROUP = f"socket cgroupv2 level {st.CGROUP_LEVEL}"


def _set_block(name: str, addr_type: str, elements: tuple[str, ...] = (), *, interval: bool = False, timeout: bool = False) -> str:
    flags = []
    if interval:
        flags.append("interval")
    if timeout:
        flags.append("timeout")
    lines = [f"    set {name} {{"]
    lines.append(f"        type {addr_type};")
    if flags:
        lines.append(f"        flags {', '.join(flags)};")
    if elements:
        lines.append(f"        elements = {{ {', '.join(elements)} }};")
    lines.append("    }")
    return "\n".join(lines)


def _ports(*ports: int) -> str:
    return ", ".join(str(p) for p in sorted(set(int(p) for p in ports)))


def _extras(user) -> tuple[int, ...]:
    return tuple(getattr(user, "extra_ports", ()) or ())


def render(policy: Policy, *, dns_uid: int, mitm_uid: int | None = None,
           search_uid: int | None = None, build_gid: int | None = None,
           channel_search_uid: int | None = None,
           subids: dict[int, list[tuple[int, int]]] | None = None,
           doh_block4: tuple[str, ...] = DEFAULT_DOH_BLOCK4,
           syncthing: dict | None = None,
           testvm_uid: int | None = None) -> str:
    """Return a complete `nft -f`-loadable ruleset for this policy.

    dns_uid: UID dnsmasq runs as — exempt from the port-53 redirect so its
    upstream queries to the family resolver get out.
    build_gid: the Nix build users' group (nixbld). A fixed-output build
    (fetchurl, fetchFromGitHub) runs as one of them with the network, on
    behalf of whichever account asked and outside that account's filter.
    Their 80/443 is redirected into the builders' proxy listener
    (BUILDER_PORT), their loopback is otherwise refused — a build must not
    be a relay for the account that started it — and nothing else leaves.
    subids: each account's subordinate id blocks ({uid: [(start, end)]},
    containers.py). A process inside a rootless container that is not
    root there runs on the host as one of these ids, so every rule that
    names the account names its blocks too: the container is filtered as
    its owner.
    syncthing: each account's Syncthing ports ({"gui": {uid: port},
    "listen": {uid: port}}, syncthing.nft_inputs): the GUI is closed to
    other accounts, and the listening port is what the LAN may reach.
    testvm_uid: the kosher-testvm system user (#307). A test machine's
    network runs as it; see TEST_VM_TCP_PORTS. Its sessions' forwarded
    ports are not in the ruleset: kosherd adds them to @testvm_ports and
    @testvm_fwd as each session starts (testvm.py), and again after every
    load.
    """
    subids = subids or {}
    syncthing = syncthing or {}

    # Before every loopback/system-user shortcut. This worker may resolve
    # through the family resolver and reach only its own proxy listener.
    # Its socket UID survives a transparent redirect, so all other
    # destinations (including other local proxy/resolver ports) fail closed.
    channel_redirect = (
        f"        meta skuid {channel_search_uid} tcp dport 443 redirect to :{CHANNEL_SEARCH_PORT}\n"
        if channel_search_uid is not None else "")
    channel_guard = (
        f"        meta skuid {channel_search_uid} ip daddr 127.0.0.1 tcp dport {CHANNEL_SEARCH_PORT} accept\n"
        f"        meta skuid {channel_search_uid} ip6 daddr ::1 tcp dport {CHANNEL_SEARCH_PORT} accept\n"
        f"        meta skuid {channel_search_uid} ip daddr 127.0.0.1 udp dport 53 accept\n"
        f"        meta skuid {channel_search_uid} ip daddr 127.0.0.1 tcp dport 53 accept\n"
        f"        meta skuid {channel_search_uid} reject\n"
        if channel_search_uid is not None else "")

    def owner(uid: int) -> list[str]:
        """The uid and its blocks, as nft set elements."""
        return [str(uid)] + [f"{s}-{e}" for s, e in subids.get(uid, [])]

    def owner_match(uid: int) -> str:
        elems = owner(uid)
        return elems[0] if len(elems) == 1 else "{ " + ", ".join(elems) + " }"

    # Before the system-uid accept: nixbld is below UID_MIN too.
    nix_build = (
        f"        meta skgid {build_gid} jump nix_build\n"
        if build_gid is not None else "")
    # The builders' web goes to their listener; everything else of theirs on
    # loopback is refused, ahead of the loopback accepts below — a build
    # that could listen on 127.0.0.1 would be an unread relay for the
    # account that started it, and would reach the search backend and the
    # plain resolver, which the >= UID_MIN guards do not cover.
    build_redirect = (
        f"        meta skgid {build_gid} tcp dport {{ 80, 443 }} redirect to :{BUILDER_PORT}\n"
        if build_gid is not None else "")
    # The one other thing on loopback a build needs is the family resolver
    # (#190): without it no name resolved, so a build never reached the
    # proxy that is meant to judge it.
    build_loopback = (
        f"        meta skgid {build_gid} ip daddr 127.0.0.0/8 tcp dport {BUILDER_PORT} accept\n"
        f"        meta skgid {build_gid} ip6 daddr ::1 tcp dport {BUILDER_PORT} accept\n"
        f"        meta skgid {build_gid} ip daddr 127.0.0.1 udp dport 53 accept\n"
        f"        meta skgid {build_gid} ip daddr 127.0.0.1 tcp dport 53 accept\n"
        f'        meta skgid {build_gid} oif "lo" reject\n'
        f"        meta skgid {build_gid} ip daddr 127.0.0.0/8 reject\n"
        f"        meta skgid {build_gid} ip6 daddr ::1 reject\n"
        if build_gid is not None else "")
    # A test machine's DNS goes to the dnsfilter resolver, which feeds
    # @dns4/@dns6 — the only addresses it may then connect to. Ahead of the
    # loopback returns, like dnsfilter_dns below: passt asks whatever
    # resolv.conf names, which is 127.0.0.1.
    testvm_dns = "".join(
        f"        meta skuid {testvm_uid} {proto} dport 53 redirect to :{DNSFILTER_DNS_PORT}\n"
        for proto in ("udp", "tcp")) if testvm_uid is not None else ""
    # On loopback it reaches that resolver and the host ports its sessions
    # were started with (@testvm_host: the pr-test registry, which the
    # guest knows as 10.0.2.2), and nothing else: not the proxies, the
    # search backend or the plain resolver, which testvm.py never accepts
    # as a host port.
    # passt is also told not to map the guest's gateway to the host
    # (testvm.py); this holds if it ever did.
    # Its replies on a connection already let in come first: its own
    # SSH port's answers to the developer go out on loopback too.
    testvm_loopback = (
        f"        meta skuid {testvm_uid} ct state established,related accept\n"
        f"        meta skuid {testvm_uid} ip daddr 127.0.0.1 udp dport {DNSFILTER_DNS_PORT} accept\n"
        f"        meta skuid {testvm_uid} ip daddr 127.0.0.1 tcp dport {DNSFILTER_DNS_PORT} accept\n"
        f"        meta skuid {testvm_uid} ip daddr 127.0.0.1 tcp dport @testvm_host accept\n"
        f'        meta skuid {testvm_uid} oif "lo" reject\n'
        f"        meta skuid {testvm_uid} ip daddr 127.0.0.0/8 reject\n"
        f"        meta skuid {testvm_uid} ip6 daddr ::1 reject\n"
        if testvm_uid is not None else "")
    # A session's forwarded SSH port is its owner's: loopback is open to
    # every account, and the guest behind it is a machine its developer
    # is root on. Root (the harness, kosherd) is below UID_MIN.
    testvm_fwd = (
        "        ip daddr 127.0.0.0/8 tcp dport . meta skuid @testvm_fwd accept\n"
        "        ip6 daddr ::1 tcp dport . meta skuid @testvm_fwd accept\n"
        f"        ip daddr 127.0.0.0/8 tcp dport @testvm_ports meta skuid >= {UID_MIN} reject\n"
        f"        ip6 daddr ::1 tcp dport @testvm_ports meta skuid >= {UID_MIN} reject\n"
        if testvm_uid is not None else "")
    # Before the system-uid accept, like the build users: kosher-testvm is
    # below UID_MIN, and everything it sends is a guest's.
    testvm_jump = (f"        meta skuid {testvm_uid} jump test_vm\n"
                   if testvm_uid is not None else "")
    vmap_entries = ", ".join(
        f"{elem} : jump {MODE_CHAINS[u.mode]}"
        for u in sorted(policy.effective_users(), key=lambda u: u.uid)
        for elem in owner(u.uid)
    )
    vmap_rule = f"        meta skuid vmap {{ {vmap_entries} }}\n" if vmap_entries else ""

    # Filtered mode: send this user's web traffic into the local mitmproxy,
    # which decrypts it so URL rules can be applied.
    ports = mitm_ports(policy)
    by_uid = {u.uid: u for u in policy.effective_users()}
    if ports and mitm_uid is not None:
        # One rule per user: the destination port IS the user's identity to
        # the proxy (see mitm_ports). EVERY TCP port is redirected, not
        # only 80 and 443: web on 8080 or 8443 is still web, and a port
        # that is not redirected is a port that is not read. The
        # exceptions are 53 (the resolver's, redirected above), the named
        # non-web protocols, the server-first ones (refused in the mode
        # chain rather than left to hang in the proxy), Syncthing's (let
        # out for its own service and refused for everything else in the
        # output chain) and the account's own extra ports.
        web_redirect = "".join(
            (f"        meta skuid {owner_match(uid)} tcp dport != {{ {_ports(53, *DIRECT_TCP_PORTS, *SERVER_FIRST_TCP_PORTS, *SYNCTHING_TCP, *_extras(by_uid.get(uid)))} }} "
             if by_uid[uid].mode in INSPECTED_MODES else
             f"        meta skuid {owner_match(uid)} tcp dport {{ 80, 443 }} ")
            + f"redirect to :{port}\n"
            + ("" if by_uid[uid].mode in INSPECTED_MODES else
               # A hotel's sign-in page on another port, while one is open.
               f"        meta skuid {owner_match(uid)} ip daddr . tcp dport @portal4 "
               f"redirect to :{port}\n")
            for uid, port in ports.items())
    else:
        web_redirect = ""

    # Per-account exceptions, before the mode dispatch: the extra ports an
    # administrator granted, and the accounts whose video calls are off.
    supervised = [u for u in policy.effective_users() if u.mode in ("filtered", "dnsfilter")]
    extra_ports = "".join(
        f"        meta skuid {owner_match(u.uid)} tcp dport {{ {_ports(*u.extra_ports)} }} accept\n"
        for u in supervised if u.extra_ports)
    per_user = ""
    # Git over SSH to the major hosts for the accounts with developer
    # tools on — to those addresses only, never port 22 at large.
    # Whitelist accounts too: the hosts are the same few, and git is what
    # developer tools are for.
    git_ssh = sorted(u.uid for u in policy.developer_accounts()
                     if u.mode not in UNFILTERED_MODES)
    if git_ssh:
        elems = ", ".join(e for uid in git_ssh for e in owner(uid))
        per_user += (
            f"        meta skuid {{ {elems} }} ip daddr @git4 tcp dport {GIT_SSH_PORT} accept\n"
            f"        meta skuid {{ {elems} }} ip6 daddr @git6 tcp dport {GIT_SSH_PORT} accept\n")
    # SSH to other machines (#257): the account's listed machines, in sets
    # of its own, or anywhere. Before the mode dispatch, like the extra
    # ports; an unfiltered account has it open anyway, and one with no
    # internet has nothing.
    ssh_sets = ""
    # A listed machine on a port other than 22 is let past the proxy
    # redirect (dns_redirect), which takes every port but a few: that
    # machine's port only, so the same port anywhere else is still read.
    ssh_nat = ""
    for u in sorted(policy.effective_users(), key=lambda u: u.uid):
        if u.mode in UNFILTERED_MODES or u.mode == "none":
            continue
        if u.ssh_anywhere:
            per_user += f"        meta skuid {owner_match(u.uid)} tcp dport {SSH_PORT} accept\n"
            continue
        for port in ssh_ports(u.ssh_hosts):
            s4, s6 = ssh_set_names(u.uid, port)
            e4, e6 = ssh_set_elements(u.ssh_hosts, port)
            ssh_sets += (f"    # SSH machines of uid {u.uid} on port {port}: the listed addresses\n"
                         f"    # and ranges, and the listed names as dnsmasq resolves them.\n"
                         + _set_block(s4, "ipv4_addr", e4, interval=True) + "\n"
                         + _set_block(s6, "ipv6_addr", e6, interval=True) + "\n")
            per_user += (
                f"        meta skuid {owner_match(u.uid)} ip daddr @{s4} tcp dport {port} accept\n"
                f"        meta skuid {owner_match(u.uid)} ip6 daddr @{s6} tcp dport {port} accept\n")
            if port != SSH_PORT:
                ssh_nat += (
                    f"        meta skuid {owner_match(u.uid)} ip daddr @{s4} tcp dport {port} accept\n"
                    f"        meta skuid {owner_match(u.uid)} ip6 daddr @{s6} tcp dport {port} accept\n")
    # Syncthing (#213), ahead of everything else per account: its ports
    # are open to the account's own Syncthing service — the socket's
    # cgroup is that unit's, which kosherd adds to @syncthing_out while
    # the service runs — and to nothing else the account runs, extra
    # ports and video calls included. Global discovery and the relay
    # list are pinned HTTPS, so the service reaches them on 443 directly,
    # at the addresses dnsmasq resolved for those names only (@st4/@st6).
    st_users = st.users(policy)
    st_uids = ", ".join(str(u.uid) for u in sorted(st_users, key=lambda u: u.uid))
    st_match = (f"meta skuid {{ {st_uids} }} {SYNCTHING_CGROUP} @{st.SET_OUT}"
                if st_uids else "")
    syncthing_rules = (
        f"        {st_match} tcp dport {{ {_ports(*SYNCTHING_TCP)} }} accept\n"
        f"        {st_match} udp dport {{ {_ports(*SYNCTHING_UDP)} }} accept\n"
        f"        {st_match} ip daddr @st4 tcp dport 443 accept\n"
        f"        {st_match} ip6 daddr @st6 tcp dport 443 accept\n"
        if st_match else "")
    held = sorted(u.uid for u in policy.effective_users() if u.mode not in UNFILTERED_MODES)
    if held:
        elems = ", ".join(e for uid in held for e in owner(uid))
        syncthing_rules += (
            f"        meta skuid {{ {elems} }} tcp dport {{ {_ports(*SYNCTHING_TCP)} }} reject\n"
            f"        meta skuid {{ {elems} }} udp dport {{ {_ports(*SYNCTHING_UDP)} }} reject\n")
    per_user = syncthing_rules + per_user
    # Its discovery on 443 is not redirected into the proxy either.
    syncthing_nat = (
        f"        {st_match} ip daddr @st4 tcp dport 443 return\n"
        f"        {st_match} ip6 daddr @st6 tcp dport 443 return\n"
        if st_match else "")
    # Its web page, on loopback, is its owner's: closed to every other
    # account (loopback is otherwise open to all).
    gui_ports = syncthing.get("gui", {}) or {}
    syncthing_gui = "".join(
        f"        ip daddr 127.0.0.0/8 tcp dport {int(port)} meta skuid != {owner_match(int(uid))} "
        f"meta skuid >= {UID_MIN} reject\n"
        for uid, port in sorted(gui_ports.items()))
    # devenv's local proxy (devenvproxy.py): each developer account's pair,
    # like the Syncthing page, is its own on loopback; another account on
    # the computer does not reach somebody's dev servers through it.
    devenv_guard = "".join(
        f"        ip daddr 127.0.0.0/8 tcp dport {{ {http}, {https} }} "
        f"meta skuid != {owner_match(u.uid)} meta skuid >= {UID_MIN} reject\n"
        for u in sorted(policy.developer_accounts(), key=lambda u: u.uid)
        for http, https in [devenvproxy.ports(u.uid)])
    # ...and its own visits to http://web.demo.localhost, port 80 or 443 on
    # loopback, go to that pair: devenv listens high, without sudo, and the
    # address needs no port. Only the owner's own connections are turned;
    # another account's to port 80 find nothing there.
    devenv_redirect = "".join(
        f"        meta skuid {owner_match(u.uid)} ip daddr 127.0.0.0/8 tcp dport 80 "
        f"redirect to :{http}\n"
        f"        meta skuid {owner_match(u.uid)} ip daddr 127.0.0.0/8 tcp dport 443 "
        f"redirect to :{https}\n"
        for u in sorted(policy.developer_accounts(), key=lambda u: u.uid)
        for http, https in [devenvproxy.ports(u.uid)])
    # Devices on the home network reaching the service, for the accounts
    # whose administrator allowed it: from the LAN ranges only, to the
    # account's listening port and local discovery, and only into a
    # socket of an allowed Syncthing service (@syncthing_lan). Nothing
    # from the internet, ever.
    listen_ports = syncthing.get("listen", {}) or {}
    lan_users = [u for u in st_users if u.syncthing_lan]
    if lan_users:
        ports_in = sorted({int(listen_ports.get(u.uid, st.LISTEN_PORT_BASE)) for u in lan_users})
        lan_match = f"{SYNCTHING_CGROUP} @{st.SET_LAN}"
        lan6 = ", ".join(LAN6)
        syncthing_in = (
            "        # Syncthing, from the home network only (#213).\n"
            f"        ip saddr @lan4 tcp dport {{ {_ports(*ports_in)} }} {lan_match} accept\n"
            f"        ip saddr @lan4 udp dport {{ {_ports(st.DISCOVERY_PORT, *ports_in)} }} {lan_match} accept\n"
            f"        ip6 saddr {{ {lan6} }} tcp dport {{ {_ports(*ports_in)} }} {lan_match} accept\n"
            f"        ip6 saddr {{ {lan6} }} udp dport {{ {_ports(st.DISCOVERY_PORT, *ports_in)} }} {lan_match} accept\n")
    else:
        syncthing_in = ""
    no_video = sorted(u.uid for u in supervised if not u.video_calls)
    if no_video:
        elems = [e for uid in no_video for e in owner(uid)]
        per_user += (f"        meta skuid {{ {', '.join(elems)} }} "
                     f"udp dport >= {UDP_HIGH} reject\n")

    # dnsfilter accounts are sent to their own resolver, which holds their
    # category blocks. Ahead of the loopback returns: a query aimed at
    # 127.0.0.1:53 would otherwise reach the family resolver, which has none.
    dnsfiltered = sorted(u.uid for u in policy.effective_users()
                         if u.mode == "dnsfilter")
    if dnsfiltered:
        uids = ", ".join(e for uid in dnsfiltered for e in owner(uid))
        dnsfilter_dns = "".join(
            f"        meta skuid {{ {uids} }} {proto} dport 53 redirect to :{DNSFILTER_DNS_PORT}\n"
            for proto in ("udp", "tcp"))
    else:
        dnsfilter_dns = ""

    # Unfiltered users are sent to the plain resolver, so the safe-search
    # answers the filtered resolver hands out do not reach them.
    unfiltered = sorted(u.uid for u in policy.effective_users()
                        if u.mode in UNFILTERED_MODES)
    if unfiltered:
        uids = ", ".join(e for uid in unfiltered for e in owner(uid))
        open_dns = (
            f"        meta skuid {{ {uids} }} udp dport 53 redirect to :{OPEN_DNS_PORT}\n"
            f"        meta skuid {{ {uids} }} tcp dport 53 redirect to :{OPEN_DNS_PORT}\n"
        )
    else:
        open_dns = ""
    dnsfilter_tcp = _ports(*DIRECT_TCP_PORTS)
    testvm_tcp = _ports(*TEST_VM_TCP_PORTS, *DIRECT_TCP_PORTS)
    mitm_exempt = f", {mitm_uid}" if mitm_uid is not None else ""
    search_exempt = f", {search_uid}" if search_uid is not None else ""
    # Loopback is otherwise wide open (see the output chain), which is what
    # lets a user reach the search page at all — so the backend is closed
    # by name here rather than left to the general rules.
    backend_guard = (
        f'        oif "lo" tcp dport {SEARCH_BACKEND_PORT} '
        f"meta skuid >= {UID_MIN} reject\n"
        if search_uid is not None else "")
    # The plain resolver on 5354 answers unfiltered accounts and nobody else
    # (#127). Loopback is never redirected and nothing guarded that port, so
    # a dns-filtered account could ask it directly and get unfiltered
    # answers. Matched by loopback ADDRESS, not interface: an unfiltered
    # account's own queries arrive here redirected, with 127.0.0.1 as their
    # destination but the original route's interface (see below).
    open_dns_guard = "".join(
        f"        meta skuid {owner_match(uid)} ip daddr 127.0.0.0/8 {proto} dport {OPEN_DNS_PORT} accept\n"
        for uid in unfiltered for proto in ("udp", "tcp")
    ) + "".join(
        f"        ip daddr 127.0.0.0/8 {proto} dport {OPEN_DNS_PORT} meta skuid >= {UID_MIN} reject\n"
        f"        ip6 daddr ::1 {proto} dport {OPEN_DNS_PORT} meta skuid >= {UID_MIN} reject\n"
        for proto in ("udp", "tcp")
    )

    # Loopback listeners carry an identity. Directly visiting somebody
    # else's port must not let an account borrow that person's policy.
    proxy_guard = "".join(
        f"        ip daddr 127.0.0.0/8 tcp dport {port} meta skuid != {{ 0, {', '.join(owner(uid))} }} reject\n"
        f"        ip6 daddr ::1 tcp dport {port} meta skuid != {{ 0, {', '.join(owner(uid))} }} reject\n"
        for uid, port in ports.items())
    if build_gid is not None:
        proxy_guard += (f"        ip daddr 127.0.0.0/8 tcp dport {BUILDER_PORT} "
                        f"meta skgid != {build_gid} meta skuid != 0 reject\n"
                        f"        ip6 daddr ::1 tcp dport {BUILDER_PORT} "
                        f"meta skgid != {build_gid} meta skuid != 0 reject\n")
    if channel_search_uid is not None:
        proxy_guard += (
            f"        ip daddr 127.0.0.0/8 tcp dport {CHANNEL_SEARCH_PORT} "
            f"meta skuid != {{ 0, {channel_search_uid} }} reject\n"
            f"        ip6 daddr ::1 tcp dport {CHANNEL_SEARCH_PORT} "
            f"meta skuid != {{ 0, {channel_search_uid} }} reject\n")
    held_lan = [u for u in policy.effective_users() if u.mode not in UNFILTERED_MODES]
    lan_guard = ""
    if held_lan:
        elems = ", ".join(e for u in held_lan for e in owner(u.uid))
        lan_guard = (f"        meta skuid {{ {elems} }} ip daddr @lan4 reject\n"
                     f"        meta skuid {{ {elems} }} ip daddr {{ 100.64.0.0/10, 224.0.0.0/4, 240.0.0.0/4 }} reject\n"
                     f"        meta skuid {{ {elems} }} ip6 daddr {{ {', '.join((*LAN6, 'ff00::/8'))} }} reject\n")

    # Only NEW direct flows receive this revision. Never refresh an old
    # connection's mark: doing so would let established traffic outlive a
    # policy change. Loopback/proxy traffic is handled before these rules.
    generation = policy.revision + 1
    if not 0 < generation < 2**32:
        raise ValueError("policy revision exceeds connection-mark capacity")
    direct_marks = "".join(
        f"        meta skuid {owner_match(u.uid)} ct state new ct mark set {generation} ct label set {DIRECT_LABEL}\n"
        for u in policy.effective_users())

    return f"""#!/usr/sbin/nft -f
# Rendered by kosherd from policy revision {policy.revision}. DO NOT EDIT.

table {TABLE}
delete table {TABLE}

table {TABLE} {{
{_set_block("wl4", "ipv4_addr")}
{_set_block("wl6", "ipv6_addr")}
{_set_block("sys4", "ipv4_addr")}
{_set_block("sys6", "ipv6_addr")}
    # The git hosts' addresses (GIT_SSH_HOSTS), filled by dnsmasq.
{_set_block("git4", "ipv4_addr")}
{_set_block("git6", "ipv6_addr")}
{ssh_sets}    # Syncthing's discovery servers and relay list (syncthing.HOSTS),
    # filled by dnsmasq, and the cgroups of the Syncthing services that may
    # use its ports, filled by kosherd once each service runs (syncthing.py).
{_set_block("st4", "ipv4_addr")}
{_set_block("st6", "ipv6_addr")}
    set {st.SET_OUT} {{
        typeof {SYNCTHING_CGROUP};
    }}
    set {st.SET_LAN} {{
        typeof {SYNCTHING_CGROUP};
    }}
{_set_block("doh4", "ipv4_addr", doh_block4, interval=True)}
{_set_block("doh6", "ipv6_addr", DEFAULT_DOH_BLOCK6, interval=True)}
{_set_block("lan4", "ipv4_addr", LAN4, interval=True)}
    # Every address the dnsfilter resolver handed out (its nftset=/#/ line),
    # and the safe-search addresses it answers from its own records, which
    # dnsmasq does not add to a set.
{_set_block("dns4", "ipv4_addr", SAFESEARCH_ELEMENTS)}
{_set_block("dns6", "ipv6_addr")}
    # A Wi-Fi network's sign-in page on a port that is not 80 or 443, while
    # the network waits for a sign-in (wifiportal.py). Still read by the proxy.
    set portal4 {{
        type ipv4_addr . inet_service;
        flags timeout;
    }}
    # Test machines' forwarded SSH ports, and which account each belongs
    # to (#307). Filled by kosherd as sessions start (testvm.py).
    set testvm_ports {{
        typeof tcp dport;
    }}
    set testvm_fwd {{
        typeof tcp dport . meta skuid;
    }}
    set testvm_host {{
        typeof tcp dport;
    }}
    # UIDs granted a temporary captive-portal window (element timeout).
{_set_block("captive", "uid", timeout=True)}
    # Same uid/timeouts, typed as marks so INPUT can look up the conntrack
    # owner without a local socket uid. SetCaptiveMode updates both atomically.
{_set_block("captive_marks", "mark", timeout=True)}

    chain dns_redirect {{
        type nat hook output priority dstnat; policy accept;
        # Loopback is nobody's business but the machine's: a dev server or a
        # local service on any port — 443 included — is never redirected,
        # except a developer's own 80 and 443 to devenv's proxy (devenvproxy.py).
{devenv_redirect}{dnsfilter_dns}{testvm_dns}        oif "lo" return
        ip daddr 127.0.0.0/8 return
        ip6 daddr ::1 return
        # Never redirect the resolver's or the proxy's own traffic, or they
        # would loop back into themselves.
        meta skuid {{ 0, {dns_uid}{mitm_exempt}{search_exempt} }} return
{channel_redirect}{build_redirect}{open_dns}        udp dport 53 redirect to :53
        tcp dport 53 redirect to :53
        # DNS still goes to the local resolver above. A portal's HTTP/TLS
        # must reach the portal itself, including one on the local network.
        meta skuid @captive tcp dport {{ 80, 443 }} return
{syncthing_nat}{ssh_nat}{web_redirect}    }}

    chain output {{
        type filter hook output priority filter; policy accept;
{channel_guard}{build_loopback}{testvm_loopback}{proxy_guard}{backend_guard}{open_dns_guard}{syncthing_gui}{devenv_guard}{testvm_fwd}        oif "lo" accept
        # A packet the nat rules just redirected (DNS to the resolver, web to
        # the proxy) already has a loopback DESTINATION here, but this hook
        # still sees the interface of its original route — so `oif "lo"`
        # above misses it. Matched by address, or every redirected query and
        # page would fall through to the per-mode reject below. It did.
        ip daddr 127.0.0.0/8 accept
        ip6 daddr ::1 accept
        # Continuation of already-permitted connections (incl. the reply side
        # of inbound ones, e.g. an admin ssh session). A filtered user cannot
        # INITIATE anything with this: their first SYN/datagram is dispatched
        # below and rejected before any conntrack entry goes ESTABLISHED.
        # Expiry also closes connections opened during the window, before
        # the established shortcut can keep a long-lived stream alive.
        ct label {CAPTIVE_LABEL} ct mark != @captive_marks reject
        meta skuid @captive tcp dport {{ 80, 443 }} ct mark set meta skuid ct label set {CAPTIVE_LABEL} accept
        ct label {DIRECT_LABEL} ct mark != {generation} reject
{direct_marks}        ct state established,related accept
{nix_build}{testvm_jump}        meta skuid < {UID_MIN} accept
        # Kernel-generated IPv6 neighbor discovery has no socket UID.
        # Without this, even root cannot discover a next-hop neighbor.
        # Only on-link control messages; this host sends no router adverts.
        ip6 hoplimit 255 icmpv6 type {{ nd-neighbor-solicit, nd-neighbor-advert, nd-router-solicit }} icmpv6 code 0 accept
        # LAN basics every mode keeps: DHCP, mDNS, printing.
        jump local_services
{per_user}{lan_guard}{extra_ports}{vmap_rule}        # Unknown human users: fail closed.
        jump mode_none
    }}

    # Inbound: nothing initiates toward this machine except LAN basics.
    # (Closes the "user runs a listener, accomplice connects in" hole —
    # per-UID matching is impossible on input, so inbound is simply shut.)
    chain input {{
        type filter hook input priority filter; policy drop;
        iif "lo" accept
        # A controlled peer must not keep delivering bytes after expiry,
        # even if it ignores the lack of acknowledgements from this host.
        ct label {CAPTIVE_LABEL} ct mark != @captive_marks drop
        ct label {DIRECT_LABEL} ct mark != {generation} drop
        ct state established,related accept
        ct state invalid drop
        meta l4proto {{ icmp, ipv6-icmp }} accept
        udp dport {{ 68, 546 }} accept
        udp dport 5353 accept
{syncthing_in}        # SSH sign-in: sshd runs only for a dev disk's root key or an account
        # with "Sign in over SSH" on, and takes keys only (sshin.py).
        tcp dport 22 accept
    }}

    # LAN-only services every mode keeps: DHCP, mDNS, printing.
    chain local_services {{
        udp dport {{ 67, 68 }} accept
        ip daddr 224.0.0.251 udp dport 5353 accept
        ip6 daddr ff02::fb udp dport 5353 accept
        ip daddr @lan4 udp dport 5353 accept
        ip daddr @lan4 tcp dport {{ 631, 9100 }} accept
    }}

    chain mode_none {{
        reject
    }}

    chain mode_whitelist {{
        jump evasion_block
        # HTTP Host / TLS SNI are checked by the account's proxy listener.
        # No shared-address exception: the system list belongs to services.
        reject
    }}

    chain nix_build {{
        # A Nix build fetching its source. Its 80 and 443 were redirected to
        # the builders' proxy listener above and accepted on loopback; what
        # still arrives here is anything else, and a build needs nothing
        # else. (The daemon's own downloads from the binary cache run as
        # root, from substituters only root can name.)
        jump evasion_block
        reject
    }}

    chain mode_dnsfilter {{
        # No proxy here, so the web is 80 and 443, plus the named non-web
        # protocols; other TCP is refused, not left unread. Only to an
        # address the account's resolver handed out (#189): a typed address,
        # an app with its own resolver or a shared hosts list would step
        # around every block DNS makes. Never to the home network (#192):
        # what an account may use there is the local services (DHCP, mDNS,
        # printing), let through before this chain.
        jump evasion_block
        meta l4proto {{ icmp, ipv6-icmp }} accept
        ip daddr @lan4 reject
        ip6 daddr {{ {", ".join(LAN6)} }} reject
        ip daddr @dns4 tcp dport {{ {dnsfilter_tcp} }} accept
        ip6 daddr @dns6 tcp dport {{ {dnsfilter_tcp} }} accept
        # A name on a whitelist, the system list or the git hosts resolves
        # into those sets instead: dnsmasq feeds the most specific nftset=
        # line only.
        ip daddr @wl4 tcp dport {{ {dnsfilter_tcp} }} accept
        ip6 daddr @wl6 tcp dport {{ {dnsfilter_tcp} }} accept
        ip daddr @sys4 tcp dport {{ {dnsfilter_tcp} }} accept
        ip6 daddr @sys6 tcp dport {{ {dnsfilter_tcp} }} accept
        ip daddr @git4 tcp dport {{ {dnsfilter_tcp} }} accept
        ip6 daddr @git6 tcp dport {{ {dnsfilter_tcp} }} accept
        ip daddr @st4 tcp dport {{ {dnsfilter_tcp} }} accept
        ip6 daddr @st6 tcp dport {{ {dnsfilter_tcp} }} accept
        udp dport {{ {_ports(*UDP_LOW_ALLOWED)} }} accept
        udp dport >= {UDP_HIGH} accept
        reject
    }}

    chain test_vm {{
        # A KosherOS test machine's network (#307): see TEST_VM_TCP_PORTS.
        # The web, mail and the git hosts' SSH, at addresses the dnsfilter
        # resolver handed out; never the home network or the tailnet.
        jump evasion_block
        meta l4proto {{ icmp, ipv6-icmp }} accept
        ip daddr @lan4 reject
        ip daddr {{ 100.64.0.0/10, 224.0.0.0/4, 240.0.0.0/4 }} reject
        ip6 daddr {{ {", ".join((*LAN6, "ff00::/8", *TAILNET_RANGES6))} }} reject
        ip daddr @dns4 tcp dport {{ {testvm_tcp} }} accept
        ip6 daddr @dns6 tcp dport {{ {testvm_tcp} }} accept
        ip daddr @wl4 tcp dport {{ {testvm_tcp} }} accept
        ip6 daddr @wl6 tcp dport {{ {testvm_tcp} }} accept
        ip daddr @sys4 tcp dport {{ {testvm_tcp} }} accept
        ip6 daddr @sys6 tcp dport {{ {testvm_tcp} }} accept
        ip daddr @git4 tcp dport {{ {testvm_tcp}, {GIT_SSH_PORT} }} accept
        ip6 daddr @git6 tcp dport {{ {testvm_tcp}, {GIT_SSH_PORT} }} accept
        ip daddr @st4 tcp dport {{ {testvm_tcp} }} accept
        ip6 daddr @st6 tcp dport {{ {testvm_tcp} }} accept
        udp dport {{ {_ports(*UDP_LOW_ALLOWED)} }} accept
        udp dport >= {UDP_HIGH} accept
        reject
    }}

    chain mode_filtered {{
        # Every TCP port this account opens was redirected into its proxy
        # listener (dns_redirect) and accepted on loopback above, except the
        # named non-web protocols, which pass here directly. Anything else
        # reaching this chain is refused: default-deny, by construction.
        jump evasion_block
        meta l4proto {{ icmp, ipv6-icmp }} accept
        tcp dport {{ {_ports(*DIRECT_TCP_PORTS)} }} accept
        udp dport {{ {_ports(*UDP_LOW_ALLOWED)} }} accept
        udp dport >= {UDP_HIGH} accept
        reject
    }}

    # No filtering at all: an adult's own machine. Evasion blocking would be
    # pointless here — there is nothing to evade.
    chain mode_unfiltered {{
        accept
    }}

    chain evasion_block {{
        tcp dport 853 reject
        udp dport 853 reject
        udp dport 443 reject
        ip daddr @doh4 reject
        ip6 daddr @doh6 reject
    }}
}}
"""
