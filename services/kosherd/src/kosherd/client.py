"""D-Bus client for kosherd — shared by kosherctl and the admin app."""

from __future__ import annotations

import json

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from . import BUS_NAME, OBJECT_PATH
from .access import needs_admin_session


# The ref the daemon reports the leftover-runtime cleanup under (apps.py
# says the same; this module stays free of Flatpak).
CLEANUP_REF = "kosheros.cleanup"


class DaemonClient:
    def __init__(self, *, unlock_first: bool = False) -> None:
        """`unlock_first`: open the administrator session (Unlock) before
        the first call that would otherwise ask for a password, so a run
        of such calls is one prompt rather than one per polkit action.
        kosherctl sets it; the admin app unlocks for itself on opening."""
        self._conn = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self._unlock_first = unlock_first

    def _call(self, iface: str, method: str, signature: str | None = None, *args,
              timeout_ms: int = GLib.MAXINT):
        """`timeout_ms`: by default none, since polkit prompts block. A
        caller that must not wait on a kosherd still starting, such as a
        sign-in step, passes its own."""
        if self._unlock_first and needs_admin_session(method):
            self._unlock_first = False
            self.unlock()
        params = GLib.Variant(signature, args) if signature else None
        result = self._conn.call_sync(
            BUS_NAME, OBJECT_PATH, f"org.kosherlinux.Daemon1.{iface}", method,
            params, None, Gio.DBusCallFlags.NONE, timeout_ms, None,
        )
        return result.unpack() if result else ()

    # First-boot setup (only available until an admin exists)
    def setup_complete(self) -> bool:
        return self._call("Setup", "IsComplete")[0]

    def admin_exists(self) -> tuple[bool, str]:
        """(exists, username) — lets an interrupted wizard skip the account step."""
        return tuple(self._call("Setup", "AdminExists"))

    def existing_accounts(self) -> list[str]:
        """Login accounts an installer or image created before setup."""
        return list(self._call("Setup", "ExistingAccounts")[0])

    def create_first_admin(self, username: str, full_name: str, password: str) -> int:
        return self._call("Setup", "CreateFirstAdmin", "(sss)",
                          username, full_name, password)[0]

    def network_status(self) -> dict:
        """Is this machine online, and by what; whether it has Wi-Fi at all."""
        return json.loads(self._call("Setup", "NetworkStatus")[0])

    def list_wifi(self) -> list[dict]:
        """Networks in range: ssid, signal, secured, active. Rescans."""
        return json.loads(self._call("Setup", "ListWifi")[0])

    def connect_wifi(self, ssid: str, password: str = "") -> None:
        self._call("Setup", "ConnectWifi", "(ss)", ssid, password)

    def finish_setup(self, guardian_password: str, grub_password: str) -> None:
        self._call("Setup", "FinishSetup", "(ss)", guardian_password, grub_password)

    def finish_setup_with_guardian_account(self, username: str, full_name: str, password: str,
                                           two_way: bool, grub_password: str) -> None:
        """Finish setup with a second administrator as the guardian."""
        self._call("Setup", "FinishSetupWithGuardianAccount", "(sssbs)",
                   username, full_name, password, two_way, grub_password)

    def disk_security(self) -> dict:
        return json.loads(self._call("Setup", "DiskSecurity")[0])

    def setup_disk_tpm(self, password: str, enabled: bool) -> None:
        self._call("Setup", "SetupDiskTpm", "(sb)", password, enabled)

    def disk_unlock_status(self) -> dict:
        return json.loads(self._call("System", "DiskUnlockStatus")[0])

    def enroll_disk_tpm(self, password: str) -> None:
        self._call("System", "EnrollDiskTpm", "(s)", password)

    def prepare_disk_recovery(self, disk_password: str) -> str:
        return self._call("Setup", "PrepareDiskRecovery", "(s)", disk_password)[0]

    def confirm_disk_recovery(self, recovery_key: str) -> None:
        self._call("Setup", "ConfirmDiskRecovery", "(s)", recovery_key)

    # Session — one polkit prompt, then a sliding-timeout admin session
    def unlock(self) -> None:
        self._call("Session", "Unlock")

    def lock(self) -> None:
        self._call("Session", "Lock")

    def session_status(self) -> tuple[bool, int, bool]:
        return self._call("Session", "Status")

    def verify_guardian(self, password: str) -> None:
        self._call("Session", "VerifyGuardian", "(s)", password)

    def verify_guardian_account(self, approver: int, password: str) -> None:
        self._call("Session", "VerifyGuardianAccount", "(is)", approver, password)

    def guardian_needed(self) -> dict:
        """{"mode", "minutes", "approvers": [{"uid", "username"}],
        "everyone": [...]}: whose approval this account's next protected
        change still needs, and everyone who approves its changes. uid -1 is
        the shared guardian password."""
        return json.loads(self._call("Session", "GuardianNeeded")[0])

    def approve(self, approver: int, password: str) -> None:
        """One approver from guardian_needed() enters their password."""
        if approver < 0:
            self.verify_guardian(password)
        else:
            self.verify_guardian_account(approver, password)

    # Profiles
    def get_policy(self) -> dict:
        return json.loads(self._call("Profiles", "GetPolicy")[0])

    def set_filter_mode(self, uid: int, mode: str, guardian_password: str = "") -> None:
        self._call("Profiles", "SetFilterMode", "(iss)", uid, mode, guardian_password)

    def set_whitelist(self, uid: int, domains: list[str], guardian_password: str = "") -> None:
        self._call("Profiles", "SetWhitelist", "(iass)", uid, domains, guardian_password)

    def list_whitelist_bundles(self) -> list[dict]:
        return json.loads(self._call("Profiles", "ListWhitelistBundles")[0])

    def set_whitelist_bundles(self, uid: int, bundles: list[str],
                              guardian_password: str = "") -> None:
        self._call("Profiles", "SetWhitelistBundles", "(iass)", uid, bundles,
                   guardian_password)

    def set_url_rules(self, uid: int, rules: list[dict], guardian_password: str = "") -> None:
        self._call("Profiles", "SetUrlRules", "(iss)",
                   uid, json.dumps(rules), guardian_password)

    def set_blocked_categories(self, uid: int, categories: list[str],
                               guardian_password: str = "") -> None:
        self._call("Profiles", "SetBlockedCategories", "(iass)",
                   uid, categories, guardian_password)

    def get_list_edits(self, list_name: str) -> dict:
        return json.loads(self._call("Profiles", "GetListEdits", "(s)",
                                     list_name)[0])

    def edit_list(self, list_name: str, add, remove: list[str],
                  guardian_password: str = "") -> None:
        self._call("Profiles", "EditList", "(ssass)", list_name,
                   json.dumps(add), remove, guardian_password)

    def filter_status(self) -> dict:
        return json.loads(self._call("Profiles", "FilterStatus")[0])

    def get_my_settings(self) -> dict:
        """The caller's own filter settings. No privilege, no password."""
        return json.loads(self._call("Profiles", "GetMySettings")[0])

    def list_requests(self) -> list[dict]:
        return json.loads(self._call("Profiles", "ListRequests")[0])

    def approve_request(self, request_id: str, whole_site: bool = False,
                        guardian_password: str = "") -> None:
        self._call("Profiles", "ApproveRequest", "(sbs)", request_id,
                   whole_site, guardian_password)

    def dismiss_request(self, request_id: str) -> None:
        self._call("Profiles", "DismissRequest", "(s)", request_id)

    def allow_url(self, uid: int, url: str, whole_site: bool = False,
                  guardian_password: str = "") -> None:
        self._call("Profiles", "AllowUrl", "(isbs)", uid, url, whole_site,
                   guardian_password)

    def bypass_url(self, uid: int, url: str, whole_site: bool = False,
                   guardian_password: str = "") -> None:
        self._call("Profiles", "BypassUrl", "(isbs)", uid, url, whole_site,
                   guardian_password)

    def grant_url(self, uid: int, url: str, level: str, scope: str,
                  guardian_password: str = "") -> None:
        """level: allow, pictures or bypass; scope: page, folder or site."""
        self._call("Profiles", "GrantUrl", "(issss)", uid, url, level, scope,
                   guardian_password)

    def list_activity(self, since: int = 0, uid: int = -1) -> list[dict]:
        return json.loads(self._call("Profiles", "ListActivity", "(ii)",
                                     since, uid)[0])

    def activity_summary(self) -> dict:
        """Today's counts, keyed by uid as a string (JSON keys)."""
        return json.loads(self._call("Profiles", "ActivitySummary")[0])

    def usage(self) -> dict:
        """Traffic, blocks and filter time by range, then by uid as a
        string (usage.report)."""
        return json.loads(self._call("Profiles", "Usage")[0])

    def set_media_level(self, uid: int, level: str,
                        guardian_password: str = "") -> None:
        self._call("Profiles", "SetMediaLevel", "(iss)", uid, level,
                   guardian_password)

    def set_filter_ai(self, uid: int, enabled: bool, guardian_password: str = "") -> None:
        self._call("Profiles", "SetFilterAI", "(ibs)", uid, enabled, guardian_password)

    def set_language_filter(self, uid: int, setting: str,
                            guardian_password: str = "") -> None:
        self._call("Profiles", "SetLanguageFilter", "(iss)", uid, setting,
                   guardian_password)

    def set_youtube(self, uid: int, settings: dict,
                    guardian_password: str = "") -> None:
        self._call("Profiles", "SetYouTube", "(iss)", uid,
                   json.dumps(settings), guardian_password)

    def set_calm(self, uid: int, settings: dict,
                 guardian_password: str = "") -> None:
        """The calmer addictive sites (#179): {"enabled", "feed_items",
        "sites": {<site>: {"daily_minutes"}}}, empty to turn it off."""
        self._call("Profiles", "SetCalm", "(iss)", uid,
                   json.dumps(settings), guardian_password)

    def search_youtube_channels(self, query: str) -> list[dict]:
        """Channels matching a name, best first: `id`, `title`, and when
        known `handle` and `subscribers`."""
        return json.loads(self._call("Profiles", "SearchYouTubeChannels", "(s)", query)[0])

    def set_user_admin(self, uid: int, admin: bool,
                       guardian_password: str = "") -> None:
        self._call("Profiles", "SetUserAdmin", "(ibs)", uid, admin,
                   guardian_password)

    def set_layout(self, uid: int, layout: str) -> None:
        self._call("Profiles", "SetLayout", "(is)", uid, layout)

    def set_cover_style(self, uid: int, style: str) -> None:
        self._call("Profiles", "SetCoverStyle", "(is)", uid, style)

    def set_adblock(self, enabled: bool, guardian_password: str = "") -> None:
        """Ads and trackers blocked at the resolvers, for every account."""
        self._call("Profiles", "SetAdBlock", "(bs)", enabled, guardian_password)

    def set_adblock_allowed(self, hosts: list[str], guardian_password: str = "") -> None:
        """Hosts the ad blocker leaves reachable although the tracker lists
        carry them (#265), beyond the built-in payment-security set."""
        self._call("Profiles", "SetAdBlockAllowed", "(ass)", list(hosts), guardian_password)

    def set_developer_tools(self, uid: int, enabled: bool, guardian_password: str = "") -> None:
        """May the account use the Nix daemon and the package registries
        itself (nix, devbox, devenv from a shell)?"""
        self._call("Profiles", "SetDeveloperTools", "(ibs)", uid, bool(enabled), guardian_password)

    def set_ssh_in(self, uid: int, enabled: bool, guardian_password: str = "") -> None:
        """May the account be signed in to over SSH with a key? Needs
        developer tools on."""
        self._call("Profiles", "SetSshIn", "(ibs)", uid, bool(enabled), guardian_password)

    def set_test_vms(self, uid: int, enabled: bool, guardian_password: str = "") -> None:
        """May the account run POM OS test machines with a network of
        their own (#307)? Needs developer tools on."""
        self._call("Profiles", "SetTestVms", "(ibs)", uid, bool(enabled), guardian_password)

    def start_test_vm(self, ssh_port: int, host_ports: list[int] = (),
                      uid: int = -1) -> tuple[int, dict]:
        """A test machine's network: (fd, session). The fd is a connected
        socket for QEMU's `-netdev stream,addr.type=fd`; the caller owns
        it. `uid` other than -1 is for root only."""
        params = GLib.Variant("(iqaq)", (int(uid), int(ssh_port), [int(p) for p in host_ports]))
        result, fds = self._conn.call_with_unix_fd_list_sync(
            BUS_NAME, OBJECT_PATH, "org.kosherlinux.Daemon1.System", "StartTestVm",
            params, GLib.VariantType("(hs)"), Gio.DBusCallFlags.NONE, GLib.MAXINT, None, None)
        index, session = result.unpack()
        return fds.get(index), json.loads(session)

    def stop_test_vm(self, session_id: str) -> None:
        self._call("System", "StopTestVm", "(s)", session_id)

    def test_vm_status(self) -> dict:
        """{"allowed", "available", "sessions"} for the calling account."""
        return json.loads(self._call("System", "TestVmStatus")[0])

    def set_build_sources(self, hosts: list[str], guardian_password: str = "") -> None:
        """The hosts added to where a Nix build may download from; the
        built-in ones always apply."""
        self._call("Profiles", "SetBuildSources", "(ass)", list(hosts), guardian_password)

    def set_boot_menu_password(self, password: str, guardian_password: str = "") -> None:
        """Password-protect the boot menu (or change the password)."""
        self._call("Profiles", "SetBootMenuPassword", "(ss)", password, guardian_password)

    def boot_menu_protected(self) -> bool:
        return self._call("Profiles", "BootMenuProtected")[0]

    def set_network_access(self, uid: int, video_calls: bool, extra_ports: list[int],
                           guardian_password: str = "") -> None:
        """Beyond the web: whether UDP to high ports (video calls) is allowed,
        and which extra TCP ports the account may open directly."""
        self._call("Profiles", "SetNetworkAccess", "(ibss)", uid, bool(video_calls),
                   json.dumps([int(p) for p in extra_ports]), guardian_password)

    def set_lan_hosts(self, uid: int, hosts: list[str], guardian_password: str = "") -> None:
        self._call("Profiles", "SetLanHosts", "(iass)", uid, list(hosts), guardian_password)

    def set_ssh(self, uid: int, anywhere: bool, hosts: list[str],
                guardian_password: str = "") -> None:
        """SSH to other machines (#257): the listed ones (names, addresses,
        ranges, `tailnet`), or anywhere."""
        self._call("Profiles", "SetSsh", "(ibss)", uid, bool(anywhere),
                   json.dumps([str(h) for h in hosts]), guardian_password)

    def set_time_limits(self, uid: int, settings: dict,
                        guardian_password: str = "") -> None:
        """{"daily_minutes": n, "allowed": [7 day strings]} — see timelimits.py."""
        self._call("Profiles", "SetTimeLimits", "(iss)", uid,
                   json.dumps(settings), guardian_password)

    def time_usage(self) -> dict:
        """Today's time per account, keyed by uid as a string (JSON keys)."""
        return json.loads(self._call("Profiles", "GetTimeUsage")[0])

    def connect_time_signals(self, on_warning) -> int:
        """Subscribe to TimeWarning(uid, minutes_left, reason)."""

        def handler(_conn, _sender, _path, _iface, signal, params):
            if signal == "TimeWarning":
                on_warning(*params.unpack())

        return self._conn.signal_subscribe(
            BUS_NAME, "org.kosherlinux.Daemon1.Profiles", "TimeWarning", OBJECT_PATH,
            None, Gio.DBusSignalFlags.NONE, handler,
        )

    def my_layout(self, timeout_ms: int = GLib.MAXINT) -> str:
        """The calling user's own desktop layout (any active local user)."""
        return self._call("Profiles", "GetMyLayout", timeout_ms=timeout_ms)[0]

    def set_my_layout(self, layout: str) -> None:
        """Choose the calling user's own desktop (any active local user)."""
        self._call("Profiles", "SetMyLayout", "(s)", layout)

    def my_compositor(self) -> str:
        """Which compositor the calling user's advanced desktop runs on."""
        return self._call("Profiles", "GetMyCompositor")[0]

    def set_my_compositor(self, compositor: str) -> None:
        """Choose the compositor for the calling user's advanced desktop."""
        self._call("Profiles", "SetMyCompositor", "(s)", compositor)

    def apply_profile(self, uid: int, profile: str,
                      guardian_password: str = "") -> None:
        self._call("Profiles", "ApplyProfile", "(iss)", uid, profile,
                   guardian_password)

    def list_profiles(self) -> list[dict]:
        return json.loads(self._call("Profiles", "ListProfiles")[0])

    def save_profile(self, uid: int, label: str, description: str = "",
                     guardian_password: str = "") -> str:
        """Save this account's settings as a group (and put it in); returns
        the group's key. Saving an existing name edits that group, and every
        account in it follows."""
        return self._call("Profiles", "SaveProfile", "(isss)", uid, label,
                          description, guardian_password)[0]

    def delete_profile(self, key: str, guardian_password: str = "") -> None:
        self._call("Profiles", "DeleteProfile", "(ss)", key, guardian_password)

    def list_categories(self) -> dict:
        return json.loads(self._call("Profiles", "ListCategories")[0])

    def create_user(self, username: str, full_name: str, mode: str) -> int:
        return self._call("Profiles", "CreateUser", "(sss)", username, full_name, mode)[0]

    def set_guest_config(self, enabled: bool, mode: str, whitelist: list[str],
                         guardian_password: str = "") -> None:
        self._call("Profiles", "SetGuestConfig", "(bsass)",
                   enabled, mode, whitelist, guardian_password)

    def adopt_user(self, username: str, mode: str) -> int:
        return self._call("Profiles", "AdoptUser", "(ss)", username, mode)[0]

    def remove_user(self, uid: int) -> None:
        self._call("Profiles", "RemoveUser", "(i)", uid)

    def reset_password(self, uid: int) -> None:
        """Let this account choose a new password at its next sign-in."""
        self._call("Profiles", "ResetPassword", "(i)", uid)

    # Apps
    def list_catalog(self) -> dict:
        return json.loads(self._call("Apps", "ListCatalog")[0])

    def list_store_apps(self) -> dict:
        """What the Store shows the calling account: {apps, access, ready}.
        `apps` carry ref, name, summary, categories, icon, kind, approved."""
        return json.loads(self._call("Apps", "ListStoreApps")[0])

    def set_user_app_access(self, uid: int, access: str,
                            guardian_password: str = "") -> None:
        """'approved' for the approved list only, 'store' for the whole
        store minus what is blocked."""
        self._call("Apps", "SetUserAppAccess", "(iss)", uid, access, guardian_password)

    def set_user_blocked_app_kinds(self, uid: int, kinds: list[str],
                                   guardian_password: str = "") -> None:
        self._call("Apps", "SetUserBlockedAppKinds", "(iass)", uid, kinds,
                   guardian_password)

    def set_user_blocked_apps(self, uid: int, refs: list[str],
                              guardian_password: str = "") -> None:
        self._call("Apps", "SetUserBlockedApps", "(iass)", uid, refs, guardian_password)

    def set_user_app_approval(self, uid: int, ref: str, approved: bool,
                              guardian_password: str = "") -> None:
        """Approve an app for one account (Syncthing: appaccess.INDIVIDUAL_APPROVAL)."""
        self._call("Apps", "SetUserAppApproval", "(isbs)", uid, ref, bool(approved),
                   guardian_password)

    def set_syncthing_lan(self, uid: int, enabled: bool, guardian_password: str = "") -> None:
        """Let devices on the home network connect to this account's Syncthing."""
        self._call("Apps", "SetSyncthingLan", "(ibs)", uid, bool(enabled), guardian_password)

    def set_syncthing_enabled(self, enabled: bool, guardian_password: str = "") -> None:
        """Syncthing for the whole computer (#220)."""
        self._call("Apps", "SetSyncthingEnabled", "(bs)", bool(enabled), guardian_password)

    def set_keyd_enabled(self, enabled: bool, guardian_password: str = "") -> None:
        """Key remapping (keyd) for the whole computer (#230)."""
        self._call("Profiles", "SetKeydEnabled", "(bs)", bool(enabled), guardian_password)

    def list_installed(self) -> list[str]:
        return self._call("Apps", "ListInstalled")[0]

    def list_installed_details(self) -> list[dict]:
        return json.loads(self._call("Apps", "ListInstalledDetails")[0])

    def list_my_installed_details(self) -> list[dict]:
        """What is installed as the caller sees it: every Flatpak and the
        caller's own apps, without who installed them. No password."""
        return json.loads(self._call("Apps", "ListMyInstalledDetails")[0])

    def set_user_apps(self, uid: int, refs: list[str]) -> None:
        self._call("Apps", "SetUserApps", "(ias)", uid, refs)

    def install_app(self, ref: str) -> None:
        """Start an install; watch AppProgress/AppFinished for the outcome."""
        self._call("Apps", "InstallApp", "(s)", ref)

    def install_app_for(self, uid: int, ref: str) -> None:
        """An administrator installs an app for an account (a nixpkgs app
        goes into that account's own profile). Same signals as install_app."""
        self._call("Apps", "InstallAppFor", "(is)", uid, ref)

    def remove_app(self, ref: str) -> None:
        self._call("Apps", "RemoveApp", "(s)", ref)

    def set_user_can_install(self, uid: int, can_install: bool) -> None:
        self._call("Apps", "SetUserCanInstall", "(ib)", uid, can_install)

    def search_apps(self, query: str) -> list[dict]:
        return json.loads(self._call("Apps", "SearchApps", "(s)", query)[0])

    def approve_app(self, ref: str, name: str = "", summary: str = "") -> None:
        self._call("Apps", "ApproveApp", "(sss)", ref, name, summary)

    def unapprove_app(self, ref: str) -> None:
        self._call("Apps", "UnapproveApp", "(s)", ref)

    def check_app_updates(self) -> list[dict]:
        """Ask the remote for news, then list what can be updated. Goes to
        the network, so it is what a button asks for, not what a window
        reads when it opens."""
        return json.loads(self._call("Apps", "CheckAppUpdates")[0])

    def list_app_updates(self) -> list[dict]:
        """Installed apps with a newer build available: ref, name, version,
        commit, latest."""
        return json.loads(self._call("Apps", "ListAppUpdates")[0])

    def update_app(self, ref: str) -> None:
        self._call("Apps", "UpdateApp", "(s)", ref)

    def update_all_apps(self) -> int:
        """Queue an update for every app that has one. Returns how many."""
        return self._call("Apps", "UpdateAllApps")[0]

    def list_unused_apps(self) -> list[dict]:
        """Leftover runtimes no installed app needs: ref, name, size."""
        return json.loads(self._call("Apps", "ListUnusedApps")[0])

    def remove_unused_apps(self) -> dict:
        """Queue their removal; watch AppProgress/AppFinished for the ref
        CLEANUP_REF. Returns {"count", "size"} of what was there."""
        return json.loads(self._call("Apps", "RemoveUnusedApps")[0])

    def connect_app_signals(self, on_progress, on_finished) -> int:
        """Subscribe to install progress. Returns a subscription id."""

        def handler(_conn, _sender, _path, _iface, signal, params):
            if signal == "AppProgress":
                on_progress(*params.unpack())
            elif signal == "AppFinished":
                on_finished(*params.unpack())

        return self._conn.signal_subscribe(
            BUS_NAME, "org.kosherlinux.Daemon1.Apps", None, OBJECT_PATH, None,
            Gio.DBusSignalFlags.NONE, handler,
        )

    # System
    def filter_log(self, lines: int = 200) -> str:
        """The filter services' recent journal lines (no root needed)."""
        return self._call("System", "FilterLog", "(i)", int(lines))[0]

    def check_update(self) -> dict:
        """Whether a newer image exists and which version it is: keys
        `available`, `version`, `channel`, `image`, `digest`, `raw`, `ok`."""
        answer = self._call("System", "CheckUpdate")[0]
        try:
            info = json.loads(answer)
        except ValueError:  # an older daemon's plain text
            info = {"available": None, "version": None, "raw": answer}
        return info if isinstance(info, dict) else {"raw": str(answer)}

    def apply_update(self) -> None:
        """Start the update. It runs on in the daemon; progress arrives on
        the signals connect_update_signals subscribes to."""
        self._call("System", "ApplyUpdate")

    def list_channels(self) -> dict:
        """The update channels, which one this machine follows, and what
        each would switch it to: `current`, `default`, `image`, `channels`."""
        return json.loads(self._call("System", "ListChannels")[0])

    def set_channel(self, channel: str, guardian_password: str = "") -> None:
        """Follow another channel from now on. Like apply_update it returns
        at once and reports on the update signals."""
        self._call("System", "SetChannel", "(ss)", channel, guardian_password)

    def disconnect_signals(self, subscription: int) -> None:
        """Drop a subscription from connect_app_signals or
        connect_update_signals, for a page that is going away."""
        self._conn.signal_unsubscribe(subscription)

    def connect_update_signals(self, on_progress, on_finished) -> int:
        """Subscribe to update progress: on_progress(percent, status) as it
        runs (percent -1 when bootc cannot say), on_finished(ok, error)
        once. Returns a subscription id."""

        def handler(_conn, _sender, _path, _iface, signal, params):
            if signal == "UpdateProgress":
                on_progress(*params.unpack())
            elif signal == "UpdateFinished":
                on_finished(*params.unpack())

        return self._conn.signal_subscribe(
            BUS_NAME, "org.kosherlinux.Daemon1.System", None, OBJECT_PATH, None,
            Gio.DBusSignalFlags.NONE, handler,
        )

    def deployment_status(self) -> dict:
        """Which image is booted, and what a rollback would return to."""
        return json.loads(self._call("System", "DeploymentStatus")[0])

    def system_health(self) -> dict:
        """The failed system services and their last log lines."""
        return json.loads(self._call("System", "SystemHealth")[0])

    def rollback(self, guardian_password: str = "") -> None:
        self._call("System", "Rollback", "(s)", guardian_password)

    def try_image(self, what: str, guardian_password: str = "") -> None:
        """Run a build that is on no channel — a pull request number, or a
        tag — keeping the deployment the machine came from. Returns at
        once and reports on the update signals, like set_channel."""
        self._call("System", "TryImage", "(ss)", what, guardian_password)

    def return_to_kept(self) -> None:
        """Back to the deployment kept by try_image, at the next restart."""
        self._call("System", "ReturnToKept")

    def reboot(self) -> None:
        """Restart the computer (after an update is staged)."""
        self._call("System", "Reboot")

    # Automatic updates (#19)
    def set_auto_updates(self, schedule: str, notify: bool) -> None:
        """off, daily, weekly, biweekly or monthly, and the notice switch."""
        self._call("System", "SetAutoUpdates", "(sb)", schedule, bool(notify))

    def auto_update_status(self) -> dict:
        """`schedule`, `notify`, `last_success`, `last_attempt`,
        `last_error`, `next_due`, `pending`."""
        return json.loads(self._call("System", "AutoUpdateStatus")[0])

    def run_auto_update(self, now: bool = False) -> dict:
        """One automatic run (the timer's); `now` skips "not due yet"."""
        return json.loads(self._call("System", "RunAutoUpdate", "(b)", bool(now))[0])

    def set_auto_app_updates(self, schedule: str, mode: str) -> None:
        self._call("System", "SetAutoAppUpdates", "(ss)", schedule, mode)

    def auto_app_update_status(self) -> dict:
        return json.loads(self._call("System", "AutoAppUpdateStatus")[0])

    def run_auto_app_update(self, now: bool = False) -> dict:
        return json.loads(self._call("System", "RunAutoAppUpdate", "(b)", bool(now))[0])

    def pending_app_updates(self) -> dict:
        return json.loads(self._call("System", "PendingAppUpdates")[0])

    def pending_update(self) -> dict:
        """The update waiting for a restart, {} when none. Any account."""
        return json.loads(self._call("System", "PendingUpdate")[0])

    def connect_update_ready(self, on_ready) -> int:
        """Subscribe to UpdateReady(version, digest, announce); an empty
        digest means nothing waits for a restart any more."""

        def handler(_conn, _sender, _path, _iface, signal, params):
            if signal == "UpdateReady":
                on_ready(*params.unpack())

        return self._conn.signal_subscribe(
            BUS_NAME, "org.kosherlinux.Daemon1.System", "UpdateReady", OBJECT_PATH,
            None, Gio.DBusSignalFlags.NONE, handler,
        )

    # Network
    def wifi_sign_in(self) -> str:
        """The address of the Wi-Fi's sign-in page, or "". Has kosherd look
        again, so a page found a moment later arrives as the signal."""
        return self._call("Network", "WifiSignIn")[0]

    def connect_wifi_sign_in(self, on_change) -> int:
        """Subscribe to WifiSignInChanged(url); "" means it is over."""

        def handler(_conn, _sender, _path, _iface, _signal, params):
            on_change(*params.unpack())

        return self._conn.signal_subscribe(
            BUS_NAME, "org.kosherlinux.Daemon1.Network", "WifiSignInChanged", OBJECT_PATH,
            None, Gio.DBusSignalFlags.NONE, handler,
        )

    def set_captive_mode(self, uid: int, minutes: int) -> None:
        self._call("Network", "SetCaptiveMode", "(ii)", uid, minutes)

    # Tailscale (#30): machine-wide, the administrator's alone.
    def tailscale_status(self) -> dict:
        return json.loads(self._call("Network", "TailscaleStatus")[0])

    def tailscale_sign_in(self, guardian_password: str = "") -> str:
        """Start signing in; the address to open, or "" if none was needed."""
        return self._call("Network", "TailscaleSignIn", "(s)", guardian_password)[0]

    def tailscale_sign_out(self) -> None:
        self._call("Network", "TailscaleSignOut")

    def set_tailscale_enabled(self, enabled: bool, guardian_password: str = "") -> None:
        """Run Tailscale on this computer, or stop it (#220)."""
        self._call("Network", "SetTailscaleEnabled", "(bs)", bool(enabled), guardian_password)

    # Guardian
    def guardian_enabled(self) -> bool:
        return self._call("Guardian", "IsEnabled")[0]

    def set_guardian_password(self, old: str, new: str) -> None:
        self._call("Guardian", "SetGuardianPassword", "(ss)", old, new)

    def set_guardian_accounts(self, guarded: int, guardian: int, two_way: bool,
                              passwords: dict[int, str]) -> None:
        """Make `guardian` approve `guarded`'s changes, and the other way
        round when two_way. `passwords`: the login password of each of the
        two who is not the caller."""
        self._call("Guardian", "SetGuardianAccounts", "(iibs)", guarded, guardian, two_way,
                   json.dumps({str(k): v for k, v in passwords.items()}))

    def disable_guardian(self, guardian_password: str = "") -> None:
        self._call("Guardian", "DisableGuardian", "(s)", guardian_password)

    # Portal
    def enrol(self, portal_url: str, code: str, guardian_password: str = "") -> str:
        return self._call("Portal", "Enrol", "(sss)",
                          portal_url, code, guardian_password)[0]

    def unenrol(self, guardian_password: str = "") -> None:
        self._call("Portal", "Unenrol", "(s)", guardian_password)

    def sync_now(self) -> bool:
        return self._call("Portal", "SyncNow")[0]

    def portal_status(self) -> dict:
        return json.loads(self._call("Portal", "PortalStatus")[0])
