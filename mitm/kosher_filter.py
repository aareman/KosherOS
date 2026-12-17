"""POM OS mitmproxy addon: per-user URL filtering.

Runs inside mitmproxy in transparent mode. nftables redirects the web
traffic of users in "inspect" mode here (see kosherd/nft.py), so every
request arrives with its real destination recoverable and, after TLS
interception, its full URL visible.

Which user made a request is not carried in the packet, so we look the
client's source port up in /proc/net/tcp{,6} to find the owning uid — the
same trick tools like `ss -p` use. That uid selects the rule set.

The proxy runs unprivileged and never reads the policy itself. kosherd
renders just the URL rules into /var/lib/kosher-mitm/rules.json (uid ->
rules) for it; the file is re-read whenever its mtime changes, so policy
edits take effect without a restart.
"""

from __future__ import annotations

import asyncio
import socket
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from mitmproxy import http

import sys
import time

try:
    from kosherd import categories as categories_mod
    from kosherd.ai_proxy import AIFilter
    from kosherd import content as content_mod
    from kosherd import elementfilter as elementfilter_mod
    from kosherd import imageedit as imageedit_mod
    from kosherd import language as language_mod
    from kosherd import accessreq as accessreq_mod
    from kosherd import buildsources as buildsources_mod
    from kosherd import activity as activity_mod
    from kosherd import calm as calm_mod
    from kosherd import search as search_mod
    from kosherd import siterules as siterules_mod
    from kosherd import suggest as suggest_mod
    from kosherd import usage as usage_mod
    from kosherd import videocheck as videocheck_mod
    from kosherd import vision as vision_mod
    from kosherd import webguard
    from kosherd.uidmap import UidLookup
    from kosherd.urlrules import BLOCK, BYPASS, PICTURES, decide, parse_rules
except ImportError:  # pragma: no cover - only when interpreters differ
    # mitmproxy may run under a different interpreter than the one kosherd
    # is installed for. Discover site-packages instead of hardcoding a
    # version: the image moved from Python 3.13 to 3.14 and a pinned path
    # silently rotted.
    import glob

    sys.path.extend(sorted(glob.glob("/usr/lib/python3.*/site-packages")))
    from kosherd import categories as categories_mod
    from kosherd.ai_proxy import AIFilter
    from kosherd import content as content_mod
    from kosherd import elementfilter as elementfilter_mod
    from kosherd import imageedit as imageedit_mod
    from kosherd import language as language_mod
    from kosherd import accessreq as accessreq_mod
    from kosherd import buildsources as buildsources_mod
    from kosherd import activity as activity_mod
    from kosherd import calm as calm_mod
    from kosherd import search as search_mod
    from kosherd import siterules as siterules_mod
    from kosherd import suggest as suggest_mod
    from kosherd import usage as usage_mod
    from kosherd import videocheck as videocheck_mod
    from kosherd import vision as vision_mod
    from kosherd import webguard
    from kosherd.uidmap import UidLookup
    from kosherd.urlrules import BLOCK, BYPASS, PICTURES, decide, parse_rules

RULES_PATH = Path("/var/lib/kosher-mitm/rules.json")
log = logging.getLogger("kosher-filter")

# The reserved path the block page posts to. It is RELATIVE on purpose:
# posting to a local http:// address from a page the browser considers
# https is mixed content, which browsers refuse. Staying on the blocked
# site's own origin keeps the scheme, and the proxy answers the request
# itself — nothing is ever forwarded to the site.
REQUEST_PATH = "/__kosheros__/request"
# The page filter (kosher_page.js, beside this file): what the proxy
# cannot see, the page shows it. Served on every host, cacheable for a
# day, injected into every page the proxy filters; the words it matches
# with and the judgement it asks for come back from the same two lists
# and the same scorer, on the page's own origin, never forwarded.
SCRIPT_PATH = "/__kosheros__/filter.js"
WORDS_PATH = "/__kosheros__/words.json"
JUDGE_PATH = "/__kosheros__/judge"
IMAGE_STATUS_PATH = "/__kosheros__/image-status"
# The calm filter (kosher_calm.js, beside this file): the calmer versions
# of the addictive sites (#179). Served on every host like the page
# filter, injected into the pages of the sites an account calms, and the
# heartbeats it sends back are what the daily budget counts.
CALM_SCRIPT_PATH = "/__kosheros__/calm.js"
CALM_BEAT_PATH = "/__kosheros__/calm-beat"
CALM_SCRIPT = Path(__file__).with_name("kosher_calm.js")
# Where the per-day budgets accumulate, so a proxy restart — which every
# policy apply causes — does not hand the time back.
CALM_TIME_PATH = Path("/var/lib/kosher-mitm/calm-time.json")
# One heartbeat may credit at most this many seconds, whatever the page
# claims: the script beats far more often.
CALM_BEAT_MAX_SECONDS = 120
CALM_TIME_FLUSH_SECONDS = 30
# The token each page gets with its script, sent back on every call.
PAGE_TOKEN_HEADER = "X-KosherOS-Page"
JUDGE_CALLS_PER_MINUTE = 120
PAGE_SCRIPT = Path(__file__).with_name("kosher_page.js")
# What a page may send to be judged at once; the script batches to this.
MAX_JUDGED_BYTES = 200_000

BLOCK_STYLE = """
 body { font-family: system-ui, sans-serif; background:#291120; color:#ffe4df;
        display:flex; min-height:100vh; align-items:center; justify-content:center;
        margin:0; }
 .card { max-width:32rem; padding:2.5rem; background:#381729; border-radius:1rem;
         box-shadow:0 20px 60px rgba(0,0,0,.45); }
 h1 { margin:0 0 .5rem; font-size:1.5rem; }
 p { line-height:1.6; color:#ebc9d4; }
 code { background:#291120; padding:.15rem .4rem; border-radius:.3rem;
        color:#ffafc5; word-break:break-all; }
 form { margin-top:1.5rem; display:flex; flex-direction:column; gap:.6rem; }
 input, button { font:inherit; padding:.6rem .8rem; border-radius:.5rem;
        border:1px solid #6a2b48; }
 input { background:#291120; color:#ffe4df; }
 button { background:#ff96af; color:#291120; border:0; cursor:pointer;
        font-weight:600; }
"""

BLOCK_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Blocked — POM OS</title>
<style>{style}</style></head>
<body><div class="card">
  <h1>This page is blocked</h1>
  <p>POM OS blocked <code>{url}</code>{because}.</p>
  <p>If you need this page, you can ask the administrator of this
     computer for it. Nothing changes until they say yes.</p>
  <form method="post" action="{request_path}">
    <input type="hidden" name="url" value="{url}">
    <input type="hidden" name="why" value="{why}">
    <input type="text" name="note" maxlength="200"
           placeholder="Why do you need it? (optional)">
    <button type="submit">Ask for this page</button>
  </form>
</div></body></html>
"""

ASKED_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Asked — POM OS</title>
<style>{style}</style></head>
<body><div class="card">
  <h1>{heading}</h1>
  <p>{message}</p>
</div></body></html>
"""


# Every connection that reaches this proxy belongs to a FILTERED user:
# nftables redirects only their web traffic here. So a uid we have no rules
# for is never "some other user" — it is a filtered user whose policy has
# not reached us yet (the rules file missing or stale, a just-created
# account, or a source-port lookup that lost a race). Serving that as the
# open web is the failure the first family test hit: an account shows as
# filtered and filters nothing. We fail CLOSED to a safe floor instead.
def is_bare_address(host: str | None) -> bool:
    """True when the request names an address rather than a site — or
    nothing at all, which transparent mode reports as the destination
    address when a connection carries no SNI and no Host.

    Every list the filter judges by is a list of NAMES. An address has no
    category, so a request made by address used to be judged by nothing
    and let through; that was finding F3 of the security review (#33).
    """
    # Share canonicalization with name-only modes: legacy IPv4 spellings
    # and Unicode forms that IDNA turns into addresses are not DNS names.
    return not webguard.hostname((host or "").strip().strip("[]"))


def host_in(host: str | None, names) -> bool:
    """Whether `host` is one of `names`: "example.org" is that host only,
    "*.example.org" the domain and every host under it."""
    host = (host or "").lower().rstrip(".")
    if not host:
        return False
    for name in names:
        if name.startswith("*."):
            base = name[2:]
            if host == base or host.endswith("." + base):
                return True
        elif host == name:
            return True
    return False


# The Nix build users' entry in the rules file is keyed "builder", not by a
# uid: the firewall sends their web to their own listener (#123), and the
# proxy judges it as this one identity.
BUILDER_UID = -2
CHANNEL_SEARCH_UID = -3
# A hotel's sign-in page opened by an account that may only open approved
# sites (#352). The network picks the name of that page, so it is read in
# full and held to the fail-closed floor, not passed through by name.
PORTAL_UID = -4
# The names a Wi-Fi network's sign-in page uses, while one is open
# (kosherd/wifiportal.py).
PORTAL_PATH = Path("/var/lib/kosher-mitm/wifi-sign-in.json")


def _fail_closed_entry() -> dict:
    try:
        blocked = list(categories_mod.DEFAULT_BLOCKED)
    except Exception:  # noqa: BLE001 - categories module unavailable
        blocked = ["adult", "gambling", "dating", "malware", "proxy"]
    return {"rules": [], "blocked_categories": blocked,
            "media_level": "immodest", "cover_style": "frost",
            "language_filter": "substitute",
            "youtube": {"restrict": "strict"}, "calm": {}}



def _sd_notify(message: str) -> bool:
    """Send one sd_notify message, if systemd gave us a socket."""
    import socket

    address = os.environ.get("NOTIFY_SOCKET", "")
    if not address:
        return False
    if address.startswith("@"):
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC) as sock:
            sock.connect(address)
            sock.sendall(message.encode())
        return True
    except OSError:
        return False


def _watchdog_interval() -> float:
    """Seconds between watchdog pings: a third of WatchdogSec=, or 0 when
    systemd is not watching this process."""
    try:
        usec = int(os.environ.get("WATCHDOG_USEC", "0"))
        pid = int(os.environ.get("WATCHDOG_PID", str(os.getpid())))
    except ValueError:
        return 0.0
    if usec <= 0 or pid != os.getpid():
        return 0.0
    return usec / 3 / 1_000_000


class PolicyCache:
    """Per-uid rules, reloaded when kosherd rewrites the rules file.

    Unknown uids do not get an empty policy — they get the fail-closed
    floor, because everything here is a filtered user (see above).
    """

    def __init__(self, path: Path = RULES_PATH):
        self.path = path
        self._mtime = 0.0
        self._known: set[int] = set()
        self._by_port: dict[int, int] = {}
        self._rules: dict[int, list] = {}
        self._modes: dict[int, str] = {}
        self._allowed_hosts: dict[int, tuple] = {}
        self._lan_hosts: dict[int, tuple] = {}
        self._blocked: dict[int, list] = {}
        self._media: dict[int, str] = {}
        self._cover: dict[int, str] = {}
        self._ai_off: set[int] = set()
        self._language: dict[int, str] = {}
        self._youtube: dict[int, dict] = {}
        self._calm: dict[int, dict] = {}
        self._system_allowed: dict[int, tuple] = {}
        self._build_developers: list[dict] | None = None
        self._fallback = _fail_closed_entry()
        self._portal_path = path.with_name(PORTAL_PATH.name)
        self._portal_stamp: int | None = None
        self._portal_hosts: frozenset = frozenset()
        self._portal_until = 0.0

    def portal_hosts(self) -> frozenset:
        """The names and addresses of the sign-in page of the Wi-Fi this
        computer is on; none once the internet answers, or once kosherd
        has stopped renewing them."""
        try:
            stamp = self._portal_path.stat().st_mtime_ns
            if stamp != self._portal_stamp:
                doc = json.loads(self._portal_path.read_text())
                self._portal_hosts = frozenset(str(h).lower() for h in doc.get("hosts", ()))
                self._portal_until = float(doc.get("until", 0))
                self._portal_stamp = stamp
        except (OSError, ValueError, TypeError, AttributeError):
            self._portal_stamp, self._portal_hosts = None, frozenset()
        return self._portal_hosts if time.time() < self._portal_until else frozenset()

    def uid_for_listener_port(self, port: int | None) -> int | None:
        """Whose traffic arrives on this port. kosherd gives every filtered
        user their own port and redirects them to it, so this is the whole
        identification — no socket table, nothing to race."""
        self._refresh()
        return self._by_port.get(port) if port is not None else None

    def _is_known(self, uid: int | None) -> bool:
        self._refresh()
        known = uid is not None and uid in self._known
        if not known:
            # Loud, because this is the moment a person is being filtered
            # by the floor instead of their own policy. A run of these in
            # the journal is the signature of a lookup or propagation
            # fault, which is what to go and fix.
            log.warning("no policy for uid=%s; applying the fail-closed floor", uid)
        return known

    def mode_for(self, uid: int | None) -> str:
        self._refresh()
        return self._modes.get(uid, "none")

    def allowed_hosts_for(self, uid: int | None) -> tuple:
        self._refresh()
        return self._allowed_hosts.get(uid, ())

    def lan_hosts_for(self, uid: int | None) -> tuple:
        self._refresh()
        return self._lan_hosts.get(uid, ())

    def rules_for(self, uid: int | None):
        if not self._is_known(uid):
            return parse_rules(self._fallback["rules"])
        return self._rules.get(uid, [])

    def blocked_categories_for(self, uid: int | None) -> list:
        if not self._is_known(uid):
            return list(self._fallback["blocked_categories"])
        return self._blocked.get(uid, [])

    def system_allowed_for(self, uid: int | None) -> tuple:
        """Names no category blocks for this account: Tailscale's sites
        and the tailnet's own while Tailscale is set up (#211). Nothing
        for an account the floor applies to."""
        if not self._is_known(uid):
            return ()
        return self._system_allowed.get(uid, ())

    def media_level_for(self, uid: int | None) -> str:
        if not self._is_known(uid):
            return self._fallback["media_level"]
        return self._media.get(uid, "none")

    def cover_style_for(self, uid: int | None) -> str:
        if not self._is_known(uid):
            return self._fallback["cover_style"]
        return self._cover.get(uid, "frost")

    def filter_ai_for(self, uid: int | None) -> bool:
        return not self._is_known(uid) or uid not in self._ai_off

    def language_filter_for(self, uid: int | None) -> str:
        if not self._is_known(uid):
            return self._fallback["language_filter"]
        return self._language.get(uid, "off")

    def youtube_for(self, uid: int | None) -> dict:
        if not self._is_known(uid):
            return dict(self._fallback["youtube"])
        return self._youtube.get(uid, {})

    def calm_for(self, uid: int | None) -> dict:
        """The account's calmer-sites settings (#179); empty = off. The
        fail-closed floor calms nothing: it is a content floor, and this
        is not content."""
        if not self._is_known(uid):
            return dict(self._fallback["calm"])
        return self._calm.get(uid, {})

    def build_developers(self) -> list[dict] | None:
        """The developer accounts' filters a Nix build is held to (#199,
        buildsources.judge), or None for a rules file written before
        there were any: that one gets the built-in source hosts."""
        self._refresh()
        return self._build_developers

    def _refresh(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return
        if mtime == self._mtime:
            return
        try:
            doc = json.loads(self.path.read_text())
        except (OSError, ValueError) as e:
            log.error("cannot read rules: %s", e)
            return

        rules: dict[int, list] = {}
        modes: dict[int, str] = {}
        allowed_hosts: dict[int, tuple] = {}
        lan_hosts: dict[int, tuple] = {}
        blocked: dict[int, list] = {}
        media: dict[int, str] = {}
        cover: dict[int, str] = {}
        ai_off: set[int] = set()
        language: dict[int, str] = {}
        youtube: dict[int, dict] = {}
        calm: dict[int, dict] = {}
        system_allowed: dict[int, tuple] = {}
        by_port: dict[int, int] = {}
        build_developers: list[dict] | None = None
        doc = {**doc, "wifi-sign-in": _fail_closed_entry()}
        for uid_text, raw in doc.items():
            try:
                uid = (BUILDER_UID if uid_text == "builder" else
                       CHANNEL_SEARCH_UID if uid_text == "channel-search" else
                       PORTAL_UID if uid_text == "wifi-sign-in" else int(uid_text))
                # Older files were {uid: [rules]}; current ones carry
                # categories too.
                entry = raw if isinstance(raw, dict) else {"rules": raw}
                if entry.get("port") is not None:
                    by_port[int(entry["port"])] = uid
                rules[uid] = parse_rules(entry.get("rules", []))
                modes[uid] = entry.get("mode", "filtered")
                allowed_hosts[uid] = tuple(entry.get("allowed_hosts", ()))
                lan_hosts[uid] = tuple(webguard.normalize_lan_hosts(entry.get("lan_hosts", ())))
                blocked[uid] = list(entry.get("blocked_categories", []))
                media[uid] = entry.get("media_level", "none")
                cover[uid] = entry.get("cover_style", "frost")
                if entry.get("filter_ai") is False:
                    ai_off.add(uid)
                language[uid] = entry.get("language_filter", "off")
                youtube[uid] = dict(entry.get("youtube", {}))
                calm[uid] = dict(entry.get("calm", {}))
                # `never_blocked` (#265): the payment and fraud-check hosts
                # a checkout needs, which the tracker lists carry. Same
                # standing as the tailnet's names: no category blocks
                # them, the page is still read and scored.
                system_allowed[uid] = tuple(
                    str(n).lower()
                    for n in [*entry.get("system_allowed", []),
                              *entry.get("never_blocked", [])])
                if uid == BUILDER_UID and entry.get("developers") is not None:
                    build_developers = buildsources_mod.load_developers(entry["developers"])
            except Exception as e:  # noqa: BLE001 - one bad entry must not break all
                log.error("bad entry for uid %s: %s", uid_text, e)
        self._modes = modes
        self._allowed_hosts = allowed_hosts
        self._lan_hosts = lan_hosts
        self._rules = rules
        self._blocked = blocked
        self._media = media
        self._cover = cover
        self._ai_off = ai_off
        self._language = language
        self._youtube = youtube
        self._calm = calm
        self._system_allowed = system_allowed
        self._build_developers = build_developers
        self._known = set(rules)
        self._by_port = by_port
        self._mtime = mtime
        log.info("loaded rules for %d users", len(rules) - 1)


# Safe search, enforced on the request itself. DNS already points these
# hostnames at their safe-search addresses for every filtered user; doing it
# here too catches the cases DNS cannot — a query that explicitly asks for
# safe search to be off, and YouTube, which wants a header rather than an
# address.
SAFESEARCH_PARAMS = {
    "google.": {"safe": "active"},
    "bing.": {"adlt": "strict"},
    "duckduckgo.": {"kp": "1"},
    "search.yahoo.": {"vm": "r"},
    "yandex.": {"fyandex": "1"},
}


# Search engines whose result pages are replaced by the local, filtered
# one. Sending a filtered user to Google and then blocking half of what
# they click is the worst of both worlds: they see the explicit snippets
# on the results page anyway, and they learn that the computer is broken.
# POM OS runs its own search, so use it.
SEARCH_HOSTS = (
    "google.", "bing.com", "duckduckgo.com", "search.yahoo.", "yandex.",
    "search.brave.com", "ecosia.org", "startpage.com", "ask.com",
    "search.marcia", "lite.duckduckgo.com", "html.duckduckgo.com",
)
LOCAL_SEARCH = "http://127.0.0.1:8888/search"
# The query parameter each of them uses.
QUERY_PARAMS = ("q", "p", "text", "query", "wd")


def _search_query(flow: http.HTTPFlow) -> str | None:
    """The search terms, if this request is a search-engine result page."""
    host = (flow.request.pretty_host or "").lower()
    if not any(marker in host for marker in SEARCH_HOSTS):
        return None
    path = flow.request.path.split("?", 1)[0].rstrip("/")
    # "/" and "/search" are result pages; /maps, /images/thumb, api calls
    # and everything else are not, and redirecting those breaks the site.
    if path not in ("", "/search", "/web", "/html", "/lite", "/search.php"):
        return None
    for key in QUERY_PARAMS:
        value = flow.request.query.get(key)
        if value:
            return value
    return None


def _force_safesearch(flow: http.HTTPFlow) -> None:
    host = (flow.request.pretty_host or "").lower()

    for marker, params in SAFESEARCH_PARAMS.items():
        if marker in host:
            query = flow.request.query
            for key, value in params.items():
                query[key] = value
            break




# A 1x1 transparent PNG: replacing an image with this keeps page layout
# intact, which matters — a page whose pictures became broken icons looks
# broken, and people route around things that look broken.
# An inline (data: URI) image in page HTML. Matches the whole URI so a
# substitution swaps the picture and nothing else.
DATA_IMAGE_RE = re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+")
# What an inline image becomes: a 1x1 transparent PNG, as a data URI.
BLANK_DATA_URI = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAA"
                  "fFcSJAAAADUlEQVR42mNk+P+/HgAFhAJ/wlseKgAAAABJRU5ErkJggg==")

BLANK_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGO4du0aAAUIAoOn1MDPAAAAAElFTkSuQmCC"
)

IMAGE_TYPES = ("image/",)
# Video is judged by its source first (a blocked category, the mildest
# lever) and then, for an account whose pictures are filtered, by a few of
# its frames: kosherd/videocheck.py samples keyframes from a clip small
# enough to hold and runs them through the picture detector, once per clip.
# Playlists (HLS/DASH manifests) are text that points at segments; the
# segments are the video and are judged one by one.
VIDEO_TYPES = ("video/", "application/vnd.apple.mpegurl",
               "application/x-mpegurl", "application/dash+xml")
PLAYLIST_TYPES = ("application/vnd.apple.mpegurl", "application/x-mpegurl",
                  "application/dash+xml")
# Levels at which a clip is looked at. "all" needs no looking: no video.
VIDEO_CHECKED_LEVELS = ("nsfw", "suggestive", "immodest", "people")
# Levels at which an UNCHECKABLE clip (no decoder, too big to hold, a
# mid-stream range with no verdict yet) is refused rather than passed. The
# mildest level keeps its old behaviour — video passed unchecked there
# before this existed, and a decoder that is missing must not take it away.
VIDEO_STRICT_LEVELS = ("all", "people", "immodest", "suggestive")
# Kept for callers that still read it: what "no open-web video" meant.
VIDEO_BLOCKED_LEVELS = VIDEO_STRICT_LEVELS

# Responses the filter never reads, so they need not be held in memory:
# they go straight through as they arrive. Everything else was buffered
# whole before the filter ran — including a 200 MB download and every
# video, at every media level — which is the memory and the stall a person
# felt as "the system is slow". Only the types the filter actually inspects
# (HTML, pictures, clips it will sample, the JSON of a few known sites) are
# held now.
STREAM_TYPES = ("application/octet-stream", "application/zip", "application/gzip",
                "application/x-tar", "application/x-7z-compressed",
                "application/x-xz", "application/x-bzip2", "application/pdf",
                "application/wasm", "application/vnd.debian.binary-package",
                "application/x-rpm", "application/x-iso9660-image",
                "font/", "audio/")
# Anything this large that is not a page, a picture or a clip is a download.
STREAM_LARGE_BYTES = 8 * 1024 * 1024
# Below this, an image is an icon, a spacer or a tracking pixel: not worth
# hiding and not worth a classifier's time.
MIN_IMAGE_BYTES = 2500  # keep in step with kosherd.vision
# What a page whose pictures an administrator allowed is told to send as
# Referer: its full address to other sites too (over https), so a picture
# from a CDN names the page and a page or folder rule reaches it.
PICTURES_REFERRER_POLICY = "no-referrer-when-downgrade"
# Media level -> catalogue categories whose sites get their imagery hidden
# outright at that level. The weakest level only distrusts adult sites; the
# modesty levels also distrust celebrity/immodest ones.
IMMODEST_SOURCES = {
    "nsfw": frozenset({"adult"}),
    "suggestive": frozenset({"adult", "immodest"}),
    "immodest": frozenset({"adult", "immodest"}),
    "people": frozenset({"adult", "immodest"}),
}


# The thumbnail hosts of the big image searches. Not page images — these
# serve nothing but shrunken copies of arbitrary web imagery.
def _is_search_thumb(host: str) -> bool:
    """Aggregated small pictures of the whole web, too small to judge
    reliably and from a host the family cannot curate: image search, and
    YouTube's video thumbnails, which at the modesty levels are the worst
    of what a child sees on the site."""
    host = host.lower()
    return (host.endswith("mm.bing.net")
            or host == "i.ytimg.com" or host.endswith(".ytimg.com")
            or (host.startswith("encrypted-tbn") and host.endswith(".gstatic.com"))
            or host == "external-content.duckduckgo.com"
            or host.endswith(".qwant.com") and "pics" in host)


# Pictures and clips that arrive without saying what they are: CDNs serve
# .mp4, .webm and .gif as application/octet-stream, and a filter keyed on
# the content type alone streamed them through unchecked — "gif/videos
# getting through and not checked". The address's extension says then.
OCTET_TYPES = ("application/octet-stream", "binary/octet-stream")
VIDEO_EXTENSIONS = (".mp4", ".m4v", ".webm", ".mov", ".m4s", ".ts", ".mkv",
                    ".ogv", ".3gp", ".gifv")
# Recognition is broader than decoder support: an unsupported picture must
# reach image policy rather than stream unchecked as a generic download.
IMAGE_EXTENSIONS = (".gif", ".png", ".apng", ".jpg", ".jpeg", ".jfif",
                    ".pjp", ".pjpeg", ".webp", ".avif", ".bmp", ".ico",
                    ".svg", ".tif", ".tiff", ".jxl", ".heic", ".heif")


def _path_extension(flow) -> str:
    try:
        path = urlsplit(flow.request.pretty_url).path.lower()
    except Exception:  # noqa: BLE001
        return ""
    dot = path.rfind(".")
    return path[dot:] if dot >= 0 and "/" not in path[dot:] else ""


def _is_image(flow) -> bool:
    content_type = (flow.response.headers.get("content-type") or "").lower()
    if content_type.startswith(IMAGE_TYPES):
        return True
    return content_type.startswith(OCTET_TYPES) and _path_extension(flow) in IMAGE_EXTENSIONS


def _is_video(flow) -> bool:
    content_type = (flow.response.headers.get("content-type") or "").lower()
    if content_type.startswith(VIDEO_TYPES):
        return True
    return content_type.startswith(OCTET_TYPES) and _path_extension(flow) in VIDEO_EXTENSIONS


def _is_playlist(flow) -> bool:
    content_type = (flow.response.headers.get("content-type") or "").lower()
    return content_type.startswith(PLAYLIST_TYPES)


def _content_length(flow) -> int | None:
    try:
        return int(flow.response.headers.get("content-length", ""))
    except (TypeError, ValueError):
        return None


def _range_info(flow):
    """(first byte, total size) of a partial response, from Content-Range;
    (0, content-length) for a whole one. None where unknown."""
    header = flow.response.headers.get("content-range") or ""
    m = re.match(r"bytes (\d+)-(\d+)/(\d+|\*)", header)
    if m:
        total = int(m.group(3)) if m.group(3) != "*" else None
        return int(m.group(1)), total
    return 0, _content_length(flow)


def _video_key(flow) -> str:
    """A judgement applies only to the response range that was sampled."""
    _first, total = _range_info(flow)
    content_range = (flow.response.headers.get("content-range") or "").strip()
    return videocheck_mod.key(flow.request.pretty_url, total,
                              content_range=content_range or None)


class YouTube:
    """YouTube limits: restricted mode, categories, and a channel allow-list.

    Restricted Mode is far too coarse on its own for a family that wants
    shiurim but not entertainment, which is why the other two exist.
    """

    WATCH_PATHS = ("/watch", "/shorts", "/embed", "/live", "/v/")

    # YouTube is a single-page app. After the first load, every video is
    # fetched as JSON from these and no watch page is ever parsed again —
    # so a filter that only reads the HTML checks the first video a child
    # opens and nothing they click afterwards. This is where the real
    # enforcement has to happen.
    PLAYER_PATHS = ("/youtubei/v1/player", "/youtubei/v1/reel/reel_item_watch")
    # The endpoints that only Shorts use: the reel player and the endless
    # sequence behind it. Refused outright when Shorts are turned off.
    REEL_PATHS = ("/youtubei/v1/reel/",)
    SHORTS_KIND = "shorts"
    # How a feed entry says it is a short, by shape: a Shorts shelf, a reel
    # item, the newer lockup, or any entry whose link is a reel link.
    SHORTS_KEYS = frozenset({"reelShelfRenderer", "reelItemRenderer",
                             "shortsLockupViewModel", "reelWatchEndpoint"})

    # Hovering a thumbnail plays the video, quietly and without ever asking
    # the player whether it may: the feed carries an inline player and a
    # moving thumbnail, and both start on hover — "youtube thumbnail
    # previews play on hover even for blocked videos". These keys are taken
    # out of the feed, so a thumbnail is a picture again.
    PREVIEW_KEYS = frozenset({
        "inlinePlaybackRenderer", "movingThumbnailRenderer",
        "movingThumbnailDetails", "animatedThumbnailRenderer",
        "richGridMovingThumbnailRenderer", "onHoverInlinePlaybackRenderer",
    })
    # And the pictures those previews are: an animated WebP of the video
    # itself, served from the thumbnail host. A backstop for a client that
    # asks for one anyway.
    PREVIEW_PATHS = ("/an_webp/", "/an_/")

    # The feeds: the home page, search results, the sidebar of suggestions.
    # Only pruned for an account that can play nothing else, and only
    # then because the alternative is a wall of videos that all fail to
    # play — which teaches a child that the computer is broken rather than
    # that the choice was made deliberately.
    FEED_PATHS = ("/youtubei/v1/browse", "/youtubei/v1/search",
                  "/youtubei/v1/next", "/youtubei/v1/guide")

    # Where a renderer names the channel it belongs to. Matched by shape
    # rather than by searching the text: a title that happens to mention
    # an approved channel is not that channel's video.
    CHANNEL_KEYS = ("ownerText", "longBylineText", "shortBylineText")

    # The API hosts as well as the site. YouTube's clients call the same
    # /youtubei/v1/* endpoints on googleapis.com — the resolver knows it and
    # points them at Restricted Mode — and a request that went there was
    # answered with no category, channel or Shorts rule applied at all,
    # because this list was the site only. Exact hosts, never
    # "googleapis.com": that would be every Google API.
    HOSTS = ("youtube.com", "youtube-nocookie.com", "youtubekids.com",
             "youtubei.googleapis.com", "youtube.googleapis.com")

    @staticmethod
    def applies(host: str) -> bool:
        host = (host or "").lower().strip(".")
        # Suffix match, not "in": youtube.com.attacker.example is not
        # YouTube, and treating it as such would apply the wrong rules to
        # somebody else's site.
        return any(host == h or host.endswith("." + h) for h in YouTube.HOSTS)

    @staticmethod
    def is_player_api(path: str) -> bool:
        path = (path or "").split("?", 1)[0]
        return any(path.startswith(p) for p in YouTube.PLAYER_PATHS)

    @staticmethod
    def is_reel_api(path: str) -> bool:
        path = (path or "").split("?", 1)[0]
        return any(path.startswith(p) for p in YouTube.REEL_PATHS)

    @staticmethod
    def is_shorts_page(path: str) -> bool:
        return (path or "").split("?", 1)[0].startswith("/shorts")

    @staticmethod
    def playing_a_short(flow) -> bool:
        """Is this player request for a short? The web app plays shorts
        through the same /player call as everything else; what tells them
        apart is the page the app is on, which same-origin requests carry
        in their referer."""
        path = flow.request.path or ""
        if YouTube.is_reel_api(path):
            return True
        referer = (flow.request.headers.get("referer") or "")
        return "/shorts/" in referer or referer.rstrip("/").endswith("/shorts")

    @staticmethod
    def mentions_shorts(node, depth: int = 0) -> bool:
        """Does this feed entry carry a Shorts shape anywhere in it?"""
        if depth > 12:
            return False
        if isinstance(node, dict):
            if node.keys() & YouTube.SHORTS_KEYS:
                return True
            return any(YouTube.mentions_shorts(v, depth + 1) for v in node.values())
        if isinstance(node, list):
            return any(YouTube.mentions_shorts(v, depth + 1) for v in node)
        return False

    @staticmethod
    def is_moving_thumbnail(host: str, path: str) -> bool:
        """An animated preview of a video, not a thumbnail of one."""
        if not _is_search_thumb(host or ""):
            return False
        path = (path or "").split("?", 1)[0]
        return (any(part in path for part in YouTube.PREVIEW_PATHS)
                or "_6s." in path)

    @staticmethod
    def prune_previews(node, depth: int = 0):
        """Take the hover players out of a feed.

        Keys, not list entries: the video stays in the feed as a picture
        and a title, and only the part that plays it on hover goes. A feed
        whose entries were dropped instead would hide videos the account
        may perfectly well watch.
        """
        if depth > 24:
            return node
        if isinstance(node, dict):
            return {k: YouTube.prune_previews(v, depth + 1)
                    for k, v in node.items() if k not in YouTube.PREVIEW_KEYS}
        if isinstance(node, list):
            return [YouTube.prune_previews(item, depth + 1) for item in node]
        return node

    @staticmethod
    def prune_shorts(node, depth: int = 0):
        """Take the Shorts out of a feed: shelves, reel items and lockups.
        Only list entries are dropped, never a dict's keys, so the app's
        structure stays what it expects."""
        if depth > 24:
            return node
        if isinstance(node, list):
            return [YouTube.prune_shorts(item, depth + 1) for item in node
                    if not (isinstance(item, dict) and YouTube.mentions_shorts(item))]
        if isinstance(node, dict):
            return {k: YouTube.prune_shorts(v, depth + 1) for k, v in node.items()}
        return node

    @staticmethod
    def is_feed_api(path: str) -> bool:
        path = (path or "").split("?", 1)[0]
        return any(path.startswith(p) for p in YouTube.FEED_PATHS)

    # A channel id as YouTube mints them: "UC" and twenty-two more.
    CHANNEL_ID = re.compile(r"UC[\w-]{22}")

    @staticmethod
    def channel_key(value) -> str | None:
        """One spelling for every way a person or YouTube names a channel.

        The admin pastes what they see — "@ThePrimeTimeagen",
        "theprimetimeagen", the channel's address, its UC… id — and
        YouTube names the same channel with whatever case it likes. A
        handle is one name regardless of case; an id is kept as it is.
        A handle comes back with its "@" so it can never be mistaken
        for an id or a title.
        """
        value = (value or "").strip()
        if not value:
            return None
        value = re.sub(r"^(https?:)?//", "", value)
        value = re.sub(r"^(www\.|m\.)?(youtube\.com|youtu\.be)/", "",
                       value, flags=re.IGNORECASE)
        value = value.split("?", 1)[0].split("#", 1)[0].strip("/")
        value = re.sub(r"^(channel|c|user)/", "", value, flags=re.IGNORECASE)
        value = value.split("/", 1)[0].strip()
        if not value:
            return None
        if YouTube.CHANNEL_ID.fullmatch(value):
            return value
        if value.startswith("@") or " " not in value:
            return "@" + value.lstrip("@").lower()
        # A channel's displayed title, which the feeds name alongside the
        # id and handle; compared as written, case aside.
        return value.lower()

    @staticmethod
    def channel_keys(values) -> set:
        return {key for key in map(YouTube.channel_key, values or ()) if key}

    @staticmethod
    def renderer_channel(item: dict) -> set:
        """Every way this item names its channel: id, handle and title."""
        found = set()
        for key in YouTube.CHANNEL_KEYS:
            runs = (item.get(key) or {}).get("runs") or []
            for run in runs:
                if isinstance(run, dict):
                    text = run.get("text")
                    if text:
                        found.add(text)
                    endpoint = ((run.get("navigationEndpoint") or {})
                                .get("browseEndpoint") or {})
                    if endpoint.get("browseId"):
                        found.add(endpoint["browseId"])
                    url = endpoint.get("canonicalBaseUrl") or ""
                    if url.startswith("/@"):
                        found.add(url[1:])
        if item.get("channelId"):
            found.add(item["channelId"])
        return found

    @staticmethod
    def prune_feed(node, allowed: set, depth: int = 0):
        """Drop videos from a feed that this account could not play anyway.

        Conservative on purpose: only entries that BOTH look like a video
        renderer AND name a channel are considered, so anything whose shape
        is unfamiliar is left exactly as it was. A filter that guesses at
        an app's internals breaks it.
        """
        if depth > 24:
            return node
        if depth == 0:
            allowed = YouTube.channel_keys(allowed)
        if isinstance(node, list):
            kept = []
            for item in node:
                if isinstance(item, dict):
                    dropped = False
                    for value in item.values():
                        if not isinstance(value, dict):
                            continue
                        named = YouTube.channel_keys(YouTube.renderer_channel(value))
                        if named and not (named & allowed):
                            dropped = True
                            break
                    if dropped:
                        continue
                kept.append(YouTube.prune_feed(item, allowed, depth + 1))
            return kept
        if isinstance(node, dict):
            return {k: YouTube.prune_feed(v, allowed, depth + 1)
                    for k, v in node.items()}
        return node

    # -- finding an approved channel --------------------------------------
    SEARCH_PATH = "/youtubei/v1/search"
    INITIAL_DATA = "var ytInitialData = "
    # What a results page says for itself, rather than shows from a channel.
    SEARCH_NOTICES = {"messageRenderer", "backgroundPromoRenderer",
                      "continuationItemRenderer", "showingResultsForRenderer"}
    # How many approved channels a search that names none of them lists.
    MAX_OFFERED = 25

    @staticmethod
    def only_approved(settings: dict) -> bool:
        """Can this account play nothing but its approved channels? Either
        the others are blocked, or they answer to the kinds and every kind
        is turned off."""
        from kosherd.policy import YOUTUBE_CATEGORIES

        if not settings.get("allowed_channels"):
            return False
        if settings.get("other_channels") != "categories":
            return True
        kinds = set(YOUTUBE_CATEGORIES) - {YouTube.SHORTS_KIND}
        return kinds <= set(settings.get("blocked_categories") or [])

    @staticmethod
    def is_suggest_api(path: str) -> bool:
        return (path or "").split("?", 1)[0] == "/complete/search"

    @staticmethod
    def is_results_page(path: str) -> bool:
        return (path or "").split("?", 1)[0] == "/results"

    @staticmethod
    def query_of(flow) -> str:
        """What was searched for: the address's, or the request's JSON."""
        from urllib.parse import parse_qs

        asked = parse_qs(urlsplit(flow.request.path or "").query)
        for name in ("search_query", "q"):
            if asked.get(name):
                return asked[name][0]
        try:
            document = json.loads(flow.request.get_text(strict=False) or "")
            return str(document.get("query") or "")
        except (AttributeError, ValueError):
            return ""

    @staticmethod
    def channels_matching(query: str, settings: dict) -> list[str]:
        """The approved channels a search names, the nearest first.

        "torah anytime", "TorahAnytime" and "@torahanytime1" are one
        channel to the person typing, so spaces and punctuation are not
        compared. A word of the search found in the name is a match too.
        """
        def squash(text):
            return "".join(ch for ch in text.lower() if ch.isalnum())

        names = settings.get("channel_names") or {}
        whole = squash(query or "")
        words = [w for w in map(squash, (query or "").split()) if len(w) > 2]
        found = []
        for order, ref in enumerate(settings.get("allowed_channels") or []):
            spelled = [squash(s) for s in (names.get(ref), YouTube.handle(ref)) if s]
            if not whole or not spelled:
                continue
            if any(s.startswith(whole) for s in spelled):
                found.append((0, order, ref))
            elif any(whole in s or (len(s) > 2 and s in whole) for s in spelled):
                found.append((1, order, ref))
            elif any(w in s for w in words for s in spelled):
                found.append((2, order, ref))
        return [ref for _rank, _order, ref in sorted(found)]

    @staticmethod
    def handle(ref: str) -> str | None:
        key = YouTube.channel_key(ref)
        return key if key and key.startswith("@") else None

    @staticmethod
    def initial_picture(name: str) -> str:
        """The channel's first letter on a circle: its real picture is
        known only to YouTube."""
        letter = next((ch for ch in name if ch.isalnum()), "?").upper()
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="176" height="176">'
               '<circle cx="88" cy="88" r="88" fill="#3d5a80"/><text x="88" y="88" '
               'dy=".35em" text-anchor="middle" font-family="sans-serif" font-size="80" '
               f'fill="#fff">{letter}</text></svg>')
        return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()

    @staticmethod
    def channel_card(ref: str, settings: dict) -> dict | None:
        """An approved channel as YouTube's results show one."""
        key = YouTube.channel_key(ref)
        if not key:
            return None
        handle = YouTube.handle(ref)
        if not handle and not YouTube.CHANNEL_ID.fullmatch(key):
            return None
        name = (settings.get("channel_names") or {}).get(ref) or handle or key
        url = f"/{handle}" if handle else f"/channel/{key}"
        endpoint = {"commandMetadata": {"webCommandMetadata": {
            "url": url, "webPageType": "WEB_PAGE_TYPE_CHANNEL", "rootVe": 3611,
            "apiUrl": "/youtubei/v1/browse"}}}
        if handle:
            # Only YouTube knows the id behind a handle, and its app opens
            # a channel by id; the address is opened as a link instead.
            endpoint = {"commandMetadata": {"webCommandMetadata": {
                            "url": url, "webPageType": "WEB_PAGE_TYPE_UNKNOWN", "rootVe": 83769}},
                        "urlEndpoint": {"url": "https://www.youtube.com" + url}}
        else:
            endpoint["browseEndpoint"] = {"browseId": key, "canonicalBaseUrl": url}
        return {"channelRenderer": {
            "channelId": "" if handle else key,
            "title": {"simpleText": name},
            "navigationEndpoint": endpoint,
            "thumbnail": {"thumbnails": [{"url": YouTube.initial_picture(name),
                                          "width": 176, "height": 176}]},
            "descriptionSnippet": {"runs": [{"text": "Approved on this computer"}]},
            "shortBylineText": {"runs": [{"text": name, "navigationEndpoint": endpoint}]},
        }}

    @staticmethod
    def named_anywhere(node, depth: int = 0) -> set:
        """Every channel this entry links to, wherever in it the link is."""
        named = set()
        if depth > 24:
            return named
        if isinstance(node, dict):
            named.update(node[key] for key in ("browseId", "channelId", "canonicalBaseUrl")
                         if isinstance(node.get(key), str) and node[key])
        for value in (node.values() if isinstance(node, dict)
                      else node if isinstance(node, list) else ()):
            named |= YouTube.named_anywhere(value, depth + 1)
        return named

    @staticmethod
    def prune_search(document, allowed: set):
        """Leave only approved channels' entries in search results.

        prune_feed takes out the videos that name a channel. Results also
        carry playlists, Shorts rows and shelves, which name theirs
        elsewhere or not at all, and advertisements. Here, unlike a feed,
        an entry has to name an approved channel to stay, or be one of the
        page's own notices.
        """
        keys = YouTube.channel_keys(allowed)

        def keeps(item) -> bool:
            if isinstance(item, dict) and item.keys() & YouTube.SEARCH_NOTICES:
                return True
            return bool(YouTube.channel_keys(YouTube.named_anywhere(item)) & keys)

        def walk(node, depth=0):
            if depth > 24:
                return node
            if isinstance(node, list):
                return [walk(item, depth + 1) for item in node]
            if not isinstance(node, dict):
                return node
            out = {}
            for key, value in node.items():
                if key == "itemSectionRenderer" and isinstance(value, dict):
                    contents = value.get("contents")
                    value = {**value, "contents": [i for i in contents if keeps(i)]
                             if isinstance(contents, list) else contents}
                    out[key] = value
                elif key == "secondaryContents" and not keeps(value):
                    continue  # the panel beside the results
                else:
                    out[key] = walk(value, depth + 1)
            return out

        return walk(document)

    @staticmethod
    def offer_channels(document, query: str, settings: dict, always: bool):
        """Put the approved channels a search names at the top of it.

        YouTube ranks its own way, and a search for an approved channel
        could come back without it: the rest is taken out, and there was
        no way left to reach the channel. `always`: where nothing else can
        be watched, a search that names none of them lists them all.
        """
        refs = YouTube.channels_matching(query, settings)
        if not refs and always:
            refs = list(settings.get("allowed_channels") or [])
        cards = {YouTube.channel_key(r): YouTube.channel_card(r, settings)
                 for r in refs[:YouTube.MAX_OFFERED]}
        cards = {key: card for key, card in cards.items() if card}
        contents = document.get("contents") if isinstance(document, dict) else None
        if not cards or not isinstance(contents, dict):
            return document  # not a first page: more of the same results
        columns = contents.get("twoColumnSearchResultsRenderer")
        holder = (columns or {}).get("primaryContents") if columns else contents
        sections = ((holder or {}).get("sectionListRenderer") or {}).get("contents")
        if not isinstance(sections, list):
            return document
        # YouTube's own card, with the picture and the Subscribe button, is
        # better than ours wherever it is in the results already.
        theirs = set()

        def collect(node, depth=0):
            if depth > 24:
                return
            if isinstance(node, dict):
                card = node.get("channelRenderer")
                if isinstance(card, dict):
                    theirs.update(YouTube.channel_keys(YouTube.named_anywhere(card)))
            for value in (node.values() if isinstance(node, dict)
                          else node if isinstance(node, list) else ()):
                collect(value, depth + 1)

        collect(sections)
        cards = [card for key, card in cards.items() if key not in theirs]
        if cards:
            import copy

            document = copy.deepcopy(document)
            holder = document["contents"]
            if columns:
                holder = holder["twoColumnSearchResultsRenderer"]["primaryContents"]
            holder["sectionListRenderer"]["contents"].insert(
                0, {"itemSectionRenderer": {"contents": cards}})
        return document

    @staticmethod
    def suggestions(body: str, query: str, settings: dict) -> str | None:
        """The completions, as the approved channels the typing matches.
        None for an answer whose shape is not the known one."""
        match = re.fullmatch(r"\s*([\w.$]+\()?(\[[\s\S]*\])(\)?;?\s*)", body)
        try:
            document = json.loads(match.group(2)) if match else None
        except ValueError:
            return None
        if not isinstance(document, list) or len(document) < 2 \
                or not isinstance(document[1], list):
            return None
        names = settings.get("channel_names") or {}
        offered = [names.get(ref) or YouTube.handle(ref)
                   for ref in YouTube.channels_matching(query, settings)]
        entries = [name for name in offered if name]
        plain = bool(document[1]) and isinstance(document[1][0], str)
        document[1] = entries if plain else [[name, 0, [512]] for name in entries]
        return (match.group(1) or "") + json.dumps(document) + match.group(3)

    @staticmethod
    def restrict_header(settings: dict) -> str | None:
        level = (settings or {}).get("restrict", "moderate")
        return {"moderate": "Moderate", "strict": "Strict"}.get(level)

    # What the app shows when a video genuinely cannot be played. Reusing
    # YouTube's own shape means the page renders a normal message instead
    # of spinning forever or showing a broken player.
    #
    # The first line names POM OS. A person who opens a video by its
    # address gets our block page and knows who stopped it; a person who
    # clicks one inside the app gets this, in YouTube's own frame, and
    # used to see only "turned off on this computer" — the same decision
    # wearing two faces, which reads as the filter being inconsistent. The
    # words below are the block page's words.
    BLOCKED_TITLE = "Blocked by POM OS"
    ASK_LINE = ("You can ask the administrator of this computer for it. "
                "Nothing changes until they say yes.")

    @staticmethod
    def unplayable(reason: str) -> dict:
        detail = reason.rstrip(".") + ". " + YouTube.ASK_LINE
        return {
            "playabilityStatus": {
                "status": "ERROR",
                "reason": YouTube.BLOCKED_TITLE,
                "errorScreen": {"playerErrorMessageRenderer": {
                    "reason": {"simpleText": YouTube.BLOCKED_TITLE},
                    "subreason": {"simpleText": detail},
                }},
            },
            "videoDetails": {},
        }

    @staticmethod
    def category_of(body: str) -> str | None:
        """The video's category id, from the player JSON or the watch page.

        YouTube says "Music", the settings say "10": the name is mapped to
        its id, and an id is taken as it is. The microformat's category is
        preferred over any other "category" key in the body, since that is
        the one that describes the video; the first match used to be taken,
        and it was not always that one.
        """
        import re

        from kosherd.policy import youtube_category_id

        # The renderer's own category sits after its thumbnails, embed and
        # description — nine thousand characters in, on a real response —
        # so the window is generous; non-greedy, it stops at the first one.
        for pattern in (r'"playerMicroformatRenderer"[\s\S]{0,60000}?"category"\s*:\s*"([^"]+)"',
                        r'"category"\s*:\s*"([^"]+)"'):
            match = re.search(pattern, body)
            if match:
                found = youtube_category_id(match.group(1))
                if found:
                    return found
        match = re.search(r'categoryId["\\:\s]+(\d+)', body)
        return youtube_category_id(match.group(1)) if match else None

    @staticmethod
    def channel_of(body: str) -> tuple[str | None, str | None]:
        """(channel id, handle) from the player JSON or the watch page,
        either of which may be what an admin listed.

        The handle is read from the owner's profile address first: the
        player JSON, which answers every video after the first, names
        the channel ONLY there — it carries no canonicalBaseUrl at all,
        so a handle the admin approved used to match nothing and every
        video of an approved channel was refused. The watch page carries
        both, and its first canonicalBaseUrl is the owner's.
        """
        import re

        channel_id = re.search(r'"channelId"\s*:\s*"([^"]+)"', body)
        handle = (re.search(r'"ownerProfileUrl"\s*:\s*"[^"]*/(@[^"/]+)"', body)
                  or re.search(r'"canonicalBaseUrl"\s*:\s*"/(@[^"]+)"', body))
        return (channel_id.group(1) if channel_id else None,
                handle.group(1) if handle else None)


# How much a page may say before it is blocked, per media level — the same
# ladder the search results use, so a page reached by clicking a link and a
# page reached from search are judged alike.
CONTENT_TOLERANCE = {
    "none": content_mod.NSFW,
    "nsfw": content_mod.NSFW,
    "suggestive": content_mod.SUGGESTIVE,
    "immodest": content_mod.IMMODEST,
    "people": content_mod.IMMODEST,
    "all": content_mod.IMMODEST,
}
# Reading a whole page costs real time on a slow machine, and the character
# of a page is in its head and its first screens.
MAX_SCORED_BYTES = 200_000


class KosherFilter:
    def __init__(self):
        self.uids = UidLookup()
        self.policy = PolicyCache()
        self.categories = categories_mod.load_any()
        self.scorer = content_mod.load()
        self.wordlist = language_mod.load()
        self.vision = vision_mod.ImageFilter()
        self.videos = videocheck_mod.VideoChecker(self.vision)
        # Recently covered pictures by content hash, so a reload or the
        # same photo on the next page is not frosted and re-encoded again.
        self.covers = imageedit_mod.CoverCache()
        self.siterules = siterules_mod.load()
        # What each page was judged to be, so the pictures ON it can be
        # judged in that light. Small and bounded: a browser fetches a
        # page's images within seconds of the page.
        self.page_levels: dict[str, str] = {}
        self.blocklist = search_mod.load_blocklist()
        # Running totals for the admin app's Usage page, written out once a
        # minute (usage.py). Numbers only; no address is ever kept.
        self.usage = usage_mod.Tally("proxy")
        self._flusher = None

    def _mode(self, uid) -> str:
        # Small unit-test policies predate modes; installed PolicyCache
        # always has mode_for and refuses identities absent from its file.
        return getattr(self.policy, "mode_for", lambda _uid: "filtered")(uid)

    def _client_uid(self, client):
        port = self._listener_port(type("Connection", (), {"client_conn": client})())
        uid = self.policy.uid_for_listener_port(port)
        if uid is not None:
            return uid
        # Legacy/regular-mode test listeners carry no custom port in the
        # rules file. The kernel socket owner is still authoritative.
        peer = getattr(client, "peername", None)
        local = getattr(client, "sockname", None)
        if peer and local:
            return self.uids.uid_for_connection(peer[0], peer[1], local[0], local[1])
        return None

    def _name_refusal(self, uid, host: str) -> str:
        name = webguard.hostname(host)
        if not name:
            if not self._lan_permission(uid, host):
                return "no DNS hostname"
            name = host.strip("[]").lower()
        mode = self._mode(uid)
        if mode == "whitelist":
            if not webguard.host_in(name, self.policy.allowed_hosts_for(uid)):
                return "not on this account's approved sites"
        elif mode == "dnsfilter":
            if self._blocked_categories_of(name, uid):
                return "blocked category"
        else:
            return "no name-check policy"
        return ""

    def _permit_upstream(self, server, host: str, port: int, lan: bool, client=None) -> None:
        # Connect to the approved name itself, not an address supplied by
        # the client together with somebody else's Host/SNI.
        if not getattr(server, "connected", False):
            server.address = (host, port)
        if not hasattr(self, "_upstream_permissions"):
            self._upstream_permissions = OrderedDict()
            self._client_permissions = OrderedDict()
            self._private_upstreams = OrderedDict()
        self._upstream_permissions[server.id] = (host, lan)
        self._upstream_permissions.move_to_end(server.id)
        if client is not None:
            key = (id(client), host, port)
            self._client_permissions[key] = lan
            self._client_permissions.move_to_end(key)
        # Failed connections do not necessarily get server_disconnected.
        # Eviction refuses an old pending connection rather than weakening it.
        for cache in (self._upstream_permissions, self._client_permissions):
            while len(cache) > 4096:
                cache.popitem(last=False)

    def _lan_permission(self, uid, host: str, url: str = "") -> bool:
        # Independent from all web/category/allow rules. A permitted public
        # website must not turn into access to the router after DNS rebinding.
        named = getattr(self.policy, "lan_hosts_for", lambda _uid: ())(uid)
        if webguard.lan_permitted(host, named):
            return True
        # A hotel's sign-in page usually lives at a private address.
        if self._portal_host(host):
            return True
        # The tailnet's own names, which every account may reach while
        # Tailscale is set up (#211). They resolve to the tailnet's 100.x
        # addresses, which count as private, so without this the private-
        # network rule refused what #211 allows. Only the one tailnet's
        # MagicDNS suffix: the other system-allowed names (Tailscale's own
        # sites, payment hosts) are public and get no private access.
        allowed = getattr(self.policy, "system_allowed_for", lambda _uid: ())(uid)
        tailnet = tuple(n for n in allowed if n.startswith("*.") and n.endswith(".ts.net"))
        return bool(tailnet) and host_in(webguard.hostname(host), tailnet)

    def _portal_host(self, host: str | None) -> bool:
        """Whether `host` belongs to the sign-in page of the Wi-Fi this
        computer is on, while that network waits for a sign-in (#352)."""
        hosts = getattr(self.policy, "portal_hosts", frozenset)()
        return bool(hosts) and (host or "").strip("[]").lower().rstrip(".") in hosts

    def tls_clienthello(self, data) -> None:
        uid = self._client_uid(data.context.client)
        mode = self._mode(uid)
        if mode == "filtered":
            return
        if mode == "whitelist" and self._portal_host(
                data.client_hello.sni or data.context.server.address[0]):
            return      # read in full, as PORTAL_UID (see _request)
        hello = data.client_hello
        host = hello.sni or ""
        # An explicit private-address device permission is the only no-SNI
        # exception (a NAS reached by its numeric HTTPS address).
        if not host and self._lan_permission(uid, data.context.server.address[0]):
            host = data.context.server.address[0]
        reason = self._name_refusal(uid, host)
        # ECH hides the name that must be checked. Refuse its offer (also
        # GREASE), rather than approving the public cover name.
        if any(kind == 0xfe0d for kind, _body in hello.extensions):
            reason = "encrypted ClientHello is unavailable with hostname filtering"
        if hello.alpn_protocols and not any(p in (b"http/1.1", b"h2") for p in hello.alpn_protocols):
            reason = "not an HTTPS protocol"
        if reason:
            data.context.client.error = reason
            data.context.server.error = reason
            # Passthrough attempts an upstream connection immediately; its
            # error closes it before forwarding even the ClientHello. Do
            # not fall back to TLS interception for a refused SNI.
            data.ignore_connection = True
            return
        server = data.context.server
        host = webguard.hostname(host) or host.strip("[]")
        self._permit_upstream(server, host, server.address[1], self._lan_permission(uid, host), data.context.client)
        data.ignore_connection = True

    async def server_connect(self, data) -> None:
        # Pin the result we checked so a second DNS lookup cannot rebind
        # a public name to a router or a loopback service between check and
        # connect. The hook runs before mitmproxy opens its upstream socket.
        server = data.server
        if server.error:
            return
        if not server.address:
            server.error = "no upstream destination"
            return
        uid = self._client_uid(data.client)
        if self._mode(uid) == "none":
            server.error = "no policy for this listener"
            return
        host, port = server.address
        permissions = getattr(self, "_upstream_permissions", {}).get(server.id)
        if permissions is None:
            key = (id(data.client), host, port)
            by_client = getattr(self, "_client_permissions", {})
            if key in by_client:
                permissions = (host, by_client[key])
        if self._mode(uid) in ("whitelist", "dnsfilter") and not permissions:
            server.error = "no approved HTTP Host or TLS SNI"
            return
        lan = bool(permissions and permissions[0] == host and permissions[1])
        try:
            address = ipaddress.ip_address(host)
            addresses = [str(address)]
        except ValueError:
            try:
                answers = await asyncio.get_running_loop().getaddrinfo(
                    host, port, type=socket.SOCK_STREAM)
                addresses = list(dict.fromkeys(row[4][0] for row in answers))
            except OSError:
                server.error = "hostname could not be resolved"
                return
        if any(webguard.local_service_address(a) for a in addresses):
            server.error = "local-service destination is never a LAN device"
            return
        if not addresses or (not lan and any(webguard.nonpublic_address(a) for a in addresses)):
            server.error = "private-network destination requires an explicit site permission"
            return
        private = any(webguard.nonpublic_address(a) for a in addresses)
        if not hasattr(self, "_private_upstreams"):
            self._private_upstreams = OrderedDict()
        key = (id(data.client), host, port)
        self._private_upstreams[key] = private
        self._private_upstreams.move_to_end(key)
        while len(self._private_upstreams) > 4096:
            self._private_upstreams.popitem(last=False)
        server.address = (addresses[0], port)
        if (addresses[0], port) != (host, port):
            # Remembered so server_connected can give the name back.
            if not hasattr(self, "_pinned_names"):
                self._pinned_names = OrderedDict()
            self._pinned_names[server.id] = (host, port)
            while len(self._pinned_names) > 4096:
                self._pinned_names.popitem(last=False)

    def server_connected(self, data) -> None:
        """Name the connection after the site again once it is connected.

        mitmproxy reuses an open upstream connection only for a request to
        the same address, and allows five per site for each browser
        connection. With the checked IP left in place, no request ever
        matched an open connection: each one opened another, the sixth
        waited for one to close, and busy sites (Next.js apps sending many
        requests at once) sat on a spinner. The socket is already connected
        to the address that was checked, so the name changes nothing about
        where this connection goes.
        """
        name = getattr(self, "_pinned_names", {}).pop(data.server.id, None)
        if name is not None:
            # mitmproxy refuses `server.address = ...` on an open connection
            # (it would redirect nothing, which is exactly why it is safe
            # here). The field itself is plain data; the HTTP layer's reuse
            # check reads it. test_webguard holds a Server that refuses the
            # assignment the same way.
            data.server.__dict__["address"] = name

    def server_disconnected(self, data) -> None:
        getattr(self, "_upstream_permissions", {}).pop(data.server.id, None)
        getattr(self, "_pinned_names", {}).pop(data.server.id, None)

    def client_disconnected(self, client) -> None:
        for name in ("_client_permissions", "_private_upstreams"):
            cache = getattr(self, name, {})
            for key in [key for key in cache if key[0] == id(client)]:
                cache.pop(key, None)

    def _blocked_categories_of(self, host: str, uid) -> set:
        """The categories this account blocks that `host` is in; none for
        a name Tailscale needs while it is set up (#211). Only the
        category lists step aside: the page is still read and scored."""
        allowed = getattr(self.policy, "system_allowed_for", None)
        if allowed is not None and host_in(host, allowed(uid)):
            return set()
        return self.categories.blocked_categories_of(
            host, self.policy.blocked_categories_for(uid))

    @staticmethod
    def _referer_action(rules, flow) -> str | None:
        """The rule level of the page this request comes from (#273), or
        None without a Referer or rules: a bypassed page's own pictures,
        scripts and calls are left alone with it, and a page whose pictures
        are allowed has its pictures shown. Browsers send a same-site
        Referer in full and another site's as its origin alone, so a
        whole-site rule reaches a page's pictures wherever they come from;
        for a page or folder rule on pictures the page is told to send its
        address in full (PICTURES_REFERRER_POLICY)."""
        referer = flow.request.headers.get("referer") or ""
        if not referer or not rules:
            return None
        return decide(rules, referer)[0]

    @classmethod
    def _referer_bypassed(cls, rules, flow) -> bool:
        return cls._referer_action(rules, flow) == BYPASS

    def _uid_of(self, flow) -> int | None:
        """Who made this connection: the LISTENER PORT it arrived on.

        nftables sends each filtered user to their own transparent listener
        (kosherd/nft.py mitm_ports), so the port that accepted the
        connection is the person's identity — a map lookup, nothing to
        race. The port comes from the flow's proxy_mode, NOT from
        client_conn.sockname: in transparent mode mitmproxy overwrites
        sockname with the ORIGINAL DESTINATION (the real server's IP:443),
        so reading a listener port there always missed and fell through to
        the socket-table scan, which under a browser's connection churn
        returns the wrong owner or none — the exact non-determinism the
        per-user ports exist to remove.
        """
        port = self._listener_port(flow)
        uid = self.policy.uid_for_listener_port(port)
        if uid is not None:
            return uid
        # Fallback for a rules file that predates per-user ports, or a mode
        # we could not read a port from. Matches the full 4-tuple on live
        # sockets; still racy, hence the fallback and not the primary path.
        peer = getattr(flow.client_conn, "peername", None)
        if not peer:
            return None
        dest = getattr(getattr(flow, "server_conn", None), "address", None) or (None, None)
        return self.uids.uid_for_connection(peer[0], peer[1], dest[0], dest[1])

    @staticmethod
    def _listener_port(flow) -> int | None:
        """The local port this connection was accepted on, from the flow's
        proxy mode. `custom_listen_port` is the direct answer; the spec
        string ('transparent@127.0.0.1:30000') is the fallback if a future
        mitmproxy drops the attribute."""
        mode = getattr(flow.client_conn, "proxy_mode", None)
        if mode is None:
            return None
        port = getattr(mode, "custom_listen_port", None)
        if isinstance(port, int):
            return port
        spec = getattr(mode, "full_spec", None) or str(mode)
        match = re.search(r"@[^@]*:(\d+)\b", spec)
        return int(match.group(1)) if match else None

    def tls_start_server(self, data) -> None:
        """Avoid the reported upstream HTTP/2 GOAWAY failure on AWS sign-in.

        Only the origin transport changes; TLS verification and all request
        and response filtering still run. Other hosts keep normal ALPN.
        """
        server = data.conn
        if data.is_dtls or server is not data.context.server:
            return  # do not change DTLS or an HTTPS upstream proxy connection
        host = server.sni
        if host is None:
            host = data.context.client.sni or (server.address or ("",))[0]
        if not isinstance(host, str) or host.lower().rstrip(".") != "us-east-1.signin.aws":
            return
        server.alpn_offers = (b"http/1.1",)
        # Script hooks may run before TLSConfig creates SSL.Connection or
        # after it. Update an existing connection too, before its handshake.
        if data.ssl_conn is not None:
            data.ssl_conn.set_alpn_protos([b"http/1.1"])

    # ---- usage: how much went through and how long the filter took --------

    def running(self) -> None:
        """Start writing the usage totals out once a minute, and telling
        systemd the event loop is alive."""
        import asyncio

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._flusher = loop.create_task(self._flush_usage())
        interval = _watchdog_interval()
        if interval:
            self._watchdog = loop.create_task(self._feed_watchdog(interval))

    @staticmethod
    async def _feed_watchdog(interval: float) -> None:
        """Ping systemd's watchdog from the event loop itself. A filter
        whose loop is stuck stops every page of every filtered account
        with no message; with the pings gone, systemd kills it (leaving a
        core dump that says where it was stuck) and starts it again."""
        import asyncio

        while True:
            _sd_notify("WATCHDOG=1")
            await asyncio.sleep(interval)

    async def _flush_usage(self) -> None:
        import asyncio

        while True:
            await asyncio.sleep(usage_mod.FLUSH_SECONDS)
            self.usage.flush()

    def done(self) -> None:
        task = getattr(self, "_image_status_task", None)
        if task is not None:
            task.cancel()
        self.vision.close(wait=False)
        self.usage.flush()
        self._calm_flush(force=True)

    @staticmethod
    def _timed(flow: http.HTTPFlow, started: float) -> None:
        """Add the time since `started` to this request's time in the filter."""
        flow.metadata["kosher_filter_s"] = \
            flow.metadata.get("kosher_filter_s", 0.0) + time.perf_counter() - started

    def _tally(self, flow: http.HTTPFlow) -> None:
        """Count one finished request, once. Never lets counting become a
        filtering problem."""
        try:
            metadata = flow.metadata
            if metadata.get("kosher_tallied"):
                return
            metadata["kosher_tallied"] = True
            uid = metadata.get("kosher_uid")
            if uid is None:
                return
            response = flow.response
            stream = getattr(response, "stream", False)
            if response is None:
                received = 0
            elif callable(stream):
                received = 0  # refused as it arrived; nothing reached the person
            elif stream:
                # Let through without being held, so never in memory to
                # measure; the length the server declared is the best count.
                received = _content_length(flow) or 0
            else:
                received = len(_body(response))
            sent = len(_body(flow.request))
            self.usage.add(uid, requests=1, bytes_in=received, bytes_out=sent)
            media = bool(metadata.get("kosher_media"))
            if not media and response is not None:
                try:
                    media = _is_image(flow) or _is_video(flow)
                except Exception:  # noqa: BLE001 - classification is a convenience
                    media = False
            self.usage.latency(uid, metadata.get("kosher_filter_s", 0.0),
                               media=media)
        except Exception:  # noqa: BLE001 - the numbers are a convenience
            log.debug("could not count usage", exc_info=True)

    def _count(self, flow: http.HTTPFlow, **counts: int) -> None:
        try:
            self.usage.add(flow.metadata.get("kosher_uid"), **counts)
        except Exception:  # noqa: BLE001 - the numbers are a convenience
            log.debug("could not count usage", exc_info=True)

    def request(self, flow: http.HTTPFlow) -> None:
        started = time.perf_counter()
        try:
            self._request(flow)
        finally:
            self._timed(flow, started)

    async def responseheaders(self, flow: http.HTTPFlow) -> None:
        started = time.perf_counter()
        try:
            await self._responseheaders(flow)
        finally:
            self._timed(flow, started)

    async def response(self, flow: http.HTTPFlow) -> None:
        started = time.perf_counter()
        try:
            await self._response(flow)
        finally:
            self._timed(flow, started)
            self._tally(flow)

    def error(self, flow: http.HTTPFlow) -> None:
        """A request that failed still went through the filter."""
        self._tally(flow)

    def _request(self, flow: http.HTTPFlow) -> None:
        # Everything reaching this proxy belongs to a filtered user: only
        # their traffic is redirected here.
        uid = self._uid_of(flow)
        if self._mode(uid) == "whitelist" and self._portal_host(flow.request.pretty_host):
            uid = PORTAL_UID
        flow.metadata["kosher_uid"] = uid
        # A new request must not inherit a settled badge while it waits for
        # upstream headers. Keep the previous result only for a possible 304.
        self._image_status(flow, None)
        mode = self._mode(uid)
        if mode == "none":
            self._block(flow, flow.request.pretty_url, " because its account has no policy", why="identity")
            return
        # Before URL allow/bypass rules: permitting a website is never a
        # grant for it to become another resolver (F4).
        if webguard.doh_request(flow.request.path, flow.request.headers):
            self._block(flow, flow.request.pretty_url, " because encrypted DNS is not allowed", why="encrypted-dns")
            return
        host = flow.request.pretty_host or ""
        if mode in ("dnsfilter", "whitelist"):
            reason = self._name_refusal(uid, host)
            if reason:
                self._block(flow, flow.request.pretty_url, " because " + reason, why="hostname")
                return
            flow.metadata["kosher_name_only"] = True
        server = getattr(flow, "server_conn", None)
        if server is not None:
            port = getattr(flow.request, "port", None) or (443 if flow.request.pretty_url.startswith("https:") else 80)
            lan = self._lan_permission(uid, host, flow.request.pretty_url)
            private = getattr(self, "_private_upstreams", {}).get((id(flow.client_conn), host, port), False)
            peer = getattr(server, "peername", None)
            if peer:
                private = private or webguard.nonpublic_address(peer[0])
            if private and not lan:
                self._block(flow, flow.request.pretty_url, " because private-network access needs an explicit site permission", why="private-network")
                return
            self._permit_upstream(server, host, port, lan, flow.client_conn)
            # The HTTP layer derives its connection target from request.host
            # after this hook. Updating only server_conn.address is lost in
            # transparent/reverse mode when Host differs from the address.
            flow.request.host = host
        if mode in ("dnsfilter", "whitelist"):
            return
        _force_safesearch(flow)

        if uid == CHANNEL_SEARCH_UID:
            # The unprivileged channel finder is given no general network
            # access: exact HTTPS origin, method and API path. Checking the
            # URL's authority also refuses a misleading Host header/port.
            try:
                target = urlsplit(flow.request.pretty_url)
                permitted = (target.scheme == "https" and target.hostname == "www.youtube.com"
                             and target.port in (None, 443) and target.username is None
                             and flow.request.pretty_host == "www.youtube.com"
                             and target.path == "/youtubei/v1/search"
                             and flow.request.method == "POST")
            except ValueError:
                permitted = False
            if not permitted:
                self._refuse(flow, 403, "channel search may only ask YouTube for channels")
            return

        # A Nix build is held to the strictest developer account's filter
        # (#199); bare addresses are refused below as for everyone.
        if uid == BUILDER_UID and self._refuse_build_source(flow):
            return

        # Reserved on every host, because the form is posted to the
        # blocked site's own origin (see REQUEST_PATH). The site never
        # sees it.
        if flow.request.method == "POST" and \
                flow.request.path.split("?", 1)[0] == REQUEST_PATH:
            self._handle_request_form(flow, uid)
            return
        if self._serve_page_filter(flow, uid):
            return
        if self._serve_calm(flow, uid):
            return

        query = _search_query(flow)
        if query is not None:
            params = urlencode({"q": query})
            flow.response = http.Response.make(
                302, b"", {"Location": f"{LOCAL_SEARCH}?{params}",
                           "Cache-Control": "no-store"})
            return

        if YouTube.applies(flow.request.pretty_host):
            header = YouTube.restrict_header(self.policy.youtube_for(uid))
            if header:
                # Per-user rather than blanket: a family may want shiurim
                # unrestricted for a parent and strict for a child.
                flow.request.headers["YouTube-Restrict"] = header

        rules = self.policy.rules_for(uid)

        url = flow.request.pretty_url
        action, pattern = decide(rules, url)
        if action == BLOCK:
            log.info("blocked uid=%s %s (rule: %s)", uid, url, pattern)
            self._block(flow, url, "", why=f"rule:{pattern}")
            return

        # A bypass rule (#273) is the administrator's word that nothing on
        # these pages is to be filtered: no categories, no judging of the
        # page, its pictures, its video or its words. The response hooks
        # see the mark and pass the answer through as it came. A page's
        # own pictures and scripts come on later requests, so a request
        # made by a bypassed page (its Referer) is bypassed with it.
        referer_action = self._referer_action(rules, flow)
        if action == BYPASS or referer_action == BYPASS:
            flow.metadata["kosher_bypass"] = True
            return
        # Pictures allowed: a picture this page shows, or one at an address
        # the rule names, is shown as it is. The page itself is allowed
        # like any other (pattern set), and its video and words are judged.
        if action == PICTURES or referer_action == PICTURES:
            flow.metadata["kosher_pictures"] = True
        if action == PICTURES:
            flow.metadata["kosher_pictures_page"] = True

        # An explicit allow rule beats the category lists, so an admin can
        # permit one site from a category they otherwise block.
        if pattern is None:
            # No name, no category, no judgement: an address is blocked
            # unless an allow rule names it (the escape hatch for a printer
            # or a NAS the family reaches by address).
            if is_bare_address(flow.request.pretty_host) and \
                    not self._portal_host(flow.request.pretty_host):
                log.info("blocked uid=%s %s (an address, not a site)", uid, url)
                self._block(flow, url, " because it names an address rather "
                            "than a site", why="address")
                return
            blocked = self.policy.blocked_categories_for(uid)
            hit = self._blocked_categories_of(flow.request.pretty_host or "", uid)
            if hit:
                names = ", ".join(sorted(hit))
                log.info("blocked uid=%s %s (category: %s)", uid, url, names)
                self._block(flow, url, f" because it is {names}",
                            why="category:" + ",".join(sorted(hit)))
                return

            # A department on a shop the family uses. Read from the
            # address, so it costs microseconds and happens before the
            # page is fetched.
            if siterules_mod.GATING_CATEGORY in blocked:
                why = self.siterules.reason(url) or self._blocked_shop_search(url)
                if why:
                    log.info("blocked uid=%s %s (%s)", uid, url, why)
                    self._block(flow, url, f" because it is {why}",
                                why=f"shop:{why}")



    # ---- what to hold and what to let through as it arrives ----------------

    async def _responseheaders(self, flow: http.HTTPFlow) -> None:
        """Decide, from the headers alone, whether the body must be held.

        mitmproxy buffers every response body before `response` runs unless
        told otherwise here. The filter only ever reads pages, pictures and
        the clips it samples; holding downloads and streams as well cost the
        memory and the stall that made the machine feel slow. A clip that
        must be refused is refused HERE, before a byte of it is fetched.
        """
        uid = flow.metadata.get("kosher_uid")
        if uid is None:
            # Not a filtered account's connection (see response): nothing
            # to inspect, so nothing to hold.
            flow.response.stream = True
            return
        if _is_image(flow) or _is_video(flow):
            # Remember the original kind: a refused clip is replaced by a
            # plain-text answer, and its time still belongs with media.
            flow.metadata["kosher_media"] = True
        content_type = (flow.response.headers.get("content-type") or "").lower()
        if content_type.split(";", 1)[0].strip() == "application/dns-message":
            self._block(flow, flow.request.pretty_url, " because encrypted DNS is not allowed", why="encrypted-dns")
            return
        if flow.metadata.get("kosher_name_only"):
            flow.response.stream = True
            return
        if flow.metadata.get("kosher_bypass"):
            # A bypass rule (#273): through as it came, body unread.
            flow.response.stream = True
            return
        if flow.metadata.get("kosher_pictures_page"):
            # A page whose pictures are allowed: its pictures from another
            # host (a CDN) must name the page in full for a page or folder
            # rule to reach them, and by default a browser names only the
            # site. For the administrator's chosen pages alone.
            flow.response.headers["Referrer-Policy"] = PICTURES_REFERRER_POLICY
        if flow.response.status_code == 304 and (
                _is_image(flow) or "kosher_previous_image_status" in flow.metadata):
            # The browser reuses its cached representation. There are no
            # pixels here to judge, and an empty body is not an exempt icon.
            self._restore_image_status(flow)
            flow.response.stream = True
            return

        content_type = (flow.response.headers.get("content-type") or "").lower()
        if content_type.startswith(PLAYLIST_TYPES):
            return  # small text; response() decides
        if _is_video(flow):
            decision = await self._video_decision_async(flow, uid)
            if decision == "stream":
                flow.response.stream = True
            elif decision == "refuse":
                await self._refuse_video_async(flow, before_body=True)
            elif decision == "sample":
                await self._sample_video(flow, uid)
            return  # "hold": sampled in response()
        if _is_image(flow):
            level = self.policy.media_level_for(uid)
            flow.metadata["kosher_image_status_level"] = level
            if YouTube.is_moving_thumbnail(flow.request.pretty_host or "",
                                           getattr(flow.request, "path", "") or ""):
                return  # response() decides: it may be a video in a picture
            if flow.metadata.get("kosher_pictures"):
                self._image_status(flow, "not_checked")
                flow.response.stream = True
                return
            if level == "none":
                flow.response.stream = True
            elif self._recently_clean(flow, level):
                self._image_status(flow, "checked")
                flow.response.stream = True
            else:
                self._image_status(flow, "checking")
            return
        if "text/html" in content_type or YouTube.applies(flow.request.pretty_host) \
                or self.siterules.is_suggestions(flow.request.pretty_url):
            return
        length = _content_length(flow)
        if content_type.startswith(STREAM_TYPES) or (
                length is not None and length > STREAM_LARGE_BYTES
                and not content_type.startswith("text/")):
            flow.response.stream = True

    async def _response(self, flow: http.HTTPFlow) -> None:
        # Async so that a picture being judged, or a clip being sampled,
        # waits on its own: the synchronous hook held the proxy's one event
        # loop for up to the detection deadline per picture, and every other
        # connection on the machine stood still with it.
        uid = flow.metadata.get("kosher_uid")
        if uid is None or flow.metadata.get("kosher_name_only"):
            return
        if flow.response is not None and (_is_image(flow) or _is_video(flow)):
            flow.metadata["kosher_media"] = True
        if getattr(flow.response, "stream", False):
            return  # let through as it arrived; there is no body to read

        image, video = _is_image(flow), _is_video(flow)
        preview_refused = image and self._youtube_preview_blocked(flow, uid)
        filter_media = (image or video) and self.policy.media_level_for(uid) != "none"
        if (filter_media or preview_refused) and not await self._decode_media_response(flow):
            if image:
                await self._blank_image_async(flow, body=b"", state="unavailable")
            else:
                await self._video_settle_async(
                    flow, uid, self.policy.media_level_for(uid), None)
            return

        if image:
            if preview_refused:
                await self._blank_image_async(flow)
                return
            await self._filter_image_async(flow, uid)
            return

        if video:
            await self._filter_video_async(flow, uid)
            return

        if YouTube.applies(flow.request.pretty_host):
            self._filter_youtube(flow, uid)
        elif self.siterules.is_suggestions(flow.request.pretty_url):
            self._filter_suggestions(flow, uid)
        else:
            self._filter_page(flow, uid)
        # The calmer sites run last, on whatever the content filters let
        # through: a page they blocked is theirs, not ours to soften.
        self._calm_filter(flow, uid)

    @staticmethod
    def _decode_media_bytes(raw: bytes, content_encoding: str) -> bytes:
        from mitmproxy.net import encoding

        body = encoding.decode(raw, content_encoding)
        if not isinstance(body, bytes):
            raise ValueError("HTTP content encoding did not produce bytes")
        return body

    async def _decode_media_response(self, flow: http.HTTPFlow) -> bool:
        """Decode HTTP compression once, without making content getters block.

        Workers see only bytes and an encoding string. The loop then
        normalizes the response so later getters and replacements cannot
        decompress or recompress media on the loop.
        """
        import asyncio

        response = flow.response
        content_encoding = response.headers.get("content-encoding")
        raw = getattr(response, "raw_content", None)
        if not content_encoding or content_encoding.lower() == "identity" or raw is None:
            return True
        try:
            body = await asyncio.wait_for(self.vision.prepare_async(
                self._decode_media_bytes, raw, content_encoding),
                self.IMAGE_FINALIZE_TIMEOUT)
        except Exception:  # noqa: BLE001 - invalid/late decoding is unjudged
            log.debug("could not decode media response", exc_info=True)
            return False
        self._clear_media_representation_headers(response)
        response.raw_content = body
        if "transfer-encoding" in response.headers:
            response.headers.pop("content-length", None)
        else:
            response.headers["content-length"] = str(len(body))
        return True

    @staticmethod
    def _clear_media_representation_headers(response) -> None:
        # A decoded or replaced body must not retain encoding/integrity
        # headers describing the original representation.
        for name in ("content-encoding", "content-md5", "digest", "content-digest",
                     "repr-digest", "etag"):
            response.headers.pop(name, None)

    def _youtube_limited(self, uid: int) -> bool:
        """Whether this account has YouTube limits of any kind."""
        settings = self.policy.youtube_for(uid)
        return bool(settings.get("allowed_channels") or settings.get("blocked_categories"))

    def _youtube_preview_blocked(self, flow: http.HTTPFlow, uid: int) -> bool:
        if not YouTube.is_moving_thumbnail(flow.request.pretty_host or "",
                                           getattr(flow.request, "path", "") or ""):
            return False
        if not self._youtube_limited(uid):
            return False
        log.info("hid a YouTube hover preview for uid=%s", uid)
        return True

    def _youtube_preview_refused(self, flow: http.HTTPFlow, uid: int) -> bool:
        """Synchronous helper for tools; the response hook hides off-loop."""
        if not self._youtube_preview_blocked(flow, uid):
            return False
        self._blank_image(flow)
        return True

    def _blocked_shop_search(self, url: str) -> str | None:
        """A search typed into a shop's own box.

        The department rules cover navigating TO a department; the search
        box on the same page walks straight past them.
        """
        why = self.siterules.blocked_search(url)
        if why:
            return why
        text = self.siterules.search_text(url)
        if text and self.blocklist.contains_any(text):
            return "a blocked search"
        return None

    def _is_blocked_suggestion(self, uid: int):
        """A test for one autocomplete entry, or None if none is needed."""
        blocked = self.policy.blocked_categories_for(uid)
        if siterules_mod.GATING_CATEGORY not in blocked:
            return None
        tolerance = self._content_tolerance(uid)

        def is_blocked(text: str) -> bool:
            if self.blocklist.contains_any(text):
                return True
            # A suggestion is a few words, not a page: the scorer needs
            # more evidence than one exists, so the department term list
            # is what answers here.
            if self.siterules.blocked_term(text):
                return True
            return self.scorer.score(text).at_least(tolerance)

        return is_blocked

    def _filter_suggestions(self, flow: http.HTTPFlow, uid: int) -> None:
        is_blocked = self._is_blocked_suggestion(uid)
        if is_blocked is None:
            return
        filtered = suggest_mod.filter_json(flow.response.content or b"",
                                           is_blocked)
        if filtered is None:
            return
        flow.response.content = filtered
        flow.response.headers["x-kosheros"] = "suggestions-filtered"
        # The body changed, so any length or integrity header on it is now
        # a lie the browser would enforce.
        flow.response.headers.pop("content-length", None)

    def _strip_shop_navigation(self, flow, host: str, body: str):
        """Take the offending items out of a covered page.

        A shop names its whole catalogue in the navigation of every page.
        Scoring that gives two bad answers and no good one: strictly, and
        Amazon is blocked outright; loosely, and the sidebar stays on
        screen. Removing the items is neither — the words are gone and
        what is left is a page about socks, which can then be judged as
        strictly as anything else.
        """
        spec = self.siterules.strip_spec(host)
        if spec is None:
            return body, False
        tags, is_blocked, quick = spec
        stripped, removed = elementfilter_mod.strip(
            body, is_blocked, tags=tags, quick_reject=quick)
        if removed:
            log.info("removed %d navigation item(s) from %s", removed, host)
            flow.response.text = stripped
            flow.response.headers["x-kosheros"] = f"items-removed={removed}"
        # True means the page was small enough to rewrite, so what is left
        # can be judged strictly — not that anything was actually removed.
        return stripped, len(body) <= elementfilter_mod.MAX_PAGE

    def _content_tolerance(self, uid: int, host: str = "",
                           stripped: bool = False) -> str:
        """How much a page may say before it is blocked for this user.

        Driven by the media level, but never weaker than what the blocked
        categories already imply: an account that blocks immodest sites did
        not ask to read an immodest page on a site it does not block.

        On a shop with rules of its own, the floor stops at "suggestive".
        Those sites carry their whole department list in the navigation of
        every page — an Amazon search for socks names lingerie, bras,
        panties and swimwear in the sidebar and scores immodest on that
        alone. Blocking it would be an outage, not a filter. The precise
        rules (department addresses, the search box, autocomplete) are what
        handle immodest there; the scorer is only the backstop for worse.
        """
        level = self.policy.media_level_for(uid)
        tolerance = CONTENT_TOLERANCE.get(level, content_mod.NSFW)
        if siterules_mod.GATING_CATEGORY in self.policy.blocked_categories_for(uid):
            floor = content_mod.IMMODEST
            if host and self.siterules.covers(host) and not stripped:
                # The navigation could not be removed (too large a page, a
                # parse that failed), so its catalogue vocabulary is still
                # in the text and would convict a page about socks.
                floor = content_mod.SUGGESTIVE
            if content_mod.SEVERITY[tolerance] > content_mod.SEVERITY[floor]:
                tolerance = floor
        return tolerance

    def _filter_page(self, flow: http.HTTPFlow, uid: int) -> None:
        """Judge a page by its words when no list has anything to say about it.

        Domain lists are the backbone of the filter, but they only know
        sites somebody has already catalogued. A page on a host nothing has
        classified is exactly what gets through, and here — unlike at the
        DNS layer — we can simply read it.
        """
        level = self.policy.media_level_for(uid)
        language_filter = self.policy.language_filter_for(uid)
        immodest_blocked = siterules_mod.GATING_CATEGORY in \
            self.policy.blocked_categories_for(uid)
        if level == "none" and language_filter == "off" and not immodest_blocked:
            return
        content_type = (flow.response.headers.get("content-type") or "").lower()
        if "text/html" not in content_type:
            return
        self._remember_last_page(uid, flow.request.pretty_url)
        body = flow.response.get_text(strict=False) or ""
        if not body:
            return
        stripped = False
        if level == "all" and "data:image/" in body \
                and not flow.metadata.get("kosher_pictures"):
            # Shopping sites inline thumbnails as data: URIs straight into
            # the HTML, so they never appear as image responses at all —
            # and "block all pictures" showed pictures. Replace every
            # inline image with the blank, and write the page back.
            body = DATA_IMAGE_RE.sub(BLANK_DATA_URI, body)
            flow.response.text = body
            stripped = True
        if immodest_blocked:
            body, nav_stripped = self._strip_shop_navigation(
                flow, flow.request.pretty_host or "", body)
            stripped = stripped or nav_stripped
        text = content_mod.visible_text(body[:MAX_SCORED_BYTES])

        if language_filter != "off" and self.wordlist.contains_any(text):
            if language_filter == "block":
                self._block(flow, flow.request.pretty_url,
                            " because of the language on it", why="language")
                return
            cleaned, count = language_mod.clean_html(body, self.wordlist)
            if count:
                flow.response.text = cleaned
                flow.response.headers["x-kosheros"] = f"language-cleaned={count}"
            # The page has been rewritten; score the cleaned copy below.
            text = content_mod.visible_text(cleaned[:MAX_SCORED_BYTES])

        if level == "none" and not immodest_blocked:
            # Nothing to judge the page by; the language filter alone,
            # and the page keeps it for what it adds later.
            self._inject_page_script(flow, language_filter, judge=False)
            return
        # An explicit ALLOW rule is the administrator overriding the
        # machine's judgement for this page; the content scorer must honour
        # it. It did not: rules were only consulted in the request hook, so
        # allowing a wrongly-blocked site changed nothing — the response
        # scorer blocked it again a moment later.
        action, pattern = decide(self.policy.rules_for(uid),
                                 flow.request.pretty_url)
        if action != BLOCK and pattern is not None:
            self._inject_page_script(flow, language_filter, judge=False)
            return
        tolerance = self._content_tolerance(
            uid, flow.request.pretty_host or "", stripped)
        verdict = self.scorer.score(text)
        self._remember_page(flow.request.pretty_url, verdict.level)
        if verdict.at_least(tolerance):
            log.info("blocked uid=%s %s (content: %s, %d points, %s)",
                     uid, flow.request.pretty_url, verdict.level,
                     verdict.points, ", ".join(verdict.hits))
            self._block(flow, flow.request.pretty_url,
                        f" because the page reads as {verdict.level}",
                        why=f"content:{verdict.level}")
            return
        # The page passed as it arrived; what it renders afterwards is
        # judged by the same scorer, from inside the page.
        self._inject_page_script(flow, language_filter, judge=True)

    # ---- the page filter: what the page shows after it arrived ----------------
    #
    # A chat message, a feed item, a search result fetched as JSON and
    # drawn by script never passes through the proxy as text. A script of
    # ours in the page sees it: the same word list, as the same patterns,
    # over every text node the page adds; and the words the page adds,
    # sent back here to be judged by the same scorer with the same
    # tolerance. Three reserved addresses on every host, answered here.

    _page_script_cache: tuple[bytes, str] | None = None
    _words_cache: tuple[bytes, str] | None = None

    def _page_script(self) -> tuple[bytes, str]:
        if self._page_script_cache is None:
            body = PAGE_SCRIPT.read_bytes()
            self._page_script_cache = (body, '"' + hashlib.sha256(body).hexdigest()[:32] + '"')
        return self._page_script_cache

    def _words_payload(self) -> tuple[bytes, str]:
        """The word list as the page needs it: the per-script patterns
        with their one group, and each word's own pattern and replacement
        (language.py builds both; the page names a hit the same way)."""
        if self._words_cache is None:
            wl = self.wordlist
            patterns = [{"presence": p.pattern if p is not None else None,
                         "pattern": pat.pattern}
                        for p, pat in getattr(wl, "_patterns", [])]
            words = [[w, language_mod.word_pattern(w), wl.replacements[w]]
                     for w in getattr(wl, "_order", [])]
            body = json.dumps({"patterns": patterns, "words": words},
                              ensure_ascii=False).encode()
            self._words_cache = (body, '"' + hashlib.sha256(body).hexdigest()[:32] + '"')
        return self._words_cache

    @staticmethod
    def _cached(flow: http.HTTPFlow, body: bytes, etag: str, content_type: str,
                vary: str = "") -> None:
        headers = {"ETag": etag, "Cache-Control": "public, max-age=86400"}
        if vary:
            headers["Vary"] = vary
        if flow.request.headers.get("if-none-match") == etag:
            flow.response = http.Response.make(304, b"", headers)
            return
        flow.response = http.Response.make(
            200, body, {"Content-Type": content_type, "X-Content-Type-Options": "nosniff",
                        **headers})

    # Every page the script goes into gets a token of its own on the tag,
    # signed for this account and this host, and the script sends it back
    # with each call. Without it the judge and the word list answer 403:
    # a page cannot, by naming the reserved path, have a block written to
    # the log under any address it likes, nor read the list; and a block
    # the page reported is marked as such. The token is in the page, so
    # the page's own scripts could read it (the tag drops it once the
    # script has it); what the token settles is where a call came from.
    _page_secret: bytes | None = None
    _judge_calls: OrderedDict | None = None
    MAX_JUDGE_COUNTERS = 1024

    def _page_token(self, uid, host: str) -> str:
        if self._page_secret is None:
            self._page_secret = secrets.token_bytes(32)
        nonce = secrets.token_urlsafe(12)
        return f"{nonce}.{self._page_sign(uid, host, nonce)}"

    def _page_sign(self, uid, host: str, nonce: str) -> str:
        message = f"{uid}:{(host or '').lower()}:{nonce}".encode()
        return hmac.new(self._page_secret, message, hashlib.sha256).hexdigest()[:32]

    def _page_token_ok(self, flow: http.HTTPFlow, uid) -> bool:
        token = flow.request.headers.get(PAGE_TOKEN_HEADER) or ""
        nonce, _, signature = token.partition(".")
        if not nonce or not signature or self._page_secret is None:
            return False
        return hmac.compare_digest(signature, self._page_sign(uid, flow.request.pretty_host, nonce))

    def _judge_allowed(self, token: str) -> bool:
        """At most JUDGE_CALLS_PER_MINUTE judge calls per page: the script
        sends a batch every two seconds, so a page that asks far more is
        not the script."""
        if self._judge_calls is None:
            self._judge_calls = OrderedDict()
        now = time.monotonic()
        started, count = self._judge_calls.pop(token, (now, 0))
        if now - started >= 60:
            started, count = now, 0
        self._judge_calls[token] = (started, count + 1)
        while len(self._judge_calls) > self.MAX_JUDGE_COUNTERS:
            self._judge_calls.popitem(last=False)
        return count < JUDGE_CALLS_PER_MINUTE

    @staticmethod
    def _refuse(flow: http.HTTPFlow, status: int, error: str) -> None:
        flow.response = http.Response.make(
            status, json.dumps({"blocked": False, "error": error}).encode(),
            {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"})

    def _serve_page_filter(self, flow: http.HTTPFlow, uid) -> bool:
        """Answer the page filter's three addresses. True when answered."""
        path = flow.request.path.split("?", 1)[0]
        if path == SCRIPT_PATH and flow.request.method == "GET":
            body, etag = self._page_script()
            self._cached(flow, body, etag, "application/javascript; charset=utf-8")
            return True
        if path == WORDS_PATH and flow.request.method == "GET":
            if not self._page_token_ok(flow, uid):
                self._refuse(flow, 403, "the word list is for the page filter's script")
                return True
            body, etag = self._words_payload()
            self._cached(flow, body, etag, "application/json; charset=utf-8",
                         vary=PAGE_TOKEN_HEADER)
            return True
        if path == IMAGE_STATUS_PATH and flow.request.method == "POST":
            if not self._page_token_ok(flow, uid):
                self._refuse(flow, 403, "no page token")
            elif not self._judge_allowed("images:" + flow.request.headers.get(PAGE_TOKEN_HEADER)):
                self._refuse(flow, 429, "too many image status requests")
            else:
                self._serve_image_status(flow, uid)
            return True
        if path == JUDGE_PATH and flow.request.method == "POST":
            if not self._page_token_ok(flow, uid):
                self._refuse(flow, 403, "no page token")
            elif not self._judge_allowed(flow.request.headers.get(PAGE_TOKEN_HEADER)):
                self._refuse(flow, 429, "too many calls from one page")
            else:
                self._judge_rendered(flow, uid)
            return True
        return False

    def _judge_rendered(self, flow: http.HTTPFlow, uid) -> None:
        """Judge what a page rendered after it arrived, by the rules that
        judged the page: a listed word in block mode, or the content
        scorer with this account's tolerance. The answer carries the
        block page when there is one, for the script to show."""
        from urllib.parse import urlsplit

        try:
            body = json.loads(flow.request.get_text(strict=False) or "{}")
        except ValueError:
            body = {}
        url = str(body.get("url") or "")[:2048]
        host = urlsplit(url).hostname or flow.request.pretty_host or ""
        if host.lower() != (flow.request.pretty_host or "").lower():
            # The page names itself; a block is logged under the page it
            # came from and no other.
            self._refuse(flow, 403, "the address is not this page's")
            return
        verdict_level, because, why = "", "", ""
        word = str(body.get("language") or "")[:64]
        if word and self.policy.language_filter_for(uid) == "block" \
                and self.wordlist.contains_any(word):
            because, why = " because of the language on it", "language"
        text = str(body.get("text") or "")[:MAX_JUDGED_BYTES]
        if not because and text:
            action, pattern = decide(self.policy.rules_for(uid), url)
            if action != BLOCK and pattern is not None:
                text = ""   # an allow rule is the administrator's word
        if not because and text:
            tolerance = self._content_tolerance(uid, host, False)
            verdict = self.scorer.score(text)
            verdict_level = verdict.level
            if verdict.at_least(tolerance):
                because = f" because the page reads as {verdict.level}"
                why = f"content:{verdict.level}"
                log.info("blocked uid=%s %s (rendered content: %s, %d points, %s)",
                         uid, url, verdict.level, verdict.points, ", ".join(verdict.hits))
        if because:
            self._note(activity_mod.BLOCK, flow, url=url, why=why, source="page")
            page = BLOCK_PAGE.format(style=BLOCK_STYLE, url=_escape(url),
                                     because=_escape(because), why=_escape(why),
                                     request_path=REQUEST_PATH)
            answer = {"blocked": True, "why": why, "page": page}
        else:
            answer = {"blocked": False, "level": verdict_level}
        flow.response = http.Response.make(
            200, json.dumps(answer).encode(),
            {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"})

    def _inject_page_script(self, flow: http.HTTPFlow, language_filter: str,
                            judge: bool) -> None:
        """Put the page filter into an HTML page that is being let through.

        Only where it has something to do: a language setting other than
        off, or a page whose rendered content is to be judged. A page
        that names a script nonce in its Content-Security-Policy gets
        the nonce on the tag, so the policy lets it run; 'self' covers
        it otherwise, since the address is the page's own origin.
        """
        uid = (getattr(flow, "metadata", None) or {}).get("kosher_uid")
        media = self.policy.media_level_for(uid) != "none"
        if language_filter == "off" and not judge and not media:
            return
        content_type = (flow.response.headers.get("content-type") or "").lower()
        if "text/html" not in content_type:
            return
        body = flow.response.get_text(strict=False) or ""
        if not body or SCRIPT_PATH in body:
            return
        if not _is_markup(body):
            # Labelled text/html but not a page: Cloudflare's bot check
            # answers its own requests with base64 under that label, and
            # a tag added to the end broke its decoding, so the check
            # failed and Linear said it could not verify the account (#215).
            return
        uid = (getattr(flow, "metadata", None) or {}).get("kosher_uid")
        token = self._page_token(uid, flow.request.pretty_host)
        version = self._page_script()[1].strip('"')
        attrs = (f'src="{SCRIPT_PATH}?v={version}" data-kosheros-language="{language_filter}" '
                 f'data-kosheros-judge="{"1" if judge else "0"}" '
                 f'data-kosheros-images="{"1" if media else "0"}" '
                 f'data-kosheros-token="{token}" defer')
        csp = flow.response.headers.get("content-security-policy") or ""
        nonce = re.search(r"'nonce-([A-Za-z0-9+/=_-]+)'", csp)
        if nonce:
            attrs += f' nonce="{nonce.group(1)}"'
        tag = f"<script {attrs}></script>"
        at = _injection_point(body)
        if at is None:
            return  # the page ends inside a script; nowhere safe to put it
        body = body[:at] + tag + body[at:]
        flow.response.text = body
        flow.response.headers["x-kosheros-page"] = "filter-script"

    MAX_REMEMBERED_PAGES = 64

    def _remember_page(self, url: str, level: str) -> None:
        if level == content_mod.CLEAN:
            self.page_levels.pop(url, None)
            return
        self.page_levels[url] = level
        while len(self.page_levels) > self.MAX_REMEMBERED_PAGES:
            self.page_levels.pop(next(iter(self.page_levels)))

    def _referring_page_level(self, flow: http.HTTPFlow) -> str:
        """What the page this picture is on was judged to be."""
        referer = flow.request.headers.get("referer") or ""
        return self.page_levels.get(referer, "")

    # Short-lived, page-origin-scoped status; never a browsing-history API.
    IMAGE_STATUS_TTL = 120
    MAX_IMAGE_STATUSES = 4096

    @staticmethod
    def _image_origin(url: str) -> str:
        try:
            parts = urlsplit(url)
            if parts.scheme in ("http", "https") and parts.hostname:
                port = parts.port
                default = 443 if parts.scheme == "https" else 80
                host = parts.hostname.lower()
                if ":" in host:
                    host = f"[{host}]"  # keep IPv6 addresses distinct from ports
                return f"{parts.scheme}://{host}" + (
                    f":{port}" if port is not None and port != default else "")
        except ValueError:
            pass
        return ""

    def _image_status(self, flow: http.HTTPFlow, state: str | None) -> None:
        uid = flow.metadata.get("kosher_uid")
        origin = self._image_origin(flow.request.headers.get("referer") or "")
        if uid is None or not origin:
            return  # no page provenance: do not expose the observation
        url = flow.request.pretty_url.split("#", 1)[0]
        if len(url) > 2048:
            return
        key = (uid, origin, url)
        if state is None:
            previous = self.__dict__.get("_image_statuses", {}).pop(key, None)
            if previous and previous[1] != "checking":
                flow.metadata["kosher_previous_image_status"] = (key, previous)
            return
        statuses = self.__dict__.setdefault("_image_statuses", OrderedDict())
        level = flow.metadata.get("kosher_image_status_level")
        if level is None:
            level = self.policy.media_level_for(uid)
        statuses[key] = (time.monotonic(), state, level)
        statuses.move_to_end(key)
        while len(statuses) > self.MAX_IMAGE_STATUSES:
            statuses.popitem(last=False)

    def _restore_image_status(self, flow: http.HTTPFlow) -> None:
        previous = flow.metadata.pop("kosher_previous_image_status", None)
        if previous is None:
            return
        key, entry = previous
        if (time.monotonic() - entry[0] > self.IMAGE_STATUS_TTL
                or entry[2] != self.policy.media_level_for(key[0])):
            return
        statuses = self.__dict__.setdefault("_image_statuses", OrderedDict())
        if key in statuses:
            return  # a concurrent request has already published newer state
        statuses[key] = entry
        while len(statuses) > self.MAX_IMAGE_STATUSES:
            statuses.popitem(last=False)

    def _serve_image_status(self, flow: http.HTTPFlow, uid) -> None:
        raw = flow.request.get_text(strict=False) or ""
        if len(raw) > 20_000:
            self._refuse(flow, 413, "too many image addresses")
            return
        try:
            body = json.loads(raw)
            urls = body.get("urls") if isinstance(body, dict) else None
            if not isinstance(urls, list) or len(urls) > 64:
                raise ValueError()
        except (ValueError, TypeError):
            self._refuse(flow, 400, "expected up to 64 image addresses")
            return
        origin = self._image_origin(flow.request.pretty_url)
        now = time.monotonic()
        level = self.policy.media_level_for(uid)
        statuses = self.__dict__.get("_image_statuses", {})
        result = {}
        for url in urls:
            if not isinstance(url, str) or len(url) > 2048:
                continue
            url = url.split("#", 1)[0]
            entry = statuses.get((uid, origin, url))
            if entry and now - entry[0] <= self.IMAGE_STATUS_TTL and entry[2] == level:
                result[url] = entry[1]
        flow.response = http.Response.make(200, json.dumps({"images": result}).encode(),
            {"Content-Type": "application/json", "Cache-Control": "no-store"})

    # ---- pictures ----------------------------------------------------------
    #
    # The picture path is three steps so the same logic serves the proxy
    # (async, off the event loop) and the tests (sync): the free decisions
    # before the model, the decision after its verdict, and the cover.

    def _image_initial_action(self, flow: http.HTTPFlow, uid: int, level: str) -> str:
        """Decide on the loop without decoding or changing the response."""
        body = flow.response.content or b""

        # "all" needs no judgement, which is why it is the only level that
        # is right every time — and it comes BEFORE the small-image gate:
        # "block all pictures" must mean all of them, and shopping sites'
        # thumbnails fit comfortably under any byte floor.
        if level == "all":
            return "hide"

        if len(body) < MIN_IMAGE_BYTES:
            return "pass"  # icons, spacers, tracking pixels

        # Source-based suppression costs nothing and covers the worst of the
        # web: if the page's own domain is in a category this user blocks,
        # its imagery goes too — no model needed and no chance of a model
        # being wrong.
        host = flow.request.pretty_host or ""
        if self._blocked_categories_of(host, uid):
            return "hide"

        # And the catalogue's OWN judgement of the source, independent of
        # what this account blocks for browsing: a site classified adult or
        # immodest (celebrity sites are) hosts imagery to match, so an
        # account that asked for pictures to be filtered gets that site's
        # pictures hidden outright — no model, no borderline misses. Both
        # the image's host and the page it sits on count, because big sites
        # serve their pictures from CDNs.
        sources = IMMODEST_SOURCES.get(level)
        if sources:
            referer = flow.request.headers.get("referer", "")
            referer_host = urlsplit(referer).hostname or ""
            for candidate in (host, referer_host):
                if candidate and (self.categories.categories_of(candidate)
                                  & sources):
                    log.info("hid a picture from %s (source is %s)",
                             candidate,
                             ",".join(sorted(self.categories.categories_of(candidate) & sources)))
                    return "hide"
        return "judge"

    def _image_prejudge(self, flow: http.HTTPFlow, uid: int, level: str) -> bool:
        action = self._image_initial_action(flow, uid, level)
        if action == "hide":
            self._blank_image(flow)
        return action != "judge"

    def _image_verdict_action(self, flow: http.HTTPFlow, uid: int, level: str,
                              verdict) -> str:
        """Apply account and page policy; image bytes stay untouched."""
        if verdict is None:
            # Could not look — no model installed, or it took too long.
            # Hiding is the safe direction, and it is the honest one: an
            # account that asked for pictures to be checked should not
            # quietly get unchecked pictures.
            return "hide"
        # Image-search thumbnails are aggregated pictures of the whole web,
        # shrunk past what the detector can reliably judge — beach and
        # sheer-fabric shots sailed through at "immodest". At the modesty
        # levels, a PERSON in a search thumbnail is reason enough to hide
        # it; a landscape or product shot passes untouched.
        if level in ("immodest", "suggestive", "people") and verdict.has_person \
                and _is_search_thumb(flow.request.pretty_host or ""):
            log.info("hid a search thumbnail with a person for uid=%s", uid)
            return "hide"
        if not vision_mod.hides(level, verdict):
            # The immodest level is the weak one: the detector has no
            # label for a bare arm, so a clothed model in a lingerie
            # catalogue comes back clean. The page's own words and the
            # presence of a person together catch most of that.
            if not vision_mod.in_context(verdict, self._referring_page_level(flow),
                                         CONTENT_TOLERANCE.get(level, "nsfw")):
                self._remember_clean(flow, level)
                return "pass"
            log.info("hid a picture on a page that reads as %s",
                     self._referring_page_level(flow))
            return "hide"
        return "cover"

    @staticmethod
    def _hide_instead_of_cover(body: bytes, verdict, style: str) -> bool:
        # Header parsing and region rasterisation can be expensive too.
        return (imageedit_mod.is_animated(body)
                or (style == imageedit_mod.FROST
                    and imageedit_mod.dominant(body, verdict.regions)))

    def _image_settle(self, flow: http.HTTPFlow, uid: int, level: str,
                      verdict) -> bool:
        self.vision.write_status()
        action = self._image_verdict_action(flow, uid, level, verdict)
        if action == "cover" and self._hide_instead_of_cover(
                flow.response.content or b"", verdict, self._style_for(uid)):
            action = "hide"
        if action == "hide":
            self._blank_image(flow)
        return action != "cover"

    def _style_for(self, uid: int) -> str:
        """How this account wants a kept picture covered (see imageedit)."""
        getter = getattr(self.policy, "cover_style_for", None)
        return getter(uid) if getter else imageedit_mod.FROST

    @staticmethod
    def _cover_key(body: bytes, verdict, style: str) -> str:
        return vision_mod.digest(body) + "|" + style + "|" + ",".join(
            "-".join(str(v) for v in box) for box in verdict.regions)

    def _cover(self, body: bytes, verdict, style: str = imageedit_mod.FROST,
               cache_key: str | None = None) -> bytes | None:
        """The covered picture, from the cache of recent covers when the
        same picture came past a moment ago. CPU work: run on a worker."""
        if cache_key is None:
            cache_key = self._cover_key(body, verdict, style)
        covered = self.covers.get(cache_key)
        if covered is None:
            covered = imageedit_mod.cover(body, verdict.regions, style=style)
            if covered is not None:
                self.covers.put(cache_key, covered)
        return covered

    def _apply_cover(self, flow: http.HTTPFlow, verdict, covered: bytes | None) -> None:
        # Cover only what was found, so the rest of the picture — and the
        # page's layout — survives. If that cannot be done, hide it all.
        if covered is None:
            self._blank_image(flow)
            return
        self._clear_media_representation_headers(flow.response)
        flow.response.content = covered
        flow.response.headers["content-type"] = imageedit_mod.content_type(covered)
        flow.response.headers["x-kosheros"] = f"image-covered={verdict.level}"
        # The body changed; a length header on it would be a lie the
        # browser enforces.
        flow.response.headers.pop("content-length", None)

    def _filter_image(self, flow: http.HTTPFlow, uid: int) -> None:
        """The picture path, synchronously (tests and tools)."""
        level = self.policy.media_level_for(uid)
        if level == "none" or self._image_prejudge(flow, uid, level):
            return
        body = flow.response.content or b""
        verdict = self.vision.verdict(body)
        if self._image_settle(flow, uid, level, verdict):
            return
        self._apply_cover(flow, verdict, self._cover(body, verdict, self._style_for(uid)))

    # HTTP decoding and image finalisation have separate bounded budgets.
    IMAGE_FINALIZE_TIMEOUT = 2.0
    # A burst of already-judged pictures may need several worker turns to
    # cover. Let those finish without hiding normal images, while keeping
    # the wait bounded when a worker is stuck. Includes key preparation.
    IMAGE_COVER_TIMEOUT = 10.0
    # Whole-image average sampling decodes pixels, and the preparation
    # worker competes with active inference on slow CPUs.
    # Give a burst the same bounded finishing window as covers so valid
    # pictures keep their dimensions rather than collapsing to 1x1.
    IMAGE_PLACEHOLDER_TIMEOUT = 10.0
    IMAGE_ADVISORY_TIMEOUT = 0.25

    def _cover_or_hide(self, body: bytes, verdict, style: str,
                       cache_key: str) -> bytes | None:
        if self._hide_instead_of_cover(body, verdict, style):
            return None
        return self._cover(body, verdict, style, cache_key)

    def _publish_image_status(self) -> None:
        """Coalesce status writes; filesystem I/O must not gate responses."""
        import asyncio

        task = getattr(self, "_image_status_task", None)
        if task is not None and not task.done():
            return

        async def publish():
            try:
                await asyncio.wait_for(
                    self.vision.run_async(self.vision.write_status),
                    self.IMAGE_ADVISORY_TIMEOUT)
            except Exception:  # noqa: BLE001 - status is advisory
                log.debug("could not publish image status", exc_info=True)

        self._image_status_task = asyncio.create_task(publish())

    async def _filter_image_async(self, flow: http.HTTPFlow, uid: int) -> None:
        """Only policy and response mutation run on the proxy's event loop."""
        import asyncio

        level = self.policy.media_level_for(uid)
        flow.metadata["kosher_image_status_level"] = level
        if level == "none":
            return
        action = self._image_initial_action(flow, uid, level)
        if action == "hide":
            await self._blank_image_async(flow)
            return
        if action == "pass":
            self._image_status(flow, "not_checked")
            return
        body = flow.response.content or b""
        verdict = await self.vision.verdict_async(body)
        self._publish_image_status()
        action = self._image_verdict_action(flow, uid, level, verdict)
        if action == "pass":
            self._image_status(flow, "checked")
            return
        if action == "hide":
            await self._blank_image_async(flow, state="unavailable" if verdict is None else "hidden")
            return
        style = self._style_for(uid)

        async def cover():
            cache_key = await self.vision.prepare_async(
                self._cover_key, body, verdict, style)
            return await self.vision.run_async(
                self._cover_or_hide, body, verdict, style, cache_key,
                share_key=("cover", cache_key))

        try:
            covered = await asyncio.wait_for(cover(), self.IMAGE_COVER_TIMEOUT)
        except Exception:  # noqa: BLE001 - broken or late covers hide safely
            covered = None
        if covered is None:
            await self._blank_image_async(flow)
        else:
            self._apply_cover(flow, verdict, covered)
            self._image_status(flow, "filtered")

    # ---- video -------------------------------------------------------------

    def _checker(self):
        return getattr(self, "videos", None)

    def _video_source_decision(self, flow: http.HTTPFlow, uid: int) -> str | None:
        """Policy decisions that do not need the cache or decoder."""
        level = self.policy.media_level_for(uid)
        if level == "none":
            return "stream"
        host = flow.request.pretty_host or ""
        if self._blocked_categories_of(host, uid):
            return "refuse"  # a clip from a site this account blocks
        if level not in VIDEO_CHECKED_LEVELS:
            return "refuse"  # "all": no video, as no pictures
        if self._checker() is None:
            return "refuse" if level in VIDEO_STRICT_LEVELS else "stream"
        return None

    def _video_prepared_decision(self, flow: http.HTTPFlow, uid: int,
                                 cached, ready: bool) -> str:
        level = self.policy.media_level_for(uid)
        uncheckable = "refuse" if level in VIDEO_STRICT_LEVELS else "stream"
        if cached is not None:
            return "refuse" if vision_mod.hides(level, cached) else "stream"
        if not ready:
            return uncheckable
        length = _content_length(flow)
        _first, total = _range_info(flow)
        whole = total if total is not None else length
        if _first > 0 or (whole is not None and whole > videocheck_mod.VIDEO_MAX_BYTES):
            # A piece of a file, or a file too big to hold: neither can be
            # judged from what arrives. A player that asks in pieces
            # (Firefox from the first request, every DASH player) and a
            # long file as one MP4 (a shiur) were refused outright at the
            # modesty levels (#271). When the source serves ranges, the
            # clip is judged THROUGH it instead — a few fetches at spread
            # points, once per file (videocheck.sample_remote) — and then
            # this response, and every piece after it, streams.
            ranges = flow.response.status_code == 206 or \
                "bytes" in (flow.response.headers.get("accept-ranges") or "").lower()
            if whole is not None and ranges:
                return "sample"
            return uncheckable
        return "hold"

    def _video_precheck_key(self, flow: http.HTTPFlow) -> str:
        first, total = _range_info(flow)
        if first > 0 or (total is not None and total > videocheck_mod.VIDEO_MAX_BYTES):
            return self._sample_video_key(flow)[0]
        return _video_key(flow)

    def _video_decision(self, flow: http.HTTPFlow, uid: int) -> str:
        """Header decision for synchronous tools and tests."""
        source = self._video_source_decision(flow, uid)
        if source is not None:
            return source
        checker = self._checker()
        cached = checker.cached(self._video_precheck_key(flow))
        return self._video_prepared_decision(flow, uid, cached, checker.available)

    async def _video_decision_async(self, flow: http.HTTPFlow, uid: int) -> str:
        """Header decision with cache I/O and decoder discovery off-loop."""
        source = self._video_source_decision(flow, uid)
        if source is not None:
            return source
        cached, ready = await self._checker().precheck_async(self._video_precheck_key(flow))
        return self._video_prepared_decision(flow, uid, cached, ready)

    def _range_fetcher(self, flow: http.HTTPFlow):
        """GETs of byte ranges of this clip, made by the proxy itself with
        the request's own identity headers (the browser's agent, where it
        came from), never its cookies: the files are public, and the
        proxy's connection is its own, outside the account's filter."""
        url = flow.request.pretty_url
        carried = ("user-agent", "referer", "origin", "accept", "accept-language")
        base = {k: v for k, v in flow.request.headers.items() if k.lower() in carried}
        peer = getattr(getattr(flow, "server_conn", None), "peername", None)
        uid = flow.metadata.get("kosher_uid")

        def fetch(start: int, end: int) -> bytes:
            return webguard.fetch_range(url, peer, base, start, end,
                                        lan=self._lan_permission(uid, flow.request.pretty_host))

        return fetch

    def _sample_video_key(self, flow: http.HTTPFlow) -> tuple[str, int]:
        _first, total = _range_info(flow)
        return videocheck_mod.key(flow.request.pretty_url, total), int(total or 0)

    async def _sample_video(self, flow: http.HTTPFlow, uid: int) -> None:
        """Judge the clip through its source, then stream or refuse this
        response before its body."""
        level = self.policy.media_level_for(uid)
        clip_key, size = self._sample_video_key(flow)
        verdict = await self._checker().verdict_remote_async(
            self._range_fetcher(flow), size, clip_key)
        await self._settle_before_body(flow, level, verdict)

    async def _settle_before_body(self, flow: http.HTTPFlow, level: str, verdict) -> None:
        if verdict is None:
            if level in VIDEO_STRICT_LEVELS:
                await self._refuse_video_async(flow, before_body=True)
                return
            flow.response.headers["x-kosheros"] = "video-unchecked"
            flow.response.stream = True
            return
        if vision_mod.hides(level, verdict):
            await self._refuse_video_async(flow, before_body=True)
            return
        flow.response.headers["x-kosheros"] = f"video-checked={verdict.level}"
        flow.response.stream = True

    def _apply_video_refusal(self, flow: http.HTTPFlow, before_body: bool) -> None:
        if before_body:
            # Headers not yet sent: turn this response into the refusal and
            # drop the body as it arrives instead of downloading it.
            flow.response.status_code = 403
            flow.response.headers.clear()
            flow.response.headers["content-type"] = "text/plain"
            flow.response.headers["x-kosheros"] = "video-blocked"
            flow.response.stream = lambda chunk: b""
            return
        flow.response = http.Response.make(
            403, b"", {"Content-Type": "text/plain",
                       "x-kosheros": "video-blocked"})

    def _refuse_video(self, flow: http.HTTPFlow, before_body: bool = False) -> None:
        log.info("refused video %s", flow.request.pretty_url)
        try:
            page = self._page_of(flow)
        except Exception:  # noqa: BLE001 - the log is a convenience
            page = ""
        self._note(activity_mod.VIDEO, flow, url=page)
        self._apply_video_refusal(flow, before_body)

    async def _refuse_video_async(self, flow: http.HTTPFlow,
                                   before_body: bool = False) -> None:
        import asyncio
        from functools import partial

        log.info("refused video %s", flow.request.pretty_url)
        try:
            page = self._page_of(flow)
        except Exception:  # noqa: BLE001 - the log is a convenience
            page = ""
        uid = (getattr(flow, "metadata", None) or {}).get("kosher_uid")
        self._count(flow, videos=1)
        self._apply_video_refusal(flow, before_body)
        # Freeze the event on-loop. Only the filesystem write goes to a
        # worker, and advisory logging cannot hold a response indefinitely.
        record = partial(activity_mod.record, "proxy", activity_mod.VIDEO, uid, url=page)
        try:
            await asyncio.wait_for(self.vision.prepare_async(record),
                                   self.IMAGE_ADVISORY_TIMEOUT)
        except Exception:  # noqa: BLE001 - logging must never prevent refusal
            log.debug("could not record refused video", exc_info=True)

    def _video_settle(self, flow: http.HTTPFlow, uid: int, level: str, verdict) -> None:
        if verdict is None:
            # Could not look: unreadable, or too slow. Refused at the
            # levels that refuse unchecked video, passed at the mildest —
            # the same answer the headers give a clip that cannot be
            # checked, so a clip is not passed from its headers and then
            # refused from its body.
            if level in VIDEO_STRICT_LEVELS:
                self._refuse_video(flow)
            else:
                flow.response.headers["x-kosheros"] = "video-unchecked"
            return
        if vision_mod.hides(level, verdict):
            self._refuse_video(flow)
            return
        flow.response.headers["x-kosheros"] = f"video-checked={verdict.level}"

    async def _video_settle_async(self, flow: http.HTTPFlow, uid: int,
                                  level: str, verdict) -> None:
        refused = level in VIDEO_STRICT_LEVELS if verdict is None else \
            vision_mod.hides(level, verdict)
        if refused:
            await self._refuse_video_async(flow)
        else:
            self._video_settle(flow, uid, level, verdict)

    def _playlist_refused(self, flow: http.HTTPFlow, uid: int) -> bool:
        """A manifest is text pointing at segments, and the segments are
        what gets judged. Only a blocked source, and the levels with no
        video at all, refuse the manifest itself."""
        level = self.policy.media_level_for(uid)
        if level == "none":
            return False
        if self._blocked_categories_of(flow.request.pretty_host or "", uid):
            return True
        return level not in VIDEO_CHECKED_LEVELS

    def _filter_video(self, flow: http.HTTPFlow, uid: int) -> None:
        """The video path, synchronously (tests and tools)."""
        if _is_playlist(flow):
            if self._playlist_refused(flow, uid):
                self._refuse_video(flow)
            return
        decision = self._video_decision(flow, uid)
        if decision == "stream":
            return
        if decision == "refuse":
            self._refuse_video(flow)
            return
        level = self.policy.media_level_for(uid)
        if decision == "sample":
            clip_key, size = self._sample_video_key(flow)
            verdict = self._checker().verdict_remote(self._range_fetcher(flow), size, clip_key)
            self._video_settle(flow, uid, level, verdict)
            return
        verdict = self._checker().verdict(
            flow.response.content or b"", _video_key(flow))
        self._video_settle(flow, uid, level, verdict)

    async def _filter_video_async(self, flow: http.HTTPFlow, uid: int) -> None:
        if _is_playlist(flow):
            if self._playlist_refused(flow, uid):
                await self._refuse_video_async(flow)
            return
        decision = await self._video_decision_async(flow, uid)
        if decision == "stream":
            return
        if decision == "refuse":
            await self._refuse_video_async(flow)
            return
        level = self.policy.media_level_for(uid)
        if decision == "sample":
            clip_key, size = self._sample_video_key(flow)
            verdict = await self._checker().verdict_remote_async(
                self._range_fetcher(flow), size, clip_key)
            await self._video_settle_async(flow, uid, level, verdict)
            return
        verdict = await self._checker().verdict_async(
            flow.response.content or b"", _video_key(flow))
        await self._video_settle_async(flow, uid, level, verdict)

    # ---- the calm filter: calmer versions of the addictive sites (#179) ---------
    #
    # A feed page ends after a set number of items; a direct link to a post
    # renders as the post alone; a site may carry a daily budget, counted
    # from the page's heartbeats while it is on screen. The pages are
    # single-page apps, so the rewriting happens in the page itself, by
    # kosher_calm.js; here is where the script is served, injected, and
    # the budget kept.

    _calm_script_cache: tuple[bytes, str] | None = None

    def _calm_script(self) -> tuple[bytes, str] | None:
        if self._calm_script_cache is None:
            try:
                body = CALM_SCRIPT.read_bytes()
            except OSError as e:
                # The script is shipped beside this file (os-image does
                # copy the whole mitm/ directory); if it is missing the
                # feature does nothing, and the rest of the proxy must
                # still run.
                log.warning("calm script missing at %s: %s", CALM_SCRIPT, e)
                return None
            self._calm_script_cache = (body, '"' + hashlib.sha256(body).hexdigest()[:32] + '"')
        return self._calm_script_cache

    def _serve_calm(self, flow: http.HTTPFlow, uid) -> bool:
        """Answer the calm filter's two addresses. True when answered."""
        path = flow.request.path.split("?", 1)[0]
        if path == CALM_SCRIPT_PATH and flow.request.method == "GET":
            script = self._calm_script()
            if script is None:
                self._refuse(flow, 404, "the calm script is not installed")
                return True
            body, etag = script
            self._cached(flow, body, etag, "application/javascript; charset=utf-8")
            return True
        if path == CALM_BEAT_PATH and flow.request.method == "POST":
            if not self._page_token_ok(flow, uid):
                self._refuse(flow, 403, "no page token")
            else:
                self._calm_beat(flow, uid)
            return True
        return False

    CALM_OVER_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Enough for today — POM OS</title>
<style>{style}</style></head>
<body><div class="card">
  <h1>Enough {site} for today</h1>
  <p>POM OS counted the time <code>{site}</code> was on screen today,
     and it is spent. The site comes back tomorrow.</p>
</div></body></html>
"""

    def _calm_over_page(self, site_label: str) -> str:
        return self.CALM_OVER_PAGE.format(style=BLOCK_STYLE,
                                          site=_escape(site_label))

    # -- the budget -----------------------------------------------------------
    #
    # Seconds per (uid, site) per local day, kept in memory and written out
    # every CALM_TIME_FLUSH_SECONDS so a proxy restart — which every policy
    # apply causes — does not hand spent time back. The page reports its
    # own seconds; a page could lie, but this limit is a nudge, not a wall:
    # the wall is the category block. A beat may never credit more than
    # CALM_BEAT_MAX_SECONDS.

    def _calm_store(self) -> dict:
        store = getattr(self, "_calm_time", None)
        if store is None:
            path = getattr(self, "_calm_time_path", None) or CALM_TIME_PATH
            try:
                store = json.loads(Path(path).read_text())
            except (OSError, ValueError):
                store = {}
            store = store if isinstance(store, dict) else {}
            # A file from yesterday is yesterday's business: drop it on
            # the way in so a restart does not leave the accounts with
            # yesterday's spent time.
            today = usage_mod.day_key()
            store = {k: v for k, v in store.items()
                     if isinstance(v, dict) and v.get("day") == today}
            self._calm_time = store
        return store

    def _calm_entry(self, uid, site: str) -> dict:
        store = self._calm_store()
        key = f"{uid}:{site}"
        entry = store.get(key)
        today = usage_mod.day_key()
        if not isinstance(entry, dict) or entry.get("day") != today:
            entry = {"day": today, "seconds": 0.0}
            store[key] = entry
        return entry

    def _calm_remaining(self, uid, site: str, minutes: int) -> float:
        """Seconds of today's budget left; the budget is `minutes` minutes."""
        entry = self._calm_entry(uid, site)
        return max(0.0, minutes * 60 - float(entry.get("seconds", 0)))

    def _calm_credit(self, uid, site: str, seconds: float, minutes: int) -> float:
        """Count a page's heartbeat and say what is left of today."""
        entry = self._calm_entry(uid, site)
        spent = min(minutes * 60 + CALM_BEAT_MAX_SECONDS,
                    float(entry.get("seconds", 0)) + seconds)
        entry["seconds"] = spent
        self._calm_flush()
        return max(0.0, minutes * 60 - spent)

    def _calm_flush(self, force: bool = False) -> None:
        store = getattr(self, "_calm_time", None)
        if not store:
            return
        now = time.monotonic()
        if not force and now - getattr(self, "_calm_flushed_at", 0.0) < CALM_TIME_FLUSH_SECONDS:
            return
        self._calm_flushed_at = now
        today = usage_mod.day_key()
        keep = {k: v for k, v in store.items()
                if isinstance(v, dict) and v.get("day") == today}
        path = Path(getattr(self, "_calm_time_path", None) or CALM_TIME_PATH)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(keep, separators=(",", ":")) + "\n")
            tmp.replace(path)
        except OSError as e:
            log.warning("could not write calm time to %s: %s", path, e)

    def _calm_beat(self, flow: http.HTTPFlow, uid) -> None:
        """One page's heartbeat: credit the seconds it stayed visible and
        answer with what is left, so the page can stop itself at zero."""
        try:
            body = json.loads(flow.request.get_text(strict=False) or "{}")
        except ValueError:
            body = {}
        url = str(body.get("url") or "")[:2048]
        host = urlsplit(url).hostname or flow.request.pretty_host or ""
        if host.lower() != (flow.request.pretty_host or "").lower():
            # As with the judge: a page names itself and no other page.
            self._refuse(flow, 403, "the address is not this page's")
            return
        site = calm_mod.site_for(host)
        settings = self.policy.calm_for(uid)
        minutes = calm_mod.daily_minutes(settings, site) if site else 0
        if site is None or not calm_mod.applies(settings, site):
            self._refuse(flow, 404, "this site is not calmed for this account")
            return
        try:
            seconds = float(body.get("seconds") or 0)
        except (TypeError, ValueError):
            seconds = 0.0
        seconds = max(0.0, min(float(CALM_BEAT_MAX_SECONDS), seconds))
        if minutes <= 0:
            answer: dict = {"remaining": -1, "over": False}
        else:
            remaining = self._calm_credit(uid, site, seconds, minutes)
            over = remaining <= 0
            answer = {"remaining": int(remaining), "over": over}
            if over:
                answer["page"] = self._calm_over_page(calm_mod.label(site))
                self._note(activity_mod.BLOCK, flow, url=url, why=f"calm:{site}")
        flow.response = http.Response.make(
            200, json.dumps(answer).encode(),
            {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"})

    def _calm_filter(self, flow: http.HTTPFlow, uid: int) -> None:
        """Give an account the calmer version of a page, after the content
        filters have had their say: they own a page they blocked, and a
        calm page must still be the page the filters let through."""
        site = calm_mod.site_for(flow.request.pretty_host)
        if site is None:
            return
        settings = self.policy.calm_for(uid)
        if not calm_mod.applies(settings, site):
            return
        if getattr(flow.response, "status_code", 0) != 200:
            return
        content_type = (flow.response.headers.get("content-type") or "").lower()
        if "text/html" not in content_type:
            return
        mode = calm_mod.mode_for(site, flow.request.path or "")
        if mode == "login":
            return  # signing in is never touched
        minutes = calm_mod.daily_minutes(settings, site)
        if minutes and self._calm_remaining(uid, site, minutes) <= 0:
            log.info("calm budget spent for uid=%s on %s", uid, site)
            flow.response = http.Response.make(
                403, self._calm_over_page(calm_mod.label(site)).encode(),
                {"Content-Type": "text/html; charset=utf-8"})
            self._note(activity_mod.BLOCK, flow, url=flow.request.pretty_url,
                       why=f"calm:{site}")
            return
        self._inject_calm(flow, uid, site, settings, mode, minutes)

    def _inject_calm(self, flow: http.HTTPFlow, uid, site: str, settings: dict,
                     mode: str, minutes: int) -> None:
        """Put the calm filter into a page that is being let through, the
        way the page filter goes in: same token, same CSP nonce handling.
        The script re-reads the address on every soft navigation — these
        sites are single-page apps — so the mode on the tag is only where
        it starts."""
        body = flow.response.get_text(strict=False) or ""
        if not body or CALM_SCRIPT_PATH in body or not _is_markup(body):
            return
        remaining = -1
        if minutes:
            remaining = int(self._calm_remaining(uid, site, minutes))
        token = self._page_token(uid, flow.request.pretty_host)
        rules = _attrs_json(calm_mod.path_rules(site))
        attrs = (f'src="{CALM_SCRIPT_PATH}" data-kosheros-calm-site="{site}" '
                 f'data-kosheros-calm-mode="{mode}" '
                 f'data-kosheros-calm-items="{calm_mod.feed_items(settings)}" '
                 f'data-kosheros-calm-remaining="{remaining}" '
                 f'data-kosheros-calm-rules="{rules}" '
                 f'data-kosheros-token="{token}" defer')
        csp = flow.response.headers.get("content-security-policy") or ""
        nonce = re.search(r"'nonce-([A-Za-z0-9+/=_-]+)'", csp)
        if nonce:
            attrs += f' nonce="{nonce.group(1)}"'
        tag = f"<script {attrs}></script>"
        at = _injection_point(body)
        if at is None:
            return  # the page ends inside a script; nowhere safe to put it
        flow.response.text = body[:at] + tag + body[at:]
        flow.response.headers["x-kosheros-calm"] = f"{site}:{mode}"

    # -- pictures judged clean a moment ago ----------------------------------------
    #
    # Every picture on a page is held until the model has looked at it, and
    # a shop's search page has sixty; on a machine that judges one in a
    # fifth of a second they arrive in a burst ten seconds long, each moving
    # the page as it lands. Most of them are pictures this machine judged
    # minutes ago — a shop reuses its images across every page and every
    # reload — but the verdict cache is keyed by content, and the content is
    # what the hold waits for. So a URL whose picture was judged clean is
    # remembered for a while, and the next request for it is streamed
    # straight through from the headers.
    #
    # The trust is narrow: the exact URL, the same media level, judged clean
    # by content within CLEAN_URL_SECONDS. A picture that was hidden or
    # covered is never remembered. An image CDN changing what a URL serves
    # inside that window is possible and rare; the window is short for it.
    CLEAN_URL_SECONDS = 15 * 60
    MAX_CLEAN_URLS = 4000

    def _remember_clean(self, flow: http.HTTPFlow, level: str) -> None:
        url = getattr(flow.request, "pretty_url", None)
        if not url:
            return
        memo = self.__dict__.setdefault("_clean_urls", {})
        memo[(url, level)] = time.monotonic()
        while len(memo) > self.MAX_CLEAN_URLS:
            memo.pop(next(iter(memo)))

    def _recently_clean(self, flow: http.HTTPFlow, level: str) -> bool:
        url = getattr(flow.request, "pretty_url", None)
        memo = self.__dict__.get("_clean_urls")
        if not url or not memo:
            return False
        when = memo.get((url, level))
        if when is None:
            return False
        if time.monotonic() - when > self.CLEAN_URL_SECONDS:
            memo.pop((url, level), None)
            return False
        return True

    def _apply_blank_image(self, flow: http.HTTPFlow, tile: bytes | None) -> None:
        self._clear_media_representation_headers(flow.response)
        flow.response.content = tile if tile is not None else BLANK_PNG
        flow.response.headers["content-type"] = "image/png"
        flow.response.headers["x-kosheros"] = "image-hidden"
        flow.response.headers.pop("content-length", None)

    def _blank_image(self, flow: http.HTTPFlow) -> None:
        self._apply_blank_image(
            flow, imageedit_mod.placeholder_for(flow.response.content or b""))
        self._note_picture(flow)

    async def _blank_image_async(self, flow: http.HTTPFlow, *, body: bytes | None = None,
                                 state: str = "hidden") -> None:
        import asyncio
        from functools import partial

        # Preserve layout with a same-size tile when it can be prepared
        # promptly. A stuck cache/worker falls back to the fixed safe PNG.
        try:
            tile = await asyncio.wait_for(self.vision.prepare_async(
                imageedit_mod.placeholder_for,
                body if body is not None else (flow.response.content or b"")),
                self.IMAGE_PLACEHOLDER_TIMEOUT)
        except Exception:  # noqa: BLE001 - hiding must always be available
            tile = None
        self._apply_blank_image(flow, tile)
        self._image_status(flow, state)
        page = self._picture_note(flow)
        if page is None:
            return
        # Snapshot the event on the loop; the worker never touches a flow,
        # usage counters or the per-page de-duplication dictionary.
        record = partial(activity_mod.record, "proxy", activity_mod.PICTURES,
                         flow.metadata.get("kosher_uid"), url=page)
        try:
            await asyncio.wait_for(self.vision.prepare_async(record),
                                   self.IMAGE_ADVISORY_TIMEOUT)
        except Exception:  # noqa: BLE001 - logging is advisory
            log.debug("could not record hidden pictures", exc_info=True)

    def _picture_note(self, flow: http.HTTPFlow) -> str | None:
        """Count each hidden image, and reserve at most one log per page."""
        self._count(flow, pictures=1)
        try:
            page = self._page_of(flow)
            uid = flow.metadata.get("kosher_uid")
            now = time.monotonic()
            notes = self.__dict__.setdefault("_picture_notes", {})
            last = notes.get((uid, page))
            if last is not None and now - last < self.PICTURE_NOTE_SECONDS:
                return None
            notes[(uid, page)] = now
            while len(notes) > self.MAX_PICTURE_NOTES:
                notes.pop(next(iter(notes)))
            return page
        except Exception:  # noqa: BLE001 - the log is a convenience
            return None

    def _note_picture(self, flow: http.HTTPFlow) -> None:
        page = self._picture_note(flow)
        if page is not None:
            self._note(activity_mod.PICTURES, flow, url=page)

    MAX_LAST_PAGES = 64

    def _remember_last_page(self, uid, url: str) -> None:
        """The page this account last opened on each site, for _page_of."""
        parts = urlsplit(url)
        key = (uid, f"{parts.scheme}://{parts.netloc}")
        pages = self.__dict__.setdefault("_last_pages", {})
        pages.pop(key, None)
        pages[key] = url.split("#", 1)[0]
        while len(pages) > self.MAX_LAST_PAGES:
            pages.pop(next(iter(pages)))

    def _page_of(self, flow: http.HTTPFlow) -> str:
        """The page a picture or video was on, as far as the browser says.

        A picture from another site names only the page's site
        (`https://site.com/`), so the activity log said "pictures hidden on
        site.com" and allowing that page allowed the home page. The page
        this account last opened on that site is the better guess."""
        referer = (flow.request.headers.get("referer") or "").split("#", 1)[0]
        if referer:
            parts = urlsplit(referer)
            if parts.path in ("", "/") and not parts.query:
                last = self.__dict__.get("_last_pages", {}).get(
                    (flow.metadata.get("kosher_uid"), f"{parts.scheme}://{parts.netloc}"))
                if last:
                    return last
        return referer or flow.request.pretty_url.split("#", 1)[0]

    def _filter_youtube(self, flow: http.HTTPFlow, uid: int) -> None:
        settings = self.policy.youtube_for(uid)
        allowed = settings.get("allowed_channels") or []
        blocked = settings.get("blocked_categories") or []
        # An approved channel plays whatever kinds are turned off, Shorts
        # included, unless the admin had the kinds apply to it too.
        kept_to_kinds = YouTube.channel_keys(settings.get("category_channels"))
        everything = [c for c in allowed if YouTube.channel_key(c) not in kept_to_kinds]
        others = settings.get("other_channels") == "categories"
        only_approved = YouTube.only_approved(settings)
        path = flow.request.path or ""
        if not allowed and not blocked:
            # Said once per video rather than once per request: when a
            # person reports "YouTube still is not blocking", the first
            # thing to learn is whether the account's limits reached the
            # proxy at all, and this is the line that answers it.
            if YouTube.is_player_api(path):
                log.info("a YouTube video played: no YouTube limits are set for uid=%s "
                         "(the rules file has %s)", uid, settings or "nothing for this account")
            return

        no_shorts = YouTube.SHORTS_KIND in blocked
        if YouTube.is_player_api(path) or (no_shorts and YouTube.is_reel_api(path)):
            if (no_shorts and YouTube.playing_a_short(flow)
                    and not self._plays_everything(flow, everything)):
                self._refuse_youtube_player(flow, "Shorts are turned off on this computer",
                                            "shorts")
                return
            self._filter_youtube_player(flow, allowed, blocked, everything, others)
            return
        if YouTube.is_feed_api(path):
            # Every feed, not only the ones whose entries need dropping:
            # the hover players come out for any account with YouTube
            # limits, since a preview answers to none of them.
            self._filter_youtube_feed(flow, set(allowed) if only_approved else set(),
                                      no_shorts, settings)
            return
        if YouTube.is_suggest_api(path):
            if only_approved:
                self._suggest_approved_channels(flow, settings)
            return
        if YouTube.is_results_page(path):
            self._filter_youtube_results_page(flow, settings, only_approved, no_shorts)
            return
        if not any(path.startswith(p) for p in YouTube.WATCH_PATHS):
            return

        content_type = (flow.response.headers.get("content-type") or "").lower()
        if "text/html" not in content_type:
            return
        if (no_shorts and YouTube.is_shorts_page(path)
                and not self._plays_everything(flow, everything)):
            self._block(flow, flow.request.pretty_url,
                        " because Shorts are turned off", why="youtube:shorts")
            return
        body = flow.response.get_text(strict=False) or ""
        why = self._youtube_verdict(body, allowed, blocked, everything=everything,
                                    others=others)
        if why:
            self._block(flow, flow.request.pretty_url, why,
                        why="youtube:" + ("channel" if "channels" in why
                                          else "category"))

    @staticmethod
    def _plays_everything(flow: http.HTTPFlow, everything: list) -> bool:
        """Is this video from a channel whose every video is allowed?"""
        if not everything:
            return False
        body = flow.response.get_text(strict=False) or ""
        return bool(YouTube.channel_keys(YouTube.channel_of(body))
                    & YouTube.channel_keys(everything))

    @staticmethod
    def _youtube_verdict(body: str, allowed: list, blocked: list,
                         strict_unknown: bool = False, everything: list = (),
                         others: bool = False) -> str | None:
        """Why this video may not be watched, or None.

        `strict_unknown`: a video whose category cannot be read counts as
        blocked. Right for the player JSON, where the microformat always
        names one and its absence means something is being hidden; wrong
        for a page's HTML, which may simply not carry it.
        `everything`: the approved channels no kind is turned off for.
        `others`: channels that are not approved answer to the kinds
        rather than being refused outright.
        """
        if allowed:
            named = YouTube.channel_keys(YouTube.channel_of(body))
            if not others and not (named & YouTube.channel_keys(allowed)):
                return " because only approved channels are allowed"
            if named & YouTube.channel_keys(everything):
                return None
        kinds = set(blocked) - {YouTube.SHORTS_KIND}
        if kinds:
            category = YouTube.category_of(body)
            if category and category in kinds:
                return " because that kind of video is turned off"
            if category is None and strict_unknown:
                return " because the video's kind could not be checked"
        return None

    @staticmethod
    def _youtube_feed(document, allowed: set, no_shorts: bool, settings: dict,
                      query: str | None):
        """A feed as this account sees it; `query` when it is a search."""
        pruned = YouTube.prune_feed(document, allowed) if allowed else document
        if query is not None and allowed:
            pruned = YouTube.prune_search(pruned, allowed)
        if no_shorts:
            pruned = YouTube.prune_shorts(pruned)
        pruned = YouTube.prune_previews(pruned)
        if query is not None:
            pruned = YouTube.offer_channels(pruned, query, settings, always=bool(allowed))
        return pruned

    def _suggest_approved_channels(self, flow: http.HTTPFlow, settings: dict) -> None:
        """The search box completes to the approved channels.

        YouTube's own completions are searches whose results this account
        then sees nothing of, and never the channel it can watch.
        """
        answer = YouTube.suggestions(flow.response.get_text(strict=False) or "",
                                     YouTube.query_of(flow), settings)
        if answer is None:
            return
        flow.response.text = answer
        flow.response.headers["x-kosheros"] = "youtube-suggestions-filtered"
        flow.response.headers.pop("content-length", None)

    def _filter_youtube_results_page(self, flow: http.HTTPFlow, settings: dict,
                                     only_approved: bool, no_shorts: bool) -> None:
        """A results page opened by its address or reloaded: the same feed,
        written into the page instead of fetched."""
        body = flow.response.get_text(strict=False) or ""
        allowed = set(settings.get("allowed_channels") or []) if only_approved else set()
        start = body.find(YouTube.INITIAL_DATA)
        if start < 0:
            return
        start += len(YouTube.INITIAL_DATA)
        try:
            document, end = json.JSONDecoder().raw_decode(body, start)
        except ValueError:
            return
        pruned = self._youtube_feed(document, allowed, no_shorts, settings,
                                    YouTube.query_of(flow))
        if pruned == document:
            return
        # Inside a script element: nothing in it may close the element.
        text = json.dumps(pruned, separators=(",", ":")).replace("<", "\\u003c")
        flow.response.text = body[:start] + text + body[end:]
        flow.response.headers["x-kosheros"] = "youtube-feed-filtered"
        flow.response.headers.pop("content-length", None)

    def _filter_youtube_feed(self, flow: http.HTTPFlow, allowed: set,
                             no_shorts: bool = False, settings: dict | None = None) -> None:
        """Take videos out of the feeds that this account cannot play.

        Playback is already blocked; this is about what a child SEES. A
        home page full of videos that all fail teaches them the computer
        is broken rather than that somebody chose this.
        """
        body = flow.response.get_text(strict=False) or ""
        if not body or len(body) > suggest_mod.MAX_BYTES * 8:
            return
        try:
            document = json.loads(body)
        except ValueError:
            return
        search = (flow.request.path or "").split("?", 1)[0].startswith(YouTube.SEARCH_PATH)
        pruned = self._youtube_feed(document, allowed, no_shorts, settings or {},
                                    YouTube.query_of(flow) if search else None)
        if pruned == document:
            return
        flow.response.text = json.dumps(pruned, separators=(",", ":"))
        flow.response.headers["x-kosheros"] = "youtube-feed-filtered"
        flow.response.headers.pop("content-length", None)

    def _filter_youtube_player(self, flow: http.HTTPFlow, allowed: list,
                               blocked: list, everything: list = (),
                               others: bool = False) -> None:
        """The JSON the app fetches for every video after the first.

        Answered with YouTube's own "cannot be played" shape rather than a
        block page, because this response is consumed by the player, not
        shown to a person: a 403 here spins forever, and an HTML page in
        place of JSON is a broken app.
        """
        body = flow.response.get_text(strict=False) or ""
        if not body:
            log.info("a YouTube player answer had no body to read (%s); the video played",
                     (flow.request.path or "").split("?", 1)[0])
            return
        why = self._youtube_verdict(body, allowed, blocked, strict_unknown=True,
                                    everything=everything, others=others)
        if not why:
            log.info("a YouTube video played: its kind is %s; kinds turned off: %s",
                     YouTube.category_of(body) or "unreadable", sorted(blocked) or "none")
            return
        reason = ("Only approved channels can be watched on this computer"
                  if "approved channels" in why
                  else "That kind of video is turned off on this computer")
        self._refuse_youtube_player(flow, reason, "channel" if "channels" in why
                                    else "category")

    def _refuse_youtube_player(self, flow: http.HTTPFlow, reason: str, kind: str) -> None:
        log.info("blocked a YouTube video (%s)", kind)
        flow.response.text = json.dumps(YouTube.unplayable(reason))
        flow.response.headers["content-type"] = "application/json"
        flow.response.headers["x-kosheros"] = "youtube-blocked"
        flow.response.headers.pop("content-length", None)
        self._note(activity_mod.BLOCK, flow, url=self._page_of(flow),
                   why=f"youtube:{kind}")

    def _block(self, flow: http.HTTPFlow, url: str, because: str,
               why: str = "") -> None:
        """Refuse a page, tell the person, and write it down.

        `because` is the sentence on the block page; `why` is the same
        fact for machines ("category:video"), which the activity log keeps
        so the admin app can show the parent what was blocked and offer to
        allow it, and which rides along with a request so the parent sees
        why the page was refused when deciding.
        """
        flow.response = http.Response.make(
            403,
            BLOCK_PAGE.format(style=BLOCK_STYLE, url=_escape(url),
                              because=_escape(because), why=_escape(why),
                              request_path=REQUEST_PATH).encode(),
            {"Content-Type": "text/html; charset=utf-8"},
        )
        self._note(activity_mod.BLOCK, flow, url=url, why=why)

    def _refuse_build_source(self, flow: http.HTTPFlow) -> bool:
        """Refuse a build's download that the strictest developer
        account's filter would refuse (#199). Plain text, not the block
        page: nobody reads it in a browser, and Nix prints an error's body
        in the build log."""
        host = (flow.request.pretty_host or "").lower().rstrip(".")
        url = flow.request.pretty_url
        developers = self.policy.build_developers()
        if developers is None:
            # Written by an older kosherd: the source hosts, not the web.
            if buildsources_mod.allows(host, buildsources_mod.DEFAULT_BUILD_SOURCES):
                return False
            refused = (buildsources_mod.refusal(host or "this address"), "build-source")
        else:
            refused = buildsources_mod.judge(
                host, url, developers, self.categories.blocked_categories_of)
            if refused is None:
                return False
        text, why = refused
        log.info("blocked a Nix build's download %s (%s)", url, why)
        flow.response = http.Response.make(
            403, text.encode(),
            {"Content-Type": "text/plain; charset=utf-8",
             "Cache-Control": "no-store"})
        self._note(activity_mod.BLOCK, flow, url=url, why=why)
        return True

    def _note(self, kind: str, flow: http.HTTPFlow, **fields) -> None:
        """One line in the activity log. Never lets a logging problem
        become a filtering problem."""
        try:
            metadata = getattr(flow, "metadata", None) or {}
            if kind == activity_mod.BLOCK:
                self._count(flow, blocked=1)
            elif kind == activity_mod.VIDEO:
                self._count(flow, videos=1)
            if kind == activity_mod.BLOCK:
                # What the browser was fetching (a page, a picture, a video,
                # a script) and the page it was for, so the admin app can
                # say which it was and where it came from.
                request = getattr(flow, "request", None)
                headers = getattr(request, "headers", None) or {}
                dest = (headers.get("sec-fetch-dest") or "").lower()
                if dest and "dest" not in fields:
                    fields["dest"] = dest
                if dest not in ("", "document") and "page" not in fields:
                    page = self._page_of(flow)
                    if page and page != fields.get("url"):
                        fields["page"] = page
            activity_mod.record("proxy", kind, metadata.get("kosher_uid"),
                                **fields)
        except Exception:  # noqa: BLE001 - the log is a convenience
            log.debug("could not record activity", exc_info=True)

    # A page's hidden pictures are one line, not one per picture: a shop
    # page with forty thumbnails would otherwise write forty lines that all
    # say the same thing. Re-noted after ten minutes so a page someone keeps
    # coming back to still shows up.
    PICTURE_NOTE_SECONDS = 600
    MAX_PICTURE_NOTES = 256

    def _handle_request_form(self, flow: http.HTTPFlow, uid) -> None:
        """Take a request for access off the block page.

        Answered here and never forwarded: the address is reserved and
        this machine is the only thing that will ever see it.
        """
        from urllib.parse import parse_qs

        heading, message = "Could not ask", "Please try again."
        try:
            form = parse_qs(flow.request.get_text(strict=False) or "")
            url = (form.get("url") or [""])[0]
            note = (form.get("note") or [""])[0]
            why = (form.get("why") or [""])[0]
            if uid is None:
                raise accessreq_mod.RequestError("could not tell who is asking")
            accessreq_mod.submit(uid, url, note, why=why)
        except accessreq_mod.RequestError as e:
            message = _escape(str(e))
        except Exception:  # noqa: BLE001 - a failed ask is not a crash
            log.exception("could not record an access request")
        else:
            heading = "Your request was sent"
            message = ("The administrator of this computer will see it. "
                       "Nothing has changed yet.")
        flow.response = http.Response.make(
            200,
            ASKED_PAGE.format(style=BLOCK_STYLE, heading=heading,
                              message=message).encode(),
            {"Content-Type": "text/html; charset=utf-8",
             "Cache-Control": "no-store"})


# Elements whose content the HTML parser reads as text up to their own end
# tag, not as markup: a "</head>" inside one is not the end of the head.
_RAW_TEXT_ELEMENTS = ("script", "style", "textarea", "title", "xmp",
                      "noscript", "iframe", "noembed", "noframes")
_MARKUP_RE = re.compile(
    r"<!--|<(?P<raw>" + "|".join(_RAW_TEXT_ELEMENTS) + r")(?=[\s>/])"
    r"|</(?P<end>head|body|html)\s*>", re.IGNORECASE)


def _injection_point(body: str) -> int | None:
    """Where the page filter's tag can go: before the page's real </head>,
    else its real </body> or </html>, else the end of the page.

    "Real" means in markup, not inside a script, a style or a comment.
    Teams' app shell (#209) carries its own HTML template in a script, so
    the LAST "</head>" in its page is inside that script: a tag put there
    closed the script half way, the page threw "Unexpected end of input"
    and showed its own source instead of the meeting. None when the page
    ends inside a script or a comment, where nothing can go safely.
    """
    found: dict[str, int] = {}
    pos = 0
    while True:
        match = _MARKUP_RE.search(body, pos)
        if match is None:
            break
        if match.group(0) == "<!--":
            close = body.find("-->", match.end())
            if close == -1:
                return None
            pos = close + 3
        elif match.group("raw"):
            name = match.group("raw").lower()
            close = re.compile(r"</" + name + r"[\s>/]", re.IGNORECASE).search(
                body, match.end())
            if close is None:
                return None
            pos = close.end()
        else:
            found.setdefault(match.group("end").lower(), match.start())
            pos = match.end()
    for name in ("head", "body", "html"):
        if name in found:
            return found[name]
    return len(body)


def _body(message) -> bytes:
    """A request's or response's body as it went over the wire."""
    body = getattr(message, "raw_content", None)
    if body is None:
        body = getattr(message, "content", None)
    return body if isinstance(body, bytes) else b""


def _is_markup(body: str) -> bool:
    """Whether a body labelled text/html really is a page: one that starts,
    past a byte-order mark and white space, with a tag, a comment or a
    doctype. Script calls often send data under that label."""
    return body.lstrip("\ufeff \t\r\n\f").startswith("<")


def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))[:300]


def _attrs_json(value) -> str:
    """JSON safe to put in an HTML attribute: no quote, angle or ampersand
    of its own may end the attribute or start markup."""
    return (json.dumps(value, separators=(",", ":"))
            .replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# How long a connection may sit with nothing from the client and no
# protocol chosen before the proxy closes it (#164).
SILENT_CLIENT_SECONDS = 10


class SilentClientGuard:
    """Close connections where the client never speaks.

    mitmproxy picks a connection's protocol from the client's first
    bytes, and waits for them as long as it takes. Some protocols have the
    server speak first (SSH, FTP, SMTP, POP3, IMAP): the client waits for
    a greeting, the proxy waits for the client, and the connection hangs
    open with nothing to show for it. The firewall refuses the well-known
    ports of those protocols outright (kosherd/nft.py SERVER_FIRST_TCP_PORTS),
    so this is for the rest. A client that has said nothing after
    SILENT_CLIENT_SECONDS is closed, and the program on the other end gets
    an error it can show instead of a wait that never ends.
    """

    def __init__(self, seconds: float = SILENT_CLIENT_SECONDS):
        self.seconds = seconds
        self.timers: dict = {}

    def client_connected(self, client) -> None:
        if getattr(client, "transport_protocol", "tcp") != "tcp":
            return
        import asyncio
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.timers[client.id] = loop.call_later(
            self.seconds, self._close_if_silent, client.id)

    def next_layer(self, nextlayer) -> None:
        # Runs after mitmproxy's own next_layer addon (script addons load
        # after the built-in ones), so a decision it made is visible here.
        # Either a decision or any bytes at all from the client means the
        # client spoke; whatever happens next is the normal idle timeout's.
        if nextlayer.layer is None and not nextlayer.data_client():
            return
        self._forget(nextlayer.context.client.id)

    def client_disconnected(self, client) -> None:
        self._forget(client.id)

    def _forget(self, client_id) -> None:
        timer = self.timers.pop(client_id, None)
        if timer is not None:
            timer.cancel()

    def _close_if_silent(self, client_id) -> None:
        self.timers.pop(client_id, None)
        handler = self._handler(client_id)
        if handler is None:
            return
        log.info("closing a connection that sent nothing for %ss: %s",
                 self.seconds, handler.client.sockname)
        try:
            handler.close_connection(handler.client)
        except Exception:  # noqa: BLE001 - it may have closed meanwhile
            log.debug("connection %s was already gone", client_id)

    @staticmethod
    def _handler(client_id):
        try:
            from mitmproxy import ctx
            proxyserver = ctx.master.addons.get("proxyserver")
            return proxyserver.connections.get(client_id)
        except Exception:  # noqa: BLE001 - no master, no proxy server
            return None


# The AI addon runs after the main one and borrows its policy and detectors.
_filter = KosherFilter()
addons = [_filter, AIFilter(_filter), SilentClientGuard()]
