"""A pretend kosherd, in memory, for looking at the apps.

`just admin-demo` and `just store-demo` open the real windows against this
instead of D-Bus: no daemon, no polkit, nothing touched. It answers every
method the real DaemonClient has, from a sample family (the one the design
screens were drawn against), and every mutation changes the sample data so
a change made on one screen shows on the others. An app "install" plays
out over a second with progress, the way the real one reports.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import appaccess, profiles, timelimits

now = int(time.time())


def _shipped_catalog() -> list[dict]:
    """The approved apps the image ships (os-image/files/etc/kosher/catalog.json).

    Read from the repository when running from a checkout, from the
    installed copy on a machine, and falling back to one entry if neither
    is there — the demo exists for looking at the UI and must not fail
    because a file moved.
    """
    import json
    from pathlib import Path

    here = Path(__file__).resolve()
    candidates = [Path("/etc/kosher/catalog.json")]
    candidates += [p / "os-image/files/etc/kosher/catalog.json" for p in here.parents]
    for path in candidates:
        try:
            apps = json.loads(path.read_text())["apps"]
        except (OSError, ValueError, KeyError):
            continue
        if apps:
            return apps
    return [{"ref": "org.mozilla.firefox", "name": "Firefox",
             "summary": "Browse the web", "categories": ["Network", "WebBrowser"]}]


# What the whole store looks like beyond the approved list, for an account
# opened to it: a few of each kind, one rated above the ceiling (which the
# Store never shows) and one filter-circumvention tool (likewise).
DEMO_STORE_APPS = [
    {"ref": "org.gnome.Fractal", "name": "Fractal", "summary": "Matrix group messaging",
     "categories": ["Network", "InstantMessaging"], "rating": {"social-chat": "intense"}},
    {"ref": "org.gnucash.GnuCash", "name": "GnuCash", "summary": "Personal and small-business finances",
     "categories": ["Office", "Finance"], "rating": {}},
    {"ref": "org.kde.kstars", "name": "KStars", "summary": "A desktop planetarium",
     "categories": ["Education", "Science", "Astronomy"], "rating": {}},
    {"ref": "net.supertuxkart.SuperTuxKart", "name": "SuperTuxKart",
     "summary": "A 3D kart racing game",
     "categories": ["Game", "ArcadeGame"], "rating": {"violence-cartoon": "mild"}},
    {"ref": "io.github.zaps166.QMPlay2", "name": "QMPlay2", "summary": "Video and audio player",
     "categories": ["AudioVideo", "Player", "Video"], "rating": {}},
    {"ref": "org.musescore.MuseScore", "name": "MuseScore", "summary": "Create and play sheet music",
     "categories": ["AudioVideo", "Audio", "Music"], "rating": {}},
    {"ref": "com.github.marktext.marktext", "name": "MarkText", "summary": "A Markdown editor",
     "categories": ["Office", "TextEditor"], "rating": {}},
    {"ref": "org.gnome.Podcasts", "name": "Podcasts", "summary": "Listen to your favourite shows",
     "categories": ["AudioVideo", "Audio"], "rating": {}},
    {"ref": "com.example.GoreArena", "name": "Gore Arena", "summary": "A violent shooter",
     "categories": ["Game", "ShooterGame"],
     "rating": {"violence-bloodshed": "intense", "language-profanity": "intense"}},
    {"ref": "org.torproject.torbrowser-launcher", "name": "Tor Browser Launcher",
     "summary": "Download and run Tor Browser", "categories": ["Network", "WebBrowser"],
     "rating": {}},
]

# The sample family's groups: made by the family, as they would be. The
# grown-ups are in none; they have the filter on for themselves.
KIDS = profiles.Profile(
    key="custom-kids", label="Kids",
    description="School age: the open web with content filtering.",
    mode="filtered", blocked_categories=profiles.DEFAULTS.blocked_categories,
    media_level="immodest", language_filter="substitute",
    youtube={"restrict": "strict", "blocked_categories": ["24", "20", "10", "shorts"]},
    can_install_apps=False)
TEENS = profiles.Profile(
    key="custom-teens", label="Teens",
    description="More of the web, the same guardrails.",
    mode="filtered",
    blocked_categories=tuple(sorted({*profiles.for_mode("dnsfilter").blocked_categories,
                                     "immodest", "violence", "drugs"})),
    media_level="immodest", language_filter="substitute",
    youtube={"restrict": "moderate"}, can_install_apps=True,
    app_access="store", blocked_app_kinds=("games",))
LITTLE_ONES = profiles.Profile(
    key="custom-little-ones", label="Little ones",
    description="Approved sites only, no pictures from the web.",
    mode="whitelist", blocked_categories=profiles.for_mode("whitelist").blocked_categories,
    media_level="all", language_filter="substitute",
    youtube={"restrict": "strict", "allowed_channels": []}, can_install_apps=False)
GROWN_UP = profiles.Profile(
    key="", label="", description="", mode="filtered",
    blocked_categories=tuple(sorted({*profiles.for_mode("dnsfilter").blocked_categories,
                                     "immodest"})),
    media_level="immodest", language_filter="off",
    youtube={"restrict": "moderate"}, can_install_apps=True, app_access="store")
DEMO_GROUPS = (LITTLE_ONES, KIDS, TEENS)


def _settings_for(key):
    """A demo group's settings, a filter mode's defaults, or the grown-ups'."""
    if key == "grown-up":
        return GROWN_UP
    for group in DEMO_GROUPS:
        if group.key == key:
            return group
    return profiles.for_mode(key)


def _user(uid, name, key, admin=False, **kw):
    p = _settings_for(key)
    u = {"uid": uid, "username": name, "mode": p.mode, "admin": admin, "whitelist": [],
         "rules": [], "apps": [], "blocked_categories": list(p.blocked_categories),
         "media_level": p.media_level, "language_filter": p.language_filter,
         "youtube": dict(p.youtube), "calm": {}, "can_install_apps": p.can_install_apps,
         "app_access": p.app_access, "blocked_app_kinds": list(p.blocked_app_kinds),
         "blocked_apps": list(p.blocked_apps),
         "layout": "classic", "cover_style": "frost", "time": {},
         "profile": p.key or None}
    u.update(kw)
    return u


class DemoClient:
    """Every method the real DaemonClient has, answered from memory."""

    uid = 1000          # avi is the one sitting at the demo
    approved = False    # whether the guardian has approved yet

    def __init__(self):
        self.policy = {
            "revision": 3, "guardian": {"enabled": True}, "adblock": {"enabled": True},
            # On in the demo so every page has something to show; a new
            # install has both off.
            "advanced": {"tailscale": True, "syncthing": True, "keyd": True},
            "custom_profiles": [profiles.to_dict(g) for g in DEMO_GROUPS],
            "users": [
                _user(1000, "avi", "grown-up", admin=True),
                _user(1001, "miriam", "grown-up", admin=True),
                _user(1002, "yosef", "custom-kids",
                      blocked_categories=sorted({*KIDS.blocked_categories, "sports"}),
                      youtube={"restrict": "strict", "blocked_categories": ["24", "20", "10", "17", "shorts"]},
                      rules=[{"action": "allow", "pattern": "chabad.org"},
                             {"action": "block", "pattern": "youtube.com/shorts*"}],
                      time={"daily_minutes": 120,
                            "allowed": timelimits.SCHEDULE_PRESETS["after_school"]}),
                _user(1003, "rivky", "custom-teens",
                      time={"allowed": timelimits.SCHEDULE_PRESETS["not_late"]}),
                _user(1004, "shmuli", "custom-little-ones",
                      whitelist_bundles=["torah"],
                      whitelist=["chinuch.org", "ourfamily.example"],
                      time={"daily_minutes": 60}),
            ],
            "guest": {"enabled": False, "mode": "whitelist", "whitelist": []},
        }
        self.requests = [
            {"id": "a" * 32, "uid": 1002, "username": "yosef", "mode": "filtered",
             "url": "https://www.youtube.com/watch?v=k2Qx9", "note": "for school",
             "asked": now - 1200, "why": "category:video"},
            {"id": "b" * 32, "uid": 1003, "username": "rivky", "mode": "filtered",
             "url": "https://www.pinterest.com/pin/8813", "note": "sewing pattern",
             "asked": now - 7200, "why": "category:social"},
        ]
        self.events = [
            {"t": now - 300, "kind": "block", "uid": 1002, "username": "yosef",
             "url": "https://www.youtube.com/watch?v=9fb", "why": "category:video"},
            {"t": now - 2000, "kind": "block", "uid": 1002, "username": "yosef",
             "url": "https://roblox.com/", "why": "category:games"},
            {"t": now - 2100, "kind": "block", "uid": 1002, "username": "yosef",
             "url": "https://roblox.com/", "why": "category:games"},
            {"t": now - 3000, "kind": "pictures", "uid": 1002, "username": "yosef",
             "url": "https://en.wikipedia.org/wiki/Beach"},
            {"t": now - 9000, "kind": "block", "uid": 1003, "username": "rivky",
             "url": "https://twitch.tv/", "why": "category:video"},
            {"t": now - 12000, "kind": "search", "uid": 1003, "username": "rivky",
             "text": "something rude", "why": "it contains a blocked word"},
            {"t": now - 86400 - 1200, "kind": "time", "uid": 1002, "username": "yosef",
             "why": "time:limit"},
            {"t": now - 86400 - 900, "kind": "time", "uid": 1002, "username": "yosef",
             "why": "time:login"},
            {"t": now - 86400 - 3000, "kind": "change", "uid": 1003, "username": "rivky",
             "by": 1001, "by_username": "miriam", "method": "ApplyProfile",
             "args": [1003, "teen"], "guardian": True},
            {"t": now - 86400 - 9000, "kind": "change", "uid": 1002, "username": "yosef",
             "by": 1000, "by_username": "avi", "method": "SetBlockedCategories",
             "args": [1002, ["adult", "sports"]], "guardian": True},
        ]
        self.installed = [
            {"ref": "org.gimp.GIMP", "icon_name": "gimp", "name": "GIMP", "installed_by": "avi", "approved": True},
            {"ref": "org.libreoffice.LibreOffice", "icon_name": "x-office-document", "name": "LibreOffice", "installed_by": "",
             "approved": True},
            {"ref": "org.mozilla.firefox", "icon_name": "firefox", "name": "Firefox", "installed_by": "avi",
             "approved": True},
        ]
        # The shelf a real machine ships with, read from the image's own
        # catalogue so the demo cannot drift from what a family sees.
        self.catalog = _shipped_catalog()

        self._on_progress = self._on_finished = None
        self._on_time_warning = None
        # Seconds of active use so far today, as the real daemon counts them.
        self.used_today = {1002: 80 * 60, 1003: 35 * 60, 1004: 60 * 60}
        self.status = {"pictures": "no_model", "detect_ms": None, "degraded": [],
                       "problems": [],
                       "services": {"kosher-mitm.service": "active", "kosher-dns.service": "active",
                                    "kosher-search.service": "active",
                                    "kosher-searxng.service": "active"}}

    # -- helpers --------------------------------------------------------------

    def _user(self, uid):
        for u in self.policy["users"]:
            if u["uid"] == uid:
                return u
        g = self.policy["guest"]
        if g.get("enabled") and g.get("uid") == uid:
            return g
        raise ValueError(f"uid {uid} is not managed")

    def _change(self, uid, method, args):
        self.policy["revision"] += 1
        who = self._user(uid) if uid is not None else None
        self.events.insert(0, {"t": int(time.time()), "kind": "change",
                               "uid": uid if uid is not None else -1,
                               "username": (who or {}).get("username", "?"),
                               "by": 1000, "by_username": "avi", "method": method,
                               "args": args, "guardian": self.policy["guardian"]["enabled"]})

    # -- session ---------------------------------------------------------------

    def setup_complete(self): return True
    def admin_exists(self): return True, "avi"
    def existing_accounts(self): return []
    def create_first_admin(self, *a): return 1000
    def finish_setup(self, *a): return None
    def finish_setup_with_guardian_account(self, *a): return None
    def disk_security(self):
        return {"encrypted": True, "supported": True, "recovery_saved": True,
                "message": "The system disk is encrypted; its recovery key has been saved."}
    def disk_unlock_status(self):
        return {"available": True, "pending": False, "enrolled": True,
                "message": "Automatic unlock is enrolled. Keep the saved recovery key."}
    def setup_disk_tpm(self, *a):
        raise ValueError("This computer is already set up.")
    def enroll_disk_tpm(self, *a):
        return None
    def prepare_disk_recovery(self, *a):
        raise ValueError("This computer is already set up.")
    def confirm_disk_recovery(self, *a):
        raise ValueError("This computer is already set up.")
    def unlock(self): return None
    def lock(self): return None
    def session_status(self): return True, 3600, True
    def verify_guardian(self, password): self.approved = True
    def verify_guardian_account(self, approver, password): self.approved = True
    def approve(self, approver, password): self.approved = True

    def guardian_needed(self):
        names = {u["uid"]: u["username"] for u in self.policy["users"]}
        guardian = self.policy["guardian"]
        if not guardian["enabled"]:
            who = []
        elif not guardian.get("guards"):
            who = [{"uid": -1, "username": ""}]
        else:
            who = [{"uid": g["guardian"], "username": names[g["guardian"]]}
                   for g in guardian["guards"] if g["guarded"] == self.uid]
        mode = "none" if not guardian["enabled"] else \
            "account" if guardian.get("guards") else "password"
        return {"mode": mode, "minutes": 15, "everyone": who,
                "approvers": [] if self.approved else who}

    def guardian_enabled(self): return self.policy["guardian"]["enabled"]

    def set_guardian_accounts(self, guarded, guardian, two_way, passwords):
        guards = [{"guarded": guarded, "guardian": guardian}]
        if two_way:
            guards.append({"guarded": guardian, "guardian": guarded})
        self.policy["guardian"] = {"enabled": True, "guards": guards}
        self.approved = False
        self._change(None, "SetGuardianAccounts", [])

    def set_guardian_password(self, old, new):
        self.policy["guardian"] = {"enabled": True}
        self.approved = False
        self._change(None, "SetGuardianPassword", [])

    def disable_guardian(self, pw=""):
        self.policy["guardian"] = {"enabled": False}
        self.approved = False
        self._change(None, "DisableGuardian", [])

    # -- policy ----------------------------------------------------------------

    def get_policy(self): return json.loads(json.dumps(self.policy))

    def set_filter_mode(self, uid, mode, pw=""):
        self._user(uid)["mode"] = mode
        self._change(uid, "SetFilterMode", [uid, mode])

    def set_whitelist(self, uid, domains, pw=""):
        self._user(uid)["whitelist"] = sorted(domains)
        self._change(uid, "SetWhitelist", [])

    def list_whitelist_bundles(self):
        """The ready-made approved-site lists, read from the image's own file
        so the demo shows exactly what a machine offers."""
        from . import whitelists

        found = whitelists.describe()
        if found:
            return found
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidate = parent / "os-image/files/usr/share/kosher/whitelist-bundles.json"
            if candidate.exists():
                whitelists.BUNDLE_PATH = candidate
                whitelists._cache = None
                return whitelists.describe()
        return []

    def set_whitelist_bundles(self, uid, bundles, pw=""):
        self._user(uid)["whitelist_bundles"] = sorted(bundles)
        self._change(uid, "SetWhitelistBundles", [uid, sorted(bundles)])

    def set_url_rules(self, uid, rules, pw=""):
        self._user(uid)["rules"] = list(rules)
        self._change(uid, "SetUrlRules", [])

    def set_blocked_categories(self, uid, categories, pw=""):
        self._user(uid)["blocked_categories"] = sorted(categories)
        self._change(uid, "SetBlockedCategories", [uid, sorted(categories)])

    def set_media_level(self, uid, level, pw=""):
        self._user(uid)["media_level"] = level
        self._change(uid, "SetMediaLevel", [uid, level])

    def set_filter_ai(self, uid, enabled, pw=""):
        self._user(uid)["filter_ai"] = enabled
        self._change(uid, "SetFilterAI", [uid, enabled])

    def set_language_filter(self, uid, setting, pw=""):
        self._user(uid)["language_filter"] = setting
        self._change(uid, "SetLanguageFilter", [uid, setting])

    def set_youtube(self, uid, settings, pw=""):
        self._user(uid)["youtube"] = dict(settings)
        self._change(uid, "SetYouTube", [uid])

    def set_calm(self, uid, settings, pw=""):
        self._user(uid)["calm"] = dict(settings)
        self._change(uid, "SetCalm", [uid])

    def search_youtube_channels(self, query):
        """Made-up channels shaped like the real answer; the demo never
        goes to YouTube."""
        slug = "".join(ch for ch in query.lower() if ch.isalnum()) or "channel"
        return [{"id": f"UCdemo{slug}{i:02d}"[:24].ljust(24, "x"),
                 "title": f"{query.title()} {i}" if i > 1 else query.title(),
                 "handle": f"@{slug}{i if i > 1 else ''}",
                 "subscribers": f"{12 * i}K subscribers"} for i in range(1, 6)]

    def set_user_admin(self, uid, admin, pw=""):
        self._user(uid)["admin"] = admin
        self._change(uid, "SetUserAdmin", [uid, admin])

    def set_layout(self, uid, layout):
        self._user(uid)["layout"] = layout
        self._change(uid, "SetLayout", [uid, layout])

    def set_cover_style(self, uid, style):
        self._user(uid)["cover_style"] = style
        self._change(uid, "SetCoverStyle", [uid, style])

    def set_adblock(self, enabled, pw=""):
        self.policy["adblock"]["enabled"] = enabled
        self._change(None, "SetAdBlock", [enabled])

    def set_adblock_allowed(self, hosts, pw=""):
        self.policy["adblock"]["allowed"] = sorted(set(hosts))
        self._change(None, "SetAdBlockAllowed", [list(hosts)])

    def my_layout(self): return self._user(1002).get("layout", "classic")

    def set_my_layout(self, layout):
        """The Look app's choice for the person at the keyboard: in the demo, yosef."""
        self.set_layout(1002, layout)

    def my_compositor(self): return self._user(1002).get("compositor", "niri")

    def set_my_compositor(self, compositor):
        """What the advanced desktop runs on, for yosef. Not logged: the
        person's own choice, like SetMyLayout."""
        self._user(1002)["compositor"] = compositor

    def get_my_settings(self):
        """What My Filter shows the person at the keyboard: in the demo, yosef."""
        u = self._user(1002)
        settings = {k: u.get(k) for k in ("username", "mode", "whitelist", "blocked_categories",
                                          "media_level", "language_filter", "youtube")}
        settings["managed"] = True
        state = self._time_state(u)
        settings["time"] = {
            "admin": False, "limited": state["limited"],
            "daily_minutes": timelimits.daily_minutes(u.get("time")),
            "allowed": timelimits.grid(u.get("time")),
            "today": timelimits.grid(u.get("time"))[time.localtime().tm_wday],
            "used": state["used"], "left": state["left"], "block_ends": state["block_ends"],
        }
        return settings

    # -- time ---------------------------------------------------------------------

    def _time_state(self, u):
        return timelimits.status(u.get("time"), self.used_today.get(u["uid"], 0))

    def set_developer_tools(self, uid, enabled, pw=""):
        self._user(uid)["developer_tools"] = bool(enabled)
        if not enabled:
            self._user(uid).pop("ssh_in", None)
            self._user(uid).pop("test_vms", None)
        self._change(uid, "SetDeveloperTools", [uid, bool(enabled)])

    def set_ssh_in(self, uid, enabled, pw=""):
        self._user(uid)["ssh_in"] = bool(enabled)
        self._change(uid, "SetSshIn", [uid, bool(enabled)])

    def set_test_vms(self, uid, enabled, pw=""):
        self._user(uid)["test_vms"] = bool(enabled)
        self._change(uid, "SetTestVms", [uid, bool(enabled)])

    # Test machines and system health belong to kosherctl, not to any
    # screen; the demo answers them so nothing it is asked is missing.
    def start_test_vm(self, ssh_port, host_ports=(), uid=-1):
        raise RuntimeError("the demo cannot start a test machine's network")

    def stop_test_vm(self, session_id):
        return None

    def test_vm_status(self):
        return {"allowed": False, "available": False, "sessions": []}

    def system_health(self):
        return {"failed": []}

    def set_build_sources(self, hosts, pw=""):
        self.policy.setdefault("developer", {})["build_sources_extra"] = sorted(set(hosts))
        self._change(None, "SetBuildSources", [list(hosts)])

    def set_boot_menu_password(self, password, pw=""):
        self._boot_menu = True
        self._change(None, "SetBootMenuPassword", [])

    def boot_menu_protected(self):
        return getattr(self, "_boot_menu", True)

    # Tailscale: signed out to begin with; signing in "finishes in the
    # browser" on the second look at the status.
    def tailscale_status(self):
        if not self.policy["advanced"].get("tailscale"):
            return {"enabled": False, "installed": True, "state": "Off",
                    "signed_in": False, "connected": False}
        looks = getattr(self, "_tailscale_looks", None)
        if looks is not None:
            self._tailscale_looks = looks + 1
            if looks >= 1:
                self._tailscale_looks = None
                self._tailscale = True
        if not getattr(self, "_tailscale", False):
            return {"installed": True, "state": "NeedsLogin", "signed_in": False,
                    "connected": False}
        return {"installed": True, "state": "Running", "signed_in": True,
                "connected": True, "user": "parent@example.com",
                "tailnet": "parent@example.com", "dns_suffix": "tail1234.ts.net",
                "name": "kosheros.tail1234.ts.net",
                "addresses": ["100.101.102.103", "fd7a:115c:a1e0::1"]}

    def tailscale_sign_in(self, pw=""):
        self._tailscale_looks = 0
        self._change(None, "TailscaleSignIn", [])
        return "https://login.tailscale.com/a/demo"

    def tailscale_sign_out(self):
        self._tailscale = False
        self._change(None, "TailscaleSignOut", [])

    def set_tailscale_enabled(self, enabled, guardian_password=""):
        self.policy["advanced"]["tailscale"] = bool(enabled)
        self._change(None, "SetTailscaleEnabled", [bool(enabled)])

    def set_syncthing_enabled(self, enabled, guardian_password=""):
        self.policy["advanced"]["syncthing"] = bool(enabled)
        self._change(None, "SetSyncthingEnabled", [bool(enabled)])

    def set_keyd_enabled(self, enabled, guardian_password=""):
        self.policy["advanced"]["keyd"] = bool(enabled)
        self._change(None, "SetKeydEnabled", [bool(enabled)])

    def set_network_access(self, uid, video_calls, extra_ports, pw=""):
        u = self._user(uid)
        u["video_calls"] = bool(video_calls)
        u["extra_ports"] = sorted(set(int(p) for p in extra_ports))
        self._change(uid, "SetNetworkAccess", [uid, bool(video_calls), u["extra_ports"]])

    def set_lan_hosts(self, uid, hosts, pw=""):
        from .webguard import normalize_lan_hosts

        self._user(uid)["lan_hosts"] = normalize_lan_hosts(hosts)
        self._change(uid, "SetLanHosts", [uid, self._user(uid)["lan_hosts"]])

    def set_ssh(self, uid, anywhere, hosts, pw=""):
        u = self._user(uid)
        u["ssh_anywhere"] = bool(anywhere)
        u["ssh_hosts"] = [str(h) for h in hosts]
        self._change(uid, "SetSsh", [uid, bool(anywhere), u["ssh_hosts"]])

    def set_time_limits(self, uid, settings, pw=""):
        self._user(uid)["time"] = timelimits.parse(settings)
        self._change(uid, "SetTimeLimits", [uid, timelimits.parse(settings)])

    def time_usage(self):
        out = {}
        for u in self.policy["users"]:
            if u.get("admin"):
                out[str(u["uid"])] = {"admin": True, "limited": False, "used": 0,
                                      "signed_in": u["uid"] == 1000}
                continue
            state = self._time_state(u)
            state["signed_in"] = u["uid"] in (1002, 1003)
            out[str(u["uid"])] = state
        g = self.policy["guest"]
        if g.get("enabled") and g.get("uid") is not None:
            out[str(g["uid"])] = {**self._time_state(g), "signed_in": False}
        return out

    def connect_time_signals(self, on_warning):
        self._on_time_warning = on_warning
        return 2

    def apply_profile(self, uid, key, pw=""):
        u = self._user(uid)
        if not key:
            u["profile"] = None
            self._change(uid, "ApplyProfile", [uid, key])
            return
        p = profiles.get(key, self.policy["custom_profiles"])
        profiles.apply(u, p)
        u["profile"] = key
        self._change(uid, "ApplyProfile", [uid, key])

    def list_profiles(self): return profiles.describe(self.policy["custom_profiles"])

    def save_profile(self, uid, label, description="", pw=""):
        group = profiles.from_user(self._user(uid), label, description)
        self.policy["custom_profiles"] = [p for p in self.policy["custom_profiles"]
                                          if p["key"] != group.key] + [profiles.to_dict(group)]
        self._user(uid)["profile"] = group.key
        for member in profiles.members(self.policy["users"], group.key):
            profiles.apply(member, group)
        self._change(uid, "SaveProfile", [uid, label])
        return group.key

    def delete_profile(self, key, pw=""):
        self.policy["custom_profiles"] = [p for p in self.policy["custom_profiles"]
                                          if p["key"] != key]
        for member in profiles.members(self.policy["users"], key):
            member["profile"] = None
        self._change(None, "DeleteProfile", [key])

    def list_categories(self):
        from kosherd.categories import CATEGORY_LABELS

        return {"domains": 5_273_843, "version": "2026-09-10", "source": "demo",
                "categories": [{"name": n, "label": l, "present": True}
                               for n, l in sorted(CATEGORY_LABELS.items(),
                                                  key=lambda kv: kv[1].lower())]}

    def create_user(self, username, full_name, mode):
        uid = max(u["uid"] for u in self.policy["users"]) + 1
        groups = {p["key"] for p in self.policy["custom_profiles"]}
        if mode in groups:
            user = _user(uid, username, "filtered")
            profiles.apply(user, profiles.get(mode, self.policy["custom_profiles"]))
            user["profile"] = mode
        else:
            user = _user(uid, username, mode)
        self.policy["users"].append(user)
        self._change(None, "CreateUser", [username])
        return uid

    def adopt_user(self, username, mode):
        return self.create_user(username, username, mode)

    def reset_password(self, uid):
        user = self._user(uid)
        if user.get("admin"):
            raise RuntimeError(f"{user['username']} is an administrator, and an "
                               "administrator changes their own password in Settings")
        user["password_at_login"] = True
        self._change(uid, "ResetPassword", [uid])

    def remove_user(self, uid):
        self.policy["users"] = [u for u in self.policy["users"] if u["uid"] != uid]
        self._change(None, "RemoveUser", [uid])

    def set_guest_config(self, enabled, mode, whitelist, pw=""):
        g = self.policy["guest"]
        g["enabled"] = enabled
        if enabled:
            g.setdefault("uid", 1010)
        groups = {p["key"] for p in self.policy["custom_profiles"]}
        p = (profiles.get(mode, self.policy["custom_profiles"]) if mode in groups
             else profiles.for_mode(mode))
        g.update(mode=p.mode, blocked_categories=list(p.blocked_categories),
                 media_level=p.media_level, language_filter=p.language_filter,
                 youtube=dict(p.youtube))
        g["whitelist"] = sorted(whitelist)
        self._change(None, "SetGuestConfig", [enabled, mode])

    def set_captive_mode(self, uid, minutes): self._change(uid, "SetCaptiveMode", [uid, minutes])

    # -- lists -------------------------------------------------------------------

    def get_list_edits(self, name):
        return {"add": {"blast": "bother"} if name == "wordlist.json" else {},
                "remove": [], "shipped": 119}

    def edit_list(self, name, add, remove, pw=""): self._change(None, "EditList", [name])

    # -- requests and activity -------------------------------------------------

    def filter_status(self): return dict(self.status)
    def list_requests(self): return list(self.requests)

    def approve_request(self, request_id, whole_site=False, pw=""):
        self.requests = [r for r in self.requests if r["id"] != request_id]
        self._change(None, "ApproveRequest", [])

    def dismiss_request(self, request_id):
        self.requests = [r for r in self.requests if r["id"] != request_id]
        self._change(None, "DismissRequest", [])

    def allow_url(self, uid, url, whole_site=False, pw=""):
        self._change(uid, "AllowUrl", [uid, url, whole_site])

    def bypass_url(self, uid, url, whole_site=False, pw=""):
        self._change(uid, "BypassUrl", [uid, url, whole_site])

    def grant_url(self, uid, url, level, scope, pw=""):
        self._change(uid, "GrantUrl", [uid, url, level, scope])

    def list_activity(self, since=0, uid=-1):
        return [e for e in self.events if e["t"] >= since and (uid < 0 or e["uid"] == uid)]

    def activity_summary(self):
        from kosherd import activity

        today = activity.day_start()
        return {str(u): c for u, c in activity.summary(
            [e for e in self.events if e["t"] >= today]).items()}

    def usage(self):
        """Ninety days of made-up but plausible numbers: a few hundred
        requests an hour of browsing, a block now and then, most requests
        through the filter in under 25 ms."""
        from kosherd import usage

        store = {"days": {}, "total": {}}
        today = time.time()
        # uid: (requests a day, share blocked, pictures a day)
        people = {1000: (2600, 0.002, 4), 1001: (1900, 0.001, 2),
                  1002: (3400, 0.006, 22), 1003: (2200, 0.004, 9)}
        for back in range(90):
            day = usage.day_key(today - back * 86400)
            wobble = 0.6 + ((back * 37) % 9) / 10
            for uid, (requests, blocked, pictures) in people.items():
                n = int(requests * wobble)
                entry = usage.empty()
                entry.update(requests=n, bytes_in=n * 61_000, bytes_out=n * 1_900,
                             blocked=int(n * blocked), pictures=int(pictures * wobble),
                             videos=int(blocked * 300), searches=int(blocked * 1000))
                media = int(n * 0.12)
                web = n - media
                web_lat = [int(web * f) for f in
                           (.24, .2, .22, .15, .12, .05, .015, .004, .001, 0, 0, 0, 0)]
                media_lat = [int(media * f) for f in
                             (.01, .02, .04, .08, .15, .2, .2, .16, .09, .04, .01, 0, 0)]
                entry["lat"] = [w + m for w, m in zip(web_lat, media_lat)]
                entry["lat_ms"] = web * 6 + media * 110
                entry["media_lat"] = media_lat
                entry["media_lat_ms"] = media * 110
                if back < usage.KEEP_DAYS:
                    store["days"].setdefault(day, {})[str(uid)] = entry
                usage.merge(store["total"].setdefault(str(uid), usage.empty()), entry)
                store["since"] = day
        return usage.report(store)

    # -- apps ----------------------------------------------------------------------

    def list_catalog(self): return {"apps": list(self.catalog)}

    def list_store_apps(self, uid=None):
        """What the Store shows: the approved list for an approved-only
        account, the approved list plus a shelf of pretend store apps for
        one opened to the whole store — minus what is blocked for it. The
        real daemon reads the caller's uid from the bus; the demo takes the
        first administrator's view unless told otherwise."""
        import os

        uid = os.getuid() if uid is None else uid
        account = next((u for u in self.policy["users"] if u["uid"] == uid), None)
        if account is None:
            account = next(u for u in self.policy["users"] if u.get("admin"))
        index = [*self.catalog, *DEMO_STORE_APPS]
        return {"access": appaccess.access_of(account), "ready": True,
                "apps": appaccess.visible(account, index, self.catalog,
                                          () if self.policy["advanced"].get("syncthing")
                                          else ("nixpkgs#syncthing",))}

    def set_user_app_access(self, uid, access, guardian_password=""):
        self._user(uid)["app_access"] = access
        self._change(uid, "SetUserAppAccess", [uid, access])

    def set_user_blocked_app_kinds(self, uid, kinds, guardian_password=""):
        self._user(uid)["blocked_app_kinds"] = sorted(kinds)
        self._change(uid, "SetUserBlockedAppKinds", [uid, sorted(kinds)])

    def set_user_blocked_apps(self, uid, refs, guardian_password=""):
        self._user(uid)["blocked_apps"] = sorted(refs)
        self._change(uid, "SetUserBlockedApps", [uid, sorted(refs)])

    def set_user_app_approval(self, uid, ref, approved, guardian_password=""):
        u = self._user(uid)
        refs = set(u.get("approved_apps") or [])
        (refs.add if approved else refs.discard)(ref)
        u["approved_apps"] = sorted(refs)
        self._change(uid, "SetUserAppApproval", [uid, ref, bool(approved)])

    def set_syncthing_lan(self, uid, enabled, guardian_password=""):
        self._user(uid)["syncthing_lan"] = bool(enabled)
        self._change(uid, "SetSyncthingLan", [uid, bool(enabled)])

    def list_installed(self): return [a["ref"] for a in self.installed]
    def list_installed_details(self): return list(self.installed)
    def list_my_installed_details(self):
        return [{k: v for k, v in a.items() if k not in ("installed_by", "installed_by_uid")}
                for a in self.installed]
    def set_user_apps(self, uid, refs): self._user(uid)["apps"] = list(refs)
    def install_app(self, ref):
        self._install_app(ref)

    def install_app_for(self, uid: int, ref: str) -> None:
        """Simulate an administrator installing for the selected account."""
        account = self._user(uid)
        self._install_app(ref, installed_by=account["username"], installed_by_uid=uid)

    def _install_app(self, ref, installed_by="you", installed_by_uid=None):
        """Pretend to install: progress over a second, then finished."""
        from gi.repository import GLib

        steps = [(20, "Downloading"), (60, "Downloading"), (90, "Installing"), (100, "Done")]

        def tick(i=0):
            if i < len(steps):
                percent, status = steps[i]
                if self._on_progress:
                    self._on_progress(ref, percent, status)
                GLib.timeout_add(250, tick, i + 1)
            else:
                name = next((a["name"] for a in self.catalog if a["ref"] == ref), ref)
                entry = {"ref": ref, "name": name, "installed_by": installed_by,
                         "approved": True}
                if installed_by_uid is not None:
                    entry["installed_by_uid"] = installed_by_uid
                self.installed.append(entry)
                if self._on_finished:
                    self._on_finished(ref, True, "")
            return False

        GLib.timeout_add(250, tick)

    # -- updates: the first two installed apps have a newer build ------------------

    def check_app_updates(self):
        return self.list_app_updates()

    def list_app_updates(self):
        pending = getattr(self, "_updated", set())
        out = []
        for app in self.installed[:2]:
            if app["ref"] in pending:
                continue
            out.append({"ref": app["ref"], "name": app["name"], "version": "2.1",
                        "commit": "a1b2c3d4e5f6", "latest": "f6e5d4c3b2a1"})
        return out

    def update_app(self, ref):
        """Pretend to update: progress over a second, then finished."""
        from gi.repository import GLib

        steps = [(15, "Downloading"), (55, "Downloading"), (90, "Updating…"), (100, "Done")]

        def tick(i=0):
            if i < len(steps):
                percent, status = steps[i]
                if self._on_progress:
                    self._on_progress(ref, percent, status)
                GLib.timeout_add(250, tick, i + 1)
            else:
                self.__dict__.setdefault("_updated", set()).add(ref)
                if self._on_finished:
                    self._on_finished(ref, True, "")
            return False

        GLib.timeout_add(250, tick)

    def update_all_apps(self):
        refs = [u["ref"] for u in self.list_app_updates()]
        for ref in refs:
            self.update_app(ref)
        return len(refs)

    def remove_app(self, ref):
        from gi.repository import GLib

        self.installed = [a for a in self.installed if a["ref"] != ref]
        if self._on_finished:
            GLib.timeout_add(300, lambda: (self._on_finished(ref, True, ""), False)[1])

    def set_user_can_install(self, uid, can): self._user(uid)["can_install_apps"] = can

    def search_apps(self, query):
        return [{"ref": f"org.example.{query.title()}{i}", "name": f"{query.title()} {i}",
                 "summary": "A search result"} for i in range(1, 6)]

    def approve_app(self, ref, name="", summary=""):
        self.catalog.append({"ref": ref, "name": name or ref, "summary": summary})

    def unapprove_app(self, ref):
        self.catalog = [a for a in self.catalog if a["ref"] != ref]

    def connect_app_signals(self, on_progress, on_finished):
        self._on_progress, self._on_finished = on_progress, on_finished
        return 1

    # -- system --------------------------------------------------------------------

    def filter_log(self, lines=200):
        return ("2026-09-16T10:00:01+0000 kosheros kosher-mitm[812]: blocked a YouTube video (category)\n"
                "2026-09-16T10:00:07+0000 kosheros kosher-mitm[812]: hid a picture from example.com\n")

    def check_update(self):
        return {"ok": True, "available": True, "version": "0.1.0-pre.12", "channel": "edge",
                "image": "ghcr.io/aareman/kosher-linux:edge", "digest": "sha256:demo",
                "raw": "Update available for: ghcr.io/aareman/kosher-linux:edge\n"
                       "  Version: 0.1.0-pre.12"}

    def connect_update_signals(self, on_progress, on_finished):
        self._on_update_progress, self._on_update_finished = on_progress, on_finished
        return 2

    def disconnect_signals(self, subscription):
        if subscription == 2:
            self._on_update_progress = self._on_update_finished = None
        elif subscription == 4:
            self._on_wifi_sign_in = None

    def list_channels(self):
        from kosherd import updates

        return updates.describe_channels(
            self.deployment_status()["booted"]["image"])

    def set_channel(self, channel, pw=""):
        """Pretend to switch: the same pull, then the same staged update."""
        self._demo_channel = channel
        self._change(None, "SetChannel", [channel])
        self._pretend_pull()

    def apply_update(self):
        """Pretend to update: a pull that takes a few seconds, then staged."""
        self._change(None, "ApplyUpdate", [])
        self._pretend_pull()

    def _pretend_pull(self):
        from gi.repository import GLib

        steps = [(0, "Pulling image (1 of 4)"), (18, "Pulling image (1 of 4)"),
                 (41, "Pulling image (2 of 4)"), (67, "Pulling image (3 of 4)"),
                 (88, "Pulling image (4 of 4)"), (96, "Deploying"), (100, "Update ready")]

        def tick(i=0):
            progress = getattr(self, "_on_update_progress", None)
            finished = getattr(self, "_on_update_finished", None)
            if i < len(steps):
                if progress:
                    progress(*steps[i])
                GLib.timeout_add(600, tick, i + 1)
            elif finished:
                finished(True, "")
            return False

        GLib.timeout_add(300, tick)

    # -- first-boot network ------------------------------------------------------

    def network_status(self):
        return {"online": False, "kind": "", "name": "", "wifi_hardware": True}

    def list_wifi(self):
        return [{"ssid": "Home", "signal": 82, "secured": True, "active": False},
                {"ssid": "Shul Guest", "signal": 61, "secured": False, "active": False},
                {"ssid": "Next door", "signal": 34, "secured": True, "active": False}]

    def wifi_sign_in(self):
        """The demo network has no captive portal."""
        return ""

    def connect_wifi_sign_in(self, on_change):
        self._on_wifi_sign_in = on_change
        return 4

    def connect_wifi(self, ssid, password=""):
        if ssid == "Home" and password != "letmein":
            raise RuntimeError("That password was not accepted. Check it and try again.")
        self.network_status = lambda: {"online": True, "kind": "wifi", "name": ssid,
                                       "wifi_hardware": True}

    def reboot(self):
        self._change(None, "Reboot", [])

    def set_auto_updates(self, schedule, notify):
        self.policy.setdefault("updates", {}).update(auto=schedule, notify=bool(notify))
        self._change(None, "SetAutoUpdates", [schedule, bool(notify)])

    def auto_update_status(self):
        updates = self.policy.get("updates") or {}
        return {"schedule": updates.get("auto", "weekly"),
                "notify": updates.get("notify", True),
                "last_success": now - 2 * 86400, "last_attempt": now - 2 * 86400,
                "last_error": None, "next_due": now + 5 * 86400, "pending": None}

    def run_auto_update(self, now=False):
        return {"result": "none"}

    def set_auto_app_updates(self, schedule, mode):
        self.policy.setdefault("updates", {})["apps"] = {"schedule": schedule, "mode": mode}
        self._change(None, "SetAutoAppUpdates", [schedule, mode])

    def auto_app_update_status(self):
        settings = (self.policy.get("updates") or {}).get("apps") or {}
        return {"schedule": settings.get("schedule", "off"),
                "mode": settings.get("mode", "update"), "running": False}

    def run_auto_app_update(self, now=False):
        return {"result": "started"}

    def pending_app_updates(self):
        return {}

    def pending_update(self):
        return {}

    def connect_update_ready(self, on_ready):
        return 3

    def system_health(self):
        """The sample computer has no failed services."""
        return {"failed": []}

    def deployment_status(self):
        channel = getattr(self, "_demo_channel", "edge")
        image = f"ghcr.io/aareman/kosher-linux:{channel}"
        return {"booted": {"image": image, "version": "0.1.0-pre.11",
                           "channel": channel, "timestamp": now - 3600},
                "rollback": {"image": image, "channel": channel,
                             "version": "0.1.0-pre.9", "timestamp": now - 90000},
                "staged": None, "rollback_queued": False}

    def rollback(self, guardian_password=""): self._change(None, "Rollback", [])

    def list_unused_apps(self): return []

    def remove_unused_apps(self): return {"count": 0, "size": 0}

    def try_image(self, what, pw=""):
        """Pretend to try a build: the same pull as an update."""
        self._change(None, "TryImage", [what])
        self._pretend_pull()

    def return_to_kept(self): self._change(None, "ReturnToKept", [])

    # -- portal ------------------------------------------------------------------------

    def enrol(self, url, code, pw=""): return "demo-device"
    def unenrol(self, pw=""): return None
    def sync_now(self): return False
    def portal_status(self): return {"enrolled": False}
