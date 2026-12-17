"""kosherctl — CLI for kosherd (admin/support/dev).

Online commands talk to the daemon over D-Bus (polkit will prompt).
Offline commands (validate / render-nft / render-dnsmasq) run the pure policy
engine locally — the fast dev loop for enforcement changes.
"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import json
import re
import sys
from pathlib import Path

from . import dns, nft, policy as policy_mod

log = logging.getLogger(__name__)


_shared_client = None


def _client():
    """The one daemon client for this command.

    An ordinary unlock covers multiple calls on this connection. Each
    protected change still requires a separate system confirmation.
    """
    global _shared_client
    if _shared_client is None:
        from .client import DaemonClient  # Gio import deferred: offline cmds need no GObject

        _shared_client = DaemonClient(unlock_first=os.geteuid() != 0)
    return _shared_client


def _approver_prompt(approver: dict) -> str:
    who = approver.get("username")
    return f"{who}'s password, to approve this: " if who else "Guardian password: "


def _interactive_password(prompt: str) -> str:
    """Fail closed if getpass would fall back to reading an echoed pipe."""
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except (getpass.GetPassWarning, EOFError) as exc:
            raise policy_mod.PolicyError("Guardian approval requires an interactive terminal") from exc


def _guardian_pw(args, *, fresh: bool = False) -> str:
    """Verify approvers on this command's connection before sending a change."""
    c = _client()
    if not c.guardian_enabled():
        return ""
    needed = c.guardian_needed()
    waiting = needed["everyone"] if fresh else needed["approvers"]
    for approver in waiting:
        c.approve(approver["uid"], _interactive_password(_approver_prompt(approver)))
    return ""


def cmd_log(args) -> int:
    """The filter's recent journal, filtered by a pattern if given: what a
    person is asked for when a block does not happen, on a machine with
    no root to run journalctl."""
    import re

    text = _client().filter_log(args.lines)
    pattern = re.compile(args.grep, re.I) if args.grep else None
    shown = 0
    for line in text.splitlines():
        if pattern is None or pattern.search(line):
            print(line)
            shown += 1
    if pattern is not None and not shown:
        print(f"(nothing matching {args.grep!r} in the last {args.lines} lines)")
    return 0


def cmd_disk_tpm(args) -> int:
    c = _client()
    status = c.disk_unlock_status()
    print(status["message"])
    if args.action == "enroll":
        if not status["available"]:
            return 1
        console = _Console()
        if not console.secret_terminal():
            print("TPM enrollment needs a direct terminal for the disk password.", file=sys.stderr)
            return 1
        _guardian_pw(args)
        c.enroll_disk_tpm(console.ask_secret("Disk password or saved recovery key: "))
        print("Automatic unlock enrolled for this boot. Keep your recovery key.")
    return 0


def _guardian_word(policy: dict) -> str:
    guardian = policy["guardian"]
    if not guardian["enabled"]:
        return "off"
    guards = guardian.get("guards", [])
    if not guards:
        return "password"
    names = {u["uid"]: u["username"] for u in policy.get("users", [])}

    def name(uid):
        return names.get(uid, f"uid {uid}")

    if len(guards) == 2:
        return f"{name(guards[0]['guarded'])} and {name(guards[0]['guardian'])} approve each other"
    return f"{name(guards[0]['guardian'])} approves {name(guards[0]['guarded'])}"


def cmd_status(args) -> int:
    pol = _client().get_policy()
    print(f"policy revision {pol['revision']} (source: {pol['source']}, "
          f"guardian: {_guardian_word(pol)})")
    for u in pol["users"]:
        extra = f" whitelist={len(u.get('whitelist', []))} domains" if u["mode"] == "whitelist" else ""
        print(f"  {u['username']} (uid {u['uid']}): {u['mode']}{extra}")
    try:
        status = _client().filter_status()
    except Exception:  # noqa: BLE001 - status must not break the listing
        status = {}
    if status.get("pictures") == "too_slow":
        print(f"  ! pictures are hidden, not checked: "
              f"{status.get('detect_ms')} ms each on this computer",
              file=sys.stderr)
    elif status.get("pictures") == "no_model":
        print("  ! pictures are hidden, not checked: no model installed",
              file=sys.stderr)
    for service in status.get("degraded", []):
        print(f"  ! {service} should be running and is not", file=sys.stderr)
    for problem in status.get("problems", []):
        print(f"  ! {problem}", file=sys.stderr)

    guest = pol.get("guest", {"enabled": False})
    if guest["enabled"]:
        print(f"  guest: enabled, mode {guest.get('mode', 'whitelist')}")
    else:
        print("  guest: disabled")
    return 0


def cmd_lists(args) -> int:
    """What the filter is actually holding, as opposed to what it ships."""
    status = _client().filter_status()
    portal = status.get("lists_version", 0)
    print(f"portal list updates: {'v' + str(portal) if portal else 'none yet'}")
    for entry in status.get("lists", []):
        mark = " " if entry["ok"] else "!"
        source = entry["source"] or "not found"
        print(f" {mark} {entry['name']:<18} {entry['entries']:>9,} entries"
              f"   {source}")
    return 0


# What each editable list is called to a person, and what an entry means.
EDITABLE = {
    "words": ("wordlist.json", "bad language, cleaned up on the page"),
    "searches": ("search-blocklist.json", "searches that will not run"),
    "content": ("content-terms.json", "words a page is judged by"),
}


def cmd_words(args) -> int:
    """Add or remove a handful of entries from one of the shipped lists."""
    if args.list_name not in EDITABLE:
        print(f"choose one of: {', '.join(EDITABLE)}", file=sys.stderr)
        return 1
    name, what = EDITABLE[args.list_name]
    c = _client()
    edits = c.get_list_edits(name)

    if args.action == "show":
        print(f"{args.list_name}: {what}")
        print(f"  {edits['shipped']} entries ship with POM OS")
        added = edits["add"]
        if added:
            print(f"  added here: {json.dumps(added)}")
        if edits["remove"]:
            print(f"  removed here: {', '.join(edits['remove'])}")
        if not added and not edits["remove"]:
            print("  no local changes")
        return 0

    add, remove = edits["add"], list(edits["remove"])
    if args.action == "add":
        if name == "wordlist.json":
            if not args.replacement:
                print("a word needs what to replace it with, e.g.\n"
                      "  kosherctl words add words blast --replacement bother",
                      file=sys.stderr)
                return 1
            add = {**add, args.term: args.replacement}
        elif name == "search-blocklist.json":
            add = sorted({*(add or []), args.term}) if isinstance(add, list) \
                else sorted({args.term})
        else:
            level = args.level or "immodest"
            weight = str(args.weight or 12)
            add = dict(add)
            add.setdefault(level, {}).setdefault(weight, [])
            if args.term not in add[level][weight]:
                add[level][weight].append(args.term)
        remove = [t for t in remove if t != args.term]
    elif args.action == "remove":
        if args.term not in remove:
            remove.append(args.term)
        if isinstance(add, dict) and name == "wordlist.json":
            add = {k: v for k, v in add.items() if k != args.term}
        elif isinstance(add, list):
            add = [t for t in add if t != args.term]

    c.edit_list(name, add, remove, _guardian_pw(args))
    print(f"{args.list_name}: saved")
    return 0


def cmd_get_policy(args) -> int:
    print(json.dumps(_client().get_policy(), indent=2))
    return 0


def cmd_set_mode(args) -> int:
    _client().set_filter_mode(args.uid, args.mode, _guardian_pw(args))
    print(f"uid {args.uid} -> {args.mode}")
    return 0


def cmd_developer_tools(args) -> int:
    """kosherctl developer-tools UID on|off"""
    on = args.state == "on"
    _client().set_developer_tools(args.uid, on, _guardian_pw(args))
    print(f"uid {args.uid}: developer tools {'on' if on else 'off'}")
    return 0


def cmd_test_vms(args) -> int:
    """kosherctl test-vms UID on|off

    May the account run POM OS test machines with a network of their
    own (#307)? Needs developer tools on.
    """
    on = args.state == "on"
    _client().set_test_vms(args.uid, on, _guardian_pw(args))
    print(f"uid {args.uid}: test machines with their own network {'on' if on else 'off'}")
    return 0


NETFD = "{netfd}"


def cmd_test_vm(args) -> int:
    """kosherctl test-vm status|run|stop

    status: may this account give a test machine its own network, and
    which are running. With --quiet, only the exit status: 0 when it may.

    run [--ssh-port N] [--host-port P]... -- COMMAND...: start one and run
    COMMAND (QEMU) with the network's socket. Every {netfd} in COMMAND
    becomes the socket's descriptor number:

        kosherctl test-vm run --ssh-port 2222 -- qemu-system-x86_64 ... \\
            -netdev stream,id=n0,server=off,addr.type=fd,addr.str={netfd}

    The machine's SSH is on 127.0.0.1:N, for this account only; the guest
    reaches each host port P at 10.0.2.2. The network ends with COMMAND.

    stop ID: end one.
    """
    c = _client()
    if args.action == "status":
        try:
            status = c.test_vm_status()
        except Exception:  # noqa: BLE001 - a quiet answer is only an exit status
            if args.quiet:
                return 1
            raise
        usable = status.get("allowed") and status.get("available")
        if args.quiet:
            return 0 if usable else 1
        if not status.get("available"):
            print("This POM OS cannot give test machines their own network.")
        elif not status.get("allowed"):
            print("Not turned on for this account. An administrator can turn on "
                  "\"Test POM OS in virtual machines\" under Developer tools.")
        else:
            print("Test machines can have their own network on this account.")
        for s in status.get("sessions", []):
            ports = ", ".join(str(p) for p in s["host_ports"]) or "none"
            print(f"  {s['id']}  ssh 127.0.0.1:{s['ssh_port']}  host ports: {ports}")
        return 0 if usable else 1
    if args.action == "stop":
        if not args.command:
            print("say which: kosherctl test-vm stop ID", file=sys.stderr)
            return 2
        c.stop_test_vm(args.command[0])
        print(f"stopped {args.command[0]}")
        return 0
    # run
    command = list(args.command)
    if not command:
        print("say what to run: kosherctl test-vm run --ssh-port N -- qemu-system-x86_64 ...",
              file=sys.stderr)
        return 2
    if not any(NETFD in a for a in command):
        print(f"put {NETFD} where QEMU takes the socket: "
              f"-netdev stream,id=n0,server=off,addr.type=fd,addr.str={NETFD}", file=sys.stderr)
        return 2
    fd, session = c.start_test_vm(args.ssh_port, args.host_port or [], uid=args.for_uid)
    os.set_inheritable(fd, True)
    command = [a.replace(NETFD, str(fd)) for a in command]
    env = dict(os.environ, KOSHER_TEST_VM_SESSION=session["id"])
    sys.stdout.flush()
    try:
        os.execvpe(command[0], command, env)
    except OSError as e:
        print(f"could not run {command[0]}: {e}", file=sys.stderr)
        try:
            c.stop_test_vm(session["id"])
        except Exception:  # noqa: BLE001 - closing the socket ends it anyway
            pass
        return 127


def cmd_ssh_in(args) -> int:
    """kosherctl ssh-in UID on|off

    May the account be signed in to from another machine over SSH? Keys
    only: the account adds its public key to ~/.ssh/authorized_keys.
    Needs developer tools on.
    """
    on = args.state == "on"
    _client().set_ssh_in(args.uid, on, _guardian_pw(args))
    print(f"uid {args.uid}: sign in over SSH {'on' if on else 'off'}")
    if on:
        print("Add the key to ~/.ssh/authorized_keys in that account; passwords are refused.")
    return 0


def cmd_build_sources(args) -> int:
    """kosherctl build-sources [list | add HOST... | remove HOST...]

    Where a Nix build may download from while an account with developer
    tools on is on approved sites only (#199): the built-in hosts and the
    ones an administrator added. Otherwise a build gets the strictest
    developer account's filter, and this list does not apply.
    """
    from . import buildsources

    c = _client()
    extra = list((c.get_policy().get("developer") or {}).get("build_sources_extra", []))
    if args.action == "list":
        print("Used only while an account with developer tools on is on approved sites only.")
        print("Built in:")
        for host in buildsources.DEFAULT_BUILD_SOURCES:
            print(f"  {host}")
        print("Added:" if extra else "Added: none")
        for host in extra:
            print(f"  {host}")
        return 0
    if not args.hosts:
        print(f"name at least one host to {args.action}", file=sys.stderr)
        return 2
    try:
        hosts = [buildsources.normalize(h) for h in args.hosts]
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    if args.action == "add":
        wanted = list(dict.fromkeys([*extra, *hosts]))
    else:
        builtin = [h for h in hosts if h in buildsources.DEFAULT_BUILD_SOURCES]
        if builtin:
            print(f"{', '.join(builtin)} is built in and cannot be removed",
                  file=sys.stderr)
            return 2
        wanted = [h for h in extra if h not in hosts]
    c.set_build_sources(wanted, _guardian_pw(args))
    print("Nix builds may also download from: " + (", ".join(wanted) or "nothing else"))
    return 0


def cmd_lan_sites(args) -> int:
    client = _client()
    if args.hosts:
        hosts = [] if args.hosts == ["none"] else args.hosts
        client.set_lan_hosts(args.uid, hosts, _guardian_pw(args))
        print("Home network websites: " + (", ".join(hosts) or "none"))
        return 0
    policy = client.get_policy()
    accounts = [*policy.get("users", []), policy.get("guest", {})]
    user = next((u for u in accounts if u.get("uid") == args.uid), None)
    if user is None:
        print(f"uid {args.uid} is not managed", file=sys.stderr)
        return 1
    print("Home network websites: " + (", ".join(user.get("lan_hosts", [])) or "none"))
    return 0


def cmd_network(args) -> int:
    """kosherctl network UID [--video-calls on|off] [--extra-ports 22,2222|none]"""
    c = _client()
    user = next((u for u in c.get_policy().get("users", []) if u.get("uid") == args.uid), None)
    if user is None:
        print(f"uid {args.uid} is not managed", file=sys.stderr)
        return 1
    video = user.get("video_calls", True)
    ports = list(user.get("extra_ports", []))
    if args.video_calls:
        video = args.video_calls == "on"
    if args.extra_ports is not None:
        ports = [] if args.extra_ports.strip().lower() in ("", "none") else \
            [int(p) for p in args.extra_ports.split(",") if p.strip()]
    if not args.video_calls and args.extra_ports is None:
        print(f"uid {args.uid}: video calls {'on' if video else 'off'}; extra ports: "
              + (", ".join(map(str, ports)) or "none"))
        return 0
    c.set_network_access(args.uid, video, ports, _guardian_pw(args))
    print(f"uid {args.uid}: video calls {'on' if video else 'off'}; extra ports: "
          + (", ".join(map(str, ports)) or "none"))
    return 0


def cmd_ssh(args) -> int:
    """kosherctl ssh UID [--hosts nas.example.org,git.example.org:222,10.0.0.5,tailnet|none]
    [--anywhere on|off]"""
    c = _client()
    user = next((u for u in c.get_policy().get("users", []) if u.get("uid") == args.uid), None)
    if user is None:
        print(f"uid {args.uid} is not managed", file=sys.stderr)
        return 1
    hosts = list(user.get("ssh_hosts", []))
    anywhere = bool(user.get("ssh_anywhere", False))
    if args.hosts is not None:
        hosts = [] if args.hosts.strip().lower() in ("", "none") else \
            [h.strip() for h in args.hosts.split(",") if h.strip()]
    if args.anywhere:
        anywhere = args.anywhere == "on"
    if args.hosts is not None or args.anywhere:
        c.set_ssh(args.uid, anywhere, hosts, _guardian_pw(args))
    where = "anywhere" if anywhere else (", ".join(hosts) if hosts else "no other machine")
    print(f"uid {args.uid}: ssh to {where}")
    return 0


def cmd_set_whitelist(args) -> int:
    _client().set_whitelist(args.uid, args.domains, _guardian_pw(args))
    print(f"uid {args.uid}: {len(args.domains)} domains")
    return 0


def cmd_create_user(args) -> int:
    _guardian_pw(args)
    uid = _client().create_user(args.username, args.full_name or args.username, args.mode)
    print(f"created {args.username} (uid {uid}, mode {args.mode})")
    return 0


def cmd_guest(args) -> int:
    enabled = args.action == "enable"
    _client().set_guest_config(enabled, args.mode, args.domains, _guardian_pw(args))
    print(f"guest account {'enabled' if enabled else 'disabled'}"
          + (f" (mode {args.mode})" if enabled else ""))
    return 0


def cmd_adopt(args) -> int:
    _guardian_pw(args)
    uid = _client().adopt_user(args.username, args.mode)
    print(f"adopted {args.username} (uid {uid}, mode {args.mode})")
    return 0


def cmd_rules(args) -> int:
    c = _client()
    if args.action == "list":
        user = next((u for u in c.get_policy()["users"] if u["uid"] == args.uid), None)
        if user is None:
            print(f"uid {args.uid} is not managed", file=sys.stderr)
            return 1
        rules = user.get("rules", [])
        print(f"{len(rules)} rule(s) for {user['username']} (mode: {user['mode']})")
        for i, r in enumerate(rules, 1):
            print(f"  {i}. {r['action']:8} {r['pattern']}")
        if rules and user["mode"] != "filtered":
            print("  note: rules only apply in filtered mode", file=sys.stderr)
        return 0

    user = next((u for u in c.get_policy()["users"] if u["uid"] == args.uid), None)
    rules = list(user.get("rules", [])) if user else []
    if args.action in ("allow", "block", "bypass", "pictures"):
        rules.append({"action": args.action, "pattern": args.pattern})
    elif args.action == "remove":
        index = int(args.pattern) - 1
        if not 0 <= index < len(rules):
            print(f"no rule {args.pattern}", file=sys.stderr)
            return 1
        rules.pop(index)
    elif args.action == "clear":
        rules = []
    c.set_url_rules(args.uid, rules, _guardian_pw(args))
    print(f"{len(rules)} rule(s) now set for uid {args.uid}")
    return 0


def cmd_admin(args) -> int:
    """Make an account an administrator, or stop it being one."""
    _client().set_user_admin(args.uid, args.action == "grant",
                             _guardian_pw(args))
    print(f"uid {args.uid} is "
          + ("now an administrator" if args.action == "grant"
             else "no longer an administrator"))
    return 0


def cmd_profile(args) -> int:
    c = _client()
    if args.action == "list":
        listed = c.list_profiles()
        if not listed:
            print("  no groups yet: `kosherctl group save <uid> <name>` makes one "
                  "from an account's settings")
        for p in listed:
            print(f"  {p['key']:<24} {p['label']}")
            if p.get("description"):
                print(f"                           {p['description']}")
        return 0
    if args.action == "delete":
        key = args.profile or args.uid  # `group delete custom-x`
        c.delete_profile(key, _guardian_pw(args))
        print(f"deleted group {key}; its members keep their settings")
        return 0
    try:
        uid = int(args.uid)
    except ValueError:
        print(f"error: {args.uid!r} is not a uid", file=sys.stderr)
        return 2
    if args.action == "save":
        key = c.save_profile(uid, args.profile, "", _guardian_pw(args))
        print(f"saved uid {uid}'s settings as group {key}; every account in it follows")
        return 0
    key = "" if args.profile in ("", "none") else args.profile
    c.apply_profile(uid, key, _guardian_pw(args))
    print(f"uid {uid} put in group {key}" if key else f"uid {uid} taken out of its group")
    return 0


def cmd_site_lists(args) -> int:
    """The ready-made approved-site lists, and which an account uses."""
    c = _client()
    bundles = c.list_whitelist_bundles()
    if args.action == "show" and not args.username:
        for bundle in bundles:
            print(f"  {bundle['key']:<16} {bundle['label']}  ({bundle['domains']} sites)")
            print(f"    {bundle['description']}")
        return 0
    policy = c.get_policy()
    user = next((u for u in policy["users"] if u["username"] == args.username), None)
    if user is None:
        print(f"no managed account called {args.username!r}", file=sys.stderr)
        return 1
    if args.action == "show":
        on = set(user.get("whitelist_bundles") or [])
        for bundle in bundles:
            print(f"  [{'x' if bundle['key'] in on else ' '}] {bundle['key']:<16} "
                  f"{bundle['label']}")
        return 0
    c.set_whitelist_bundles(user["uid"], args.bundles, _guardian_pw(args))
    print(f"{args.username}: {', '.join(args.bundles) or 'no ready-made lists'}")
    return 0


def cmd_activity(args) -> int:
    """The filter's diary: blocks, hidden pictures, refused searches, and
    settings changes, each with who and why."""
    import time

    from . import activity as activity_mod

    c = _client()
    if args.days <= 1:
        since = activity_mod.day_start()
    else:
        since = int(time.time()) - args.days * 86400
    uid = -1
    if args.user:
        uid = next((u["uid"] for u in c.get_policy()["users"]
                    if u["username"] == args.user), None)
        if uid is None:
            print(f"no managed account called {args.user!r}", file=sys.stderr)
            return 1
    found = c.list_activity(since, uid)
    if not found:
        print("nothing recorded")
        return 0
    for e in found:
        when = time.strftime("%a %H:%M", time.localtime(e["t"]))
        who = e.get("username", "?")
        kind = e["kind"]
        if kind == "change":
            what = f"{e.get('by_username', '?')} changed {who}: {e.get('method')}"
            if e.get("guardian"):
                what += "  (guardian)"
        elif kind == "block":
            what = f"{who:<12} blocked   {e.get('url', '')}  [{e.get('why', '')}]"
        elif kind == "pictures":
            what = f"{who:<12} pictures  {e.get('url', '')}"
        elif kind == "video":
            what = f"{who:<12} video     {e.get('url', '')}"
        else:
            what = f"{who:<12} search    {e.get('text', '')!r}  [{e.get('why', '')}]"
        print(f"  {when}  {what}")
    return 0


def cmd_requests(args) -> int:
    c = _client()
    waiting = c.list_requests()
    if args.action == "list":
        if not waiting:
            print("nothing waiting")
            return 0
        for r in waiting:
            note = f"  ({r['note']})" if r.get("note") else ""
            print(f"  {r['id'][:8]}  {r['username']:<12} {r['url']}{note}")
        return 0

    match = [r for r in waiting if r["id"].startswith(args.request_id)]
    if len(match) != 1:
        print(f"{len(match)} requests match {args.request_id!r}", file=sys.stderr)
        return 1
    if args.action == "allow":
        c.approve_request(match[0]["id"], args.whole_site, _guardian_pw(args))
        print(f"allowed for {match[0]['username']}")
    else:
        c.dismiss_request(match[0]["id"])
        print("dismissed")
    return 0


def cmd_media(args) -> int:
    c = _client()
    c.set_media_level(args.uid, args.level, _guardian_pw(args))
    print(f"uid {args.uid}: pictures -> {args.level}")
    return 0


def cmd_apps(args) -> int:
    """What the Store offers an account, and what is blocked from it."""
    from kosherd import appaccess, appkinds

    c = _client()
    if args.action == "install":
        # For an account: a nixpkgs app lands in that account's own
        # profile, which is why "for" exists. Queued; the outcome is on
        # the AppProgress/AppFinished signals, as in the Store.
        if len(args.values) != 1:
            print("usage: kosherctl apps install <uid> <app>", file=sys.stderr)
            return 2
        c.install_app_for(args.uid, args.values[0])
        print(f"queued {args.values[0]} for uid {args.uid}")
        return 0
    if args.action == "kinds":
        for key in appkinds.KIND_KEYS:
            print(f"  {key:<10} {appkinds.label(key)}")
        return 0

    user = next((u for u in c.get_policy()["users"] if u["uid"] == args.uid), None)
    if user is None:
        print(f"uid {args.uid} is not managed", file=sys.stderr)
        return 1
    access_key = user.get("app_access") or ("store" if user.get("admin") else "approved")
    kinds = list(user.get("blocked_app_kinds", []))
    blocked = list(user.get("blocked_apps", []))

    if args.action == "show":
        print(f"{user['username']}: {appaccess.APP_ACCESS_LABELS[access_key]}")
        print("  blocked kinds: " + (", ".join(kinds) if kinds else "none"))
        print("  blocked apps:  " + (", ".join(blocked) if blocked else "none"))
        print("  can install:   " + ("yes" if user.get("can_install_apps", True) else "no"))
        approved = list(user.get("approved_apps", []))
        print("  allowed here:  " + (", ".join(approved) if approved else "none"))
        print("  Syncthing from this network: "
              + ("on" if user.get("syncthing_lan") else "off"))
        return 0
    if args.action in ("approve", "unapprove"):
        # Per account, for the apps that need it (Syncthing, #213).
        if len(args.values) != 1:
            print(f"usage: kosherctl apps {args.action} <uid> <app>", file=sys.stderr)
            return 2
        ref = args.values[0]
        if ref not in appaccess.INDIVIDUAL_APPROVAL:
            print(f"{ref} is approved for the whole computer, not per account "
                  "(the admin app's approved list)", file=sys.stderr)
            return 2
        c.set_user_app_approval(args.uid, ref, args.action == "approve", _guardian_pw(args))
        print(f"{user['username']}: {ref} "
              + ("allowed" if args.action == "approve" else "no longer allowed"))
        return 0
    if args.action == "syncthing-lan":
        if args.values[:1] not in (["on"], ["off"]):
            print("usage: kosherctl apps syncthing-lan <uid> on|off", file=sys.stderr)
            return 2
        on = args.values[0] == "on"
        c.set_syncthing_lan(args.uid, on, _guardian_pw(args))
        print(f"{user['username']}: devices on this network "
              + ("may connect to Syncthing directly" if on else "may not connect to Syncthing"))
        return 0
    if args.action == "access":
        if args.values[:1] not in (["approved"], ["store"]):
            print("usage: kosherctl apps access <uid> approved|store", file=sys.stderr)
            return 2
        c.set_user_app_access(args.uid, args.values[0], _guardian_pw(args))
        print(f"{user['username']}: {appaccess.APP_ACCESS_LABELS[args.values[0]]}")
        return 0
    if args.action in ("block-kind", "unblock-kind"):
        bad = [k for k in args.values if not appkinds.is_kind(k)]
        if bad:
            print(f"unknown kind: {', '.join(bad)} (see 'kosherctl apps kinds')",
                  file=sys.stderr)
            return 2
        kinds = (sorted(set(kinds) | set(args.values)) if args.action == "block-kind"
                 else [k for k in kinds if k not in args.values])
        c.set_user_blocked_app_kinds(args.uid, kinds, _guardian_pw(args))
        print(f"{user['username']} blocks kinds: " + (", ".join(kinds) if kinds else "none"))
        return 0
    if args.action in ("block", "unblock"):
        blocked = (sorted(set(blocked) | set(args.values)) if args.action == "block"
                   else [r for r in blocked if r not in args.values])
        c.set_user_blocked_apps(args.uid, blocked, _guardian_pw(args))
        print(f"{user['username']} blocks apps: " + (", ".join(blocked) if blocked else "none"))
        return 0
    return 2


def _size_words(size: int) -> str:
    """'412 MB', or '-' when the daemon does not know (a nixpkgs app)."""
    if not size:
        return "-"
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.1f} GB"
    return f"{max(1, round(size / 1024 ** 2))} MB"


def cmd_store(args) -> int:
    """What is installed from the Store, what has an update, and updating.

    The Store window has had these for a while; over ssh, in a VM suite
    or on a support call, "what is installed and is it current" needs an
    answer from a shell too. Nothing new in the daemon: every method here
    is the one the Store calls.
    """
    c = _client()
    if args.action == "installed":
        try:
            details = c.list_installed_details()
        except Exception:  # noqa: BLE001 - an older daemon has only the refs
            details = [{"ref": r, "name": r} for r in c.list_installed()]
        if not details:
            print("nothing is installed from the Store")
            return 0
        for app in sorted(details, key=lambda a: (a.get("name") or a["ref"]).lower()):
            by = app.get("installed_by") or ""
            print(f"  {app['ref']:<42} {(app.get('name') or ''):<26} "
                  f"{_size_words(app.get('size', 0)):>8}  {by}")
        print(f"{len(details)} installed")
        return 0
    if args.action == "updates":
        found = c.check_app_updates() if args.check else c.list_app_updates()
        if not found:
            print("everything installed from the Store is up to date"
                  + ("" if args.check else " (as far as this computer knows; --check asks the store)"))
            return 0
        for app in found:
            version = app.get("version") or app.get("commit") or ""
            latest = app.get("latest") or ""
            print(f"  {app['ref']:<42} {(app.get('name') or ''):<26} "
                  f"{version} -> {latest}" if latest else
                  f"  {app['ref']:<42} {(app.get('name') or ''):<26} {version}")
        print(f"{len(found)} with an update; 'kosherctl store update --all' takes them")
        return 0
    if args.action == "clean":
        leftovers = c.list_unused_apps()
        if not leftovers:
            print("nothing to clean up: every installed runtime is in use")
            return 0
        for item in leftovers:
            print(f"  {item['ref']:<56} {_size_words(item.get('size', 0)):>8}")
        summary = c.remove_unused_apps()
        print(f"removing {summary['count']} leftover runtime{'s' if summary['count'] != 1 else ''}"
              f" ({_size_words(summary['size'])}); the Store shows the progress")
        return 0
    if args.action == "update":
        if args.all:
            count = c.update_all_apps()
            print(f"queued {count} update{'s' if count != 1 else ''}"
                  if count else "nothing to update")
        elif not args.apps:
            print("usage: kosherctl store update <app>... | --all", file=sys.stderr)
            return 2
        else:
            for ref in args.apps:
                c.update_app(ref)
                print(f"queued {ref}")
        print("the Store shows the progress; 'kosherctl store updates' says what is left")
        return 0
    return 2


def cmd_layout(args) -> int:
    from .policy import LAYOUT_LABELS

    c = _client()
    c.set_layout(args.uid, args.layout)
    print(f"uid {args.uid}: desktop -> {LAYOUT_LABELS[args.layout]} "
          f"(takes effect at their next sign-in)")
    return 0


def cmd_cover(args) -> int:
    from .policy import COVER_STYLE_LABELS

    c = _client()
    c.set_cover_style(args.uid, args.style)
    print(f"uid {args.uid}: covered pictures -> {COVER_STYLE_LABELS[args.style].lower()}")
    return 0


def cmd_adblock(args) -> int:
    """kosherctl adblock on | off | allowed | allow HOST... | disallow HOST...

    Ads and trackers blocked at the resolvers for every account. `allow`
    names a host the blocker leaves reachable although the tracker lists
    carry it (#265): a checkout's fraud check looks like a tracker, and a
    shop that cannot run it declines the order. The payment-security hosts
    are built in; this is for the next one.
    """
    from . import paymentsecurity

    c = _client()
    if args.action in ("on", "off"):
        on = args.action == "on"
        c.set_adblock(on, _guardian_pw(args))
        print(f"ad and tracker blocking {'on' if on else 'off'} for every account")
        return 0
    extra = list((c.get_policy().get("adblock") or {}).get("allowed", []))
    if args.action == "allowed":
        print("Left reachable by the ad blocker, and by the proxy's category lists:")
        print("Built in (payment and fraud checks a checkout needs):")
        for host in paymentsecurity.PAYMENT_SECURITY_HOSTS:
            print(f"  {host}")
        print("Added:" if extra else "Added: none")
        for host in extra:
            print(f"  {host}")
        return 0
    if not args.hosts:
        print(f"name at least one host to {args.action}", file=sys.stderr)
        return 2
    try:
        hosts = [paymentsecurity.normalize(h) for h in args.hosts]
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    if args.action == "allow":
        wanted = list(dict.fromkeys([*extra, *hosts]))
    else:
        builtin = [h for h in hosts if paymentsecurity.is_builtin(h)]
        if builtin:
            print(f"{', '.join(builtin)} is built in and cannot be removed; "
                  "a URL rule blocks it for one account", file=sys.stderr)
            return 2
        wanted = [h for h in extra if h not in hosts]
    c.set_adblock_allowed(wanted, _guardian_pw(args))
    print("The ad blocker also leaves reachable: " + (", ".join(wanted) or "nothing else"))
    return 0


def cmd_ai_filter(args) -> int:
    _client().set_filter_ai(args.uid, args.setting == "on", _guardian_pw(args))
    print(f"uid {args.uid}: AI answer filtering -> {args.setting}")
    return 0


def cmd_language(args) -> int:
    c = _client()
    c.set_language_filter(args.uid, args.setting, _guardian_pw(args))
    print(f"uid {args.uid}: bad language -> {args.setting}")
    return 0


def cmd_youtube_search(args) -> int:
    """Channels matching a name, with the ID to give allow-channel."""
    found = _client().search_youtube_channels(" ".join(args.query))
    if not found:
        print("no channels found", file=sys.stderr)
        return 1
    for channel in found:
        extra = " · ".join(x for x in (channel.get("handle"), channel.get("subscribers")) if x)
        print(f"  {channel['id']}  {channel['title']}" + (f"  ({extra})" if extra else ""))
    return 0


def cmd_youtube(args) -> int:
    from .policy import YOUTUBE_CATEGORIES

    c = _client()
    if args.action == "categories":
        for code, label in sorted(YOUTUBE_CATEGORIES.items(),
                                  key=lambda kv: kv[1]):
            print(f"  {code:>3}  {label}")
        return 0

    user = next((u for u in c.get_policy()["users"] if u["uid"] == args.uid), None)
    if user is None:
        print(f"uid {args.uid} is not managed", file=sys.stderr)
        return 1
    settings = dict(user.get("youtube") or {})
    blocked = set(settings.get("blocked_categories", []))
    channels = list(settings.get("allowed_channels", []))
    limited = [c for c in settings.get("category_channels", []) if c in channels]

    if args.action == "show":
        print(f"{user['username']}: Restricted Mode "
              f"{settings.get('restrict', 'moderate')}")
        names = settings.get("channel_names") or {}
        print("  approved channels: "
              + (", ".join((f"{names[c]} ({c})" if c in names else c)
                           + (" [blocked kinds apply]" if c in limited else "")
                           for c in channels)
                 if channels else "every channel"))
        if channels:
            print("  other channels: "
                  + ("the blocked kinds decide" if settings.get("other_channels")
                     == "categories" else "blocked"))
        print("  blocked kinds: "
              + (", ".join(f"{c} ({YOUTUBE_CATEGORIES.get(c, '?')})"
                           for c in sorted(blocked)) if blocked else "none"))
        if user["mode"] != "filtered":
            print("  note: YouTube limits only apply in filtered mode",
                  file=sys.stderr)
        return 0
    if args.action == "restrict":
        settings["restrict"] = args.value
    elif args.action == "block":
        blocked |= set(args.value.split(","))
        settings["blocked_categories"] = sorted(blocked)
    elif args.action == "unblock":
        blocked -= set(args.value.split(","))
        settings["blocked_categories"] = sorted(blocked)
    elif args.action == "other-channels":
        if args.value not in ("blocked", "categories"):
            print("other-channels is 'blocked' or 'categories'", file=sys.stderr)
            return 1
        settings["other_channels"] = args.value
    elif args.action in ("allow-channel", "limit-channel"):
        if args.value not in channels:
            channels.append(args.value)
        settings["allowed_channels"] = channels
        limited = [c for c in limited if c != args.value]
        if args.action == "limit-channel":
            limited.append(args.value)
    elif args.action == "remove-channel":
        settings["allowed_channels"] = [c for c in channels if c != args.value]
        limited = [c for c in limited if c != args.value]
        names = {c: n for c, n in (settings.get("channel_names") or {}).items()
                 if c != args.value}
        if names:
            settings["channel_names"] = names
        else:
            settings.pop("channel_names", None)
    if limited:
        settings["category_channels"] = limited
    else:
        settings.pop("category_channels", None)
    c.set_youtube(args.uid, settings, _guardian_pw(args))
    print(f"YouTube settings saved for {user['username']}")
    return 0


def cmd_categories(args) -> int:
    c = _client()
    if args.action == "available":
        info = c.list_categories()
        print(f"{info['domains']} domains, list version {info['version']}"
              + (f" ({info['source']})" if info["source"] else ""))
        for cat in info["categories"]:
            print(f"  {cat['name']:<10} {cat['label']}")
        return 0

    user = next((u for u in c.get_policy()["users"] if u["uid"] == args.uid), None)
    if user is None:
        print(f"uid {args.uid} is not managed", file=sys.stderr)
        return 1
    blocked = list(user.get("blocked_categories", []))

    if args.action == "list":
        print(f"{user['username']} ({user['mode']}) blocks: "
              + (", ".join(blocked) if blocked else "nothing"))
        if blocked and user["mode"] == "unfiltered":
            print("  note: an unfiltered account enforces nothing", file=sys.stderr)
        return 0
    if args.action == "block":
        blocked = sorted(set(blocked) | set(args.categories))
    elif args.action == "allow":
        blocked = [c for c in blocked if c not in args.categories]
    elif args.action == "clear":
        blocked = []
    c.set_blocked_categories(args.uid, blocked, _guardian_pw(args))
    print(f"{user['username']} now blocks: "
          + (", ".join(blocked) if blocked else "nothing"))
    return 0


def cmd_portal(args) -> int:
    c = _client()
    if args.action == "status":
        st = c.portal_status()
        if not st["enrolled"]:
            print("not enrolled with a portal "
                  f"(local policy revision {st['revision']})")
            return 0
        print(f"enrolled with {st['portal_url']} as {st['device_id']}")
        print(f"  policy revision {st['revision']} (source: {st['source']})")
        return 0
    if args.action == "enrol":
        if not args.value:
            print("usage: kosherctl portal enrol <url> --code <code>", file=sys.stderr)
            return 1
        device_id = c.enrol(args.value, args.code or "", _guardian_pw(args))
        print(f"enrolled as {device_id}")
        return 0
    if args.action == "unenrol":
        c.unenrol(_guardian_pw(args))
        print("unenrolled; the policy on this device stays as it is")
        return 0
    return 1


def _deployment_line(label: str, entry) -> str:
    if not entry:
        return f"  {label:<10} none"
    version = entry.get("version") or "unknown version"
    image = entry.get("image") or "unknown image"
    return f"  {label:<10} {version}\n             {image}"


def format_health(report: dict) -> str:
    """`kosherctl system health`: each failed system service, how and when it
    stopped, and the last lines it logged."""
    failed = report.get("failed") or []
    if not failed:
        return "no system service has failed\n"
    out = []
    for unit in failed:
        name = unit.get("unit", "?")
        what = unit.get("description") or ""
        out.append(f"{name}" + (f" ({what})" if what else "") + "\n")
        how = unit.get("result") or "failed"
        if unit.get("status") not in (None, "", "0"):
            how += f", exit status {unit['status']}"
        if unit.get("failed_at"):
            how += f", at {unit['failed_at']}"
        out.append(f"  {how}\n")
        log = unit.get("log") or []
        if log:
            out.append("  last lines it logged:\n")
            out.extend(f"    {line}\n" for line in log)
        else:
            out.append("  it logged nothing\n")
        out.append("\n")
    return "".join(out)


def cmd_system(args) -> int:
    c = _client()
    if args.action == "status":
        st = c.deployment_status()
        if st.get("error"):
            print(f"could not read the system version: {st['error']}",
                  file=sys.stderr)
            return 1
        print("system version:")
        print(_deployment_line("booted", st.get("booted")))
        if st.get("staged"):
            print(_deployment_line("staged", st["staged"]))
            print("             takes effect at the next restart")
        print(_deployment_line("go back to", st.get("rollback")))
        if st.get("rollback_queued"):
            print("  a rollback is already queued for the next restart")
        if st.get("kept"):
            print(_deployment_line("kept", st["kept"]))
            print("             while builds are tried; "
                  "'kosherctl system try done' returns to it")
        return 0
    if args.action == "health":
        print(format_health(c.system_health()), end="")
        return 0
    if args.action == "try":
        what = (args.value or "").strip()
        if not what:
            print("say which build to try: a pull request number (kosherctl "
                  "system try 123), a tag, or 'done' to go back to the version "
                  "kept", file=sys.stderr)
            return 2
        if what == "done":
            st = c.deployment_status()
            kept = st.get("kept")
            if not kept:
                print("nothing is kept: this computer is not trying a build",
                      file=sys.stderr)
                return 1
            c.return_to_kept()
            print(f"going back to {kept.get('version') or 'the kept version'} "
                  f"({kept.get('image') or 'unknown image'}) at the next restart")
            return 0
        c.try_image(what, _guardian_pw(args))
        print(f"trying {what}; the download runs in the background, a notice "
              "says when it is ready, and the build is used from the next restart\n"
              "the version running now is kept: 'kosherctl system try done' "
              "returns to it, 'kosherctl system status' shows both")
        return 0
    if args.action == "check":
        print(check_sentence(c.check_update()))
        return 0
    if args.action == "update":
        c.apply_update()
        print("update staged; it takes effect at the next restart")
        return 0
    if args.action == "rollback":
        st = c.deployment_status()
        target = st.get("rollback")
        if not target:
            print("there is no previous version to go back to",
                  file=sys.stderr)
            return 1
        c.rollback(_guardian_pw(args))
        print(f"going back to {target.get('version') or 'the previous version'}"
              " at the next restart")
        return 0
    if args.action == "channel":
        info = c.list_channels()
        if not args.value:
            print(f"this computer follows: {info.get('current') or 'no channel'}"
                  f" ({info.get('image') or 'unknown image'})")
            if info.get("pending"):
                # bootc leaves the running deployment alone, so without this
                # the listing would say a switch already made had not been.
                print(f"  moving to {info['pending']} at the next restart")
            print("channels:")
            for entry in info.get("channels", []):
                mark = "*" if entry.get("current") else " "
                print(f"  {mark} {entry['name']:<7} {entry['summary']}")
            if not (info.get("current") or info.get("pending")):
                print("\nthis computer is fixed at one version and will not "
                      "update on its own; name a channel to start getting "
                      "updates again")
            if (info.get("pending") or info.get("current")) != "stable":
                print("\nstable is the one to be on unless you are helping "
                      "test POM OS")
            return 0
        wanted = args.value.strip().lower()
        known = [e["name"] for e in info.get("channels", [])]
        if wanted not in known:
            print(f"unknown channel: {args.value} (try {' or '.join(known)})",
                  file=sys.stderr)
            return 1
        c.set_channel(wanted, _guardian_pw(args))
        print(f"switching to {wanted}; the download runs in the background "
              "and the new version is used from the next restart\n"
              "run 'kosherctl system status' to see it staged")
        return 0
    return 1


def cmd_sync(args) -> int:
    try:
        updated = _client().sync_now()
    except Exception:  # noqa: BLE001 - the timer must not spam failures
        if args.quiet:
            return 0
        raise
    if not args.quiet:
        print("applied a new policy from the portal" if updated
              else "already up to date")
    return 0


def _isatty(stream) -> bool:
    """Whether a stream is a real terminal, tolerant of stand-ins.

    A test or a pipe hands us something with no fileno; that is simply not
    a tty rather than an error.
    """
    try:
        return os.isatty(stream.fileno())
    except (OSError, ValueError, AttributeError):
        return False


class _Console:
    """Talk to the person running setup over stdin/stdout.

    History, because this took three boots to get right. The wizard runs
    as a systemd service with StandardInput=tty, so stdin IS the console;
    reading from it always worked. What failed:

      1. a getty on the same console stole the input — fixed by Conflicts=;
      2. input()'s prompt has no trailing newline, and stdout here is a
         pipe to tee, so the prompt sat unflushed in the buffer and the
         person saw the banner then silence;
      3. reaching for /dev/tty to dodge (2) made it worse: a service has no
         controlling terminal, so /dev/tty does not exist for it.

    The fix for (2) is just to flush. No /dev/tty, no ttyname games: write
    the prompt to stdout and flush it, read the answer from stdin. The
    prompt reaches the journal and the console alike, which is why the boot
    test sees "Username:" whatever prefix journald adds.
    """

    def __init__(self):
        # Printed once, so a boot that still cannot prompt says why in the
        # log instead of hanging in silence. Cheap insurance against a
        # fourth round trip.
        log.info("setup console: stdin isatty=%s stdout isatty=%s",
                 _isatty(sys.stdin), _isatty(sys.stdout))

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    @staticmethod
    def secret_terminal() -> bool:
        return _isatty(sys.stdin) and _isatty(sys.stdout)

    def say_secret(self, text: str) -> None:
        # The setup-session fallback can pipe stdout through tee/journald.
        # A recovery key must never reach that log, even on a broken console.
        if not self.secret_terminal():
            raise RuntimeError("Disk recovery setup needs a terminal that does not write to a log.")
        print(text, flush=True)

    def ask(self, prompt: str) -> str:
        # The flush is the whole point: without it the prompt waits in the
        # buffer while readline blocks, and nothing appears.
        sys.stdout.write(prompt)
        sys.stdout.flush()
        line = sys.stdin.readline()
        if not line:
            raise EOFError("the console closed mid-setup")
        return line.strip("\r\n")

    def ask_secret(self, prompt: str) -> str:
        """A password: read from stdin with echo off when stdin is a tty.

        getpass would do this, but it insists on /dev/tty and falls back to
        stdin with a warning and full echo when there is no controlling
        terminal — a password in the clear on the family setup console.
        Turning echo off on stdin itself avoids both.
        """
        try:
            fd = sys.stdin.fileno()
            is_tty = os.isatty(fd)
        except (OSError, ValueError):
            is_tty = False
        if not is_tty:
            return getpass.getpass(prompt)
        import termios

        sys.stdout.write(prompt)
        sys.stdout.flush()
        saved = termios.tcgetattr(fd)
        try:
            quiet = termios.tcgetattr(fd)
            quiet[3] &= ~termios.ECHO
            termios.tcsetattr(fd, termios.TCSADRAIN, quiet)
            line = sys.stdin.readline()
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
            sys.stdout.write("\n")  # the Enter the terminal did not echo
            sys.stdout.flush()
        if not line:
            raise EOFError("the console closed mid-setup")
        return line.strip("\r\n")

def _ask_timezone(console: "_Console") -> None:
    """The installer does not ask where the computer is, so this does: the
    internet's guess or the zone it has now, kept with Enter."""
    from kosherd import timezones

    listed = timezones.zones()
    default = timezones.guess() or timezones.current()
    here = timezones.zone_for(default, listed)
    console.say(f"Time zone: {here.label} ({here.id})")
    console.say("Press Enter to keep it, or type a city or a time zone name "
                "(like Jerusalem or Europe/London).\n")
    while True:
        answer = console.ask(f"Time zone [{default}]: ").strip()
        chosen = timezones.resolve(answer) if answer else default
        if chosen:
            break
        console.say("  That is not a time zone this computer knows. Try a city, "
                    "like Jerusalem, or a name like America/New_York.")
    try:
        timezones.set_zone(chosen)
    except Exception as e:  # noqa: BLE001 - setup goes on; Settings can change it
        console.say(f"  The time zone could not be set: {e}")
        console.say("  It can be changed later in Settings.\n")
        return
    console.say(f"Time zone set to {timezones.zone_for(chosen, listed).label}.\n")


def cmd_setup(args) -> int:
    """Text-mode first-boot setup, for when the graphical wizard cannot run.

    Without this a machine whose GUI wizard fails has no account, no root
    password and no way in — an unrecoverable brick. A console prompt is
    ugly but it always works.
    """
    import re

    c = _client()
    if c.setup_complete():
        print("This computer is already set up.", file=sys.stderr)
        return 1

    # Non-interactive: scripted provisioning, remote support, and the
    # automated boot test all need setup without a console prompt.
    if args.username:
        if not args.password_stdin:
            print("--username requires --password-stdin", file=sys.stderr)
            return 1
        password = sys.stdin.readline().rstrip("\n")
        disk = c.disk_security()
        if disk.get("supported") and not disk.get("recovery_saved"):
            print("Run interactive setup first to save and verify the encrypted disk's recovery key.",
                  file=sys.stderr)
            return 1
        if not disk.get("encrypted"):
            print(disk["message"], file=sys.stderr)
        if args.timezone:
            from kosherd import timezones

            timezones.set_zone(args.timezone)
        uid = c.create_first_admin(args.username, args.full_name or args.username,
                                   password)
        # The boot menu takes the administrator's password (#129), as the
        # wizard does by default.
        guardian = args.guardian_password or ""
        c.finish_setup(guardian, guardian or password)
        print(f"created {args.username} (uid {uid}); setup complete")
        return 0

    console = _Console()
    console.say("\nPOM OS setup\n")

    # Resume: an earlier run may have created the administrator and then
    # failed at a later step. Do not demand a second one.
    try:
        exists, who = c.admin_exists()
    except Exception:  # noqa: BLE001 - an older daemon; behave as before
        exists, who = False, ""
    if exists:
        console.say(f"The administrator account '{who}' already exists; "
                    "continuing with the remaining steps.\n")
        while True:
            password = console.ask_secret("Boot menu password (setup cannot recover the earlier password): ")
            if len(password) >= 6 and password == console.ask_secret("Confirm boot menu password: "):
                break
            console.say("  At least 6 characters, and both must match.")
    else:
        _ask_timezone(console)
        console.say("Create the administrator account for this computer.")
        console.say("It manages profiles, filtering and apps. It has no root access.\n")
        try:
            existing = c.existing_accounts()
        except Exception:  # noqa: BLE001 - an older daemon
            existing = []
        if existing:
            console.say(f"This computer already has an account: {', '.join(existing)}.")
            console.say("Enter its name to make it the administrator (the password you")
            console.say("set becomes its password), or a new name for a fresh account.\n")

        while True:
            prompt = f"Username [{existing[0]}]: " if existing else "Username: "
            username = console.ask(prompt).strip() or (existing[0] if existing else "")
            if re.fullmatch(r"[a-z_][a-z0-9_-]*", username or ""):
                break
            console.say("  Use lowercase letters, digits, - or _ "
                        "(starting with a letter).")

        full_name = console.ask(f"Full name [{username}]: ").strip() or username

        while True:
            password = console.ask_secret("Password: ")
            if len(password) < 6:
                console.say("  At least 6 characters, please.")
                continue
            if password != console.ask_secret("Confirm password: "):
                console.say("  Those did not match.")
                continue
            break

        uid = c.create_first_admin(username, full_name, password)
        console.say(f"\nCreated {username} (uid {uid}).")

    guardian, guardian_account = _ask_guardian(console)

    disk = c.disk_security()
    console.say("\n" + disk["message"])
    if disk.get("supported") and not disk.get("recovery_saved"):
        if not console.secret_terminal():
            console.say("Disk recovery setup needs a direct terminal. Run setup on the "
                        "computer's console or use the graphical wizard.")
            return 1
        while True:
            try:
                key = c.prepare_disk_recovery(console.ask_secret("Disk password from the installer: "))
                break
            except Exception as error:  # show the daemon's deliberately secret-free error
                console.say(str(error))
        console.say("\nWrite down this disk recovery key and keep it outside this computer:")
        console.say_secret(key)
        key = ""
        while True:
            try:
                c.confirm_disk_recovery(console.ask_secret("Enter the key from your written copy: "))
                break
            except Exception as error:
                console.say(str(error))
        console.say("The saved recovery key was verified. Your original disk password still works.")
    tpm = disk.get("tpm", {})
    if tpm.get("available"):
        console.say("\n" + tpm["message"])
        if console.ask("Use automatic TPM unlock? [y/N]: ").strip().lower() == "y":
            if not console.secret_terminal():
                console.say("TPM enrollment needs a direct terminal. Run setup on this computer.")
                return 1
            c.setup_disk_tpm(console.ask_secret("Disk password or saved recovery key: "), True)
            console.say("Enter the disk password once on the next restart. "
                        "Later normal starts will unlock automatically.")
    # With a guardian, the boot menu takes their password: editing it is the
    # way round every other protection, and the administrator knows their own.
    # A resumed setup asked for the boot menu password on its own.
    theirs = guardian_account[2] if guardian_account else guardian
    boot = password if exists else (theirs or password)
    if guardian_account:
        c.finish_setup_with_guardian_account(*guardian_account, boot)
    else:
        c.finish_setup(guardian, boot)
    whose = "you chose for it" if exists else "of the guardian" if theirs else "of the administrator"
    console.say(f"\nSetup complete. The boot menu takes the password {whose}.")
    console.say("Starting the login screen.\n")
    return 0


def check_sentence(info: dict) -> str:
    """One line from a CheckUpdate answer."""
    if info.get("available"):
        where = f" on the {info['channel']} channel" if info.get("channel") else ""
        if info.get("on_disk") == "staged":
            return f"update downloaded: {info.get('version') or 'a new version'}; restart to use it"
        if info.get("on_disk") == "rollback":
            return (f"newest{where}: {info.get('version') or 'a newer version'}, already on this "
                    f"computer as the version you went back from (rollback returns to it)")
        return (f"update available: {info['version']}{where}" if info.get("version")
                else f"update available{where}")
    if info.get("available") is False:
        return "up to date"
    if info.get("ok") is False:
        # Not "up to date": nothing was learned (#207).
        reason = info.get("error") or "the update check failed"
        return f"could not check for updates: {reason}"
    return (info.get("raw") or "").strip() or "no update information"


def cmd_check_catalog(args) -> int:
    """Verify every approved app actually exists on the remote."""
    from kosherd import apps

    from kosherd import accountapps

    available = apps.available_refs()
    catalog = apps.load_catalog().get("apps", [])
    missing = []
    for a in catalog:
        if accountapps.is_account_app(a["ref"]):
            # Asked of nixpkgs or the developer; None is "cannot say here".
            if accountapps.exists(a["ref"]) is False:
                missing.append(a["ref"])
        elif a["ref"] not in available:
            missing.append(a["ref"])
    print(f"{len(catalog)} approved apps, {len(missing)} unavailable")
    for ref in missing:
        print(f"  MISSING: {ref}", file=sys.stderr)
    return 1 if missing else 0


def cmd_advanced(args) -> int:
    """kosherctl advanced [tailscale|syncthing|keyd [on|off]]"""
    c = _client()
    if args.feature and args.value:
        on = args.value == "on"
        setter = {"tailscale": c.set_tailscale_enabled,
                  "syncthing": c.set_syncthing_enabled,
                  "keyd": c.set_keyd_enabled}[args.feature]
        setter(on, _guardian_pw(args))
        print(f"{args.feature}: {'on' if on else 'off'}")
        return 0
    advanced = c.get_policy().get("advanced") or {}
    for feature in ([args.feature] if args.feature else ["tailscale", "syncthing", "keyd"]):
        print(f"{feature}: {'on' if advanced.get(feature) else 'off'}")
    return 0


def cmd_captive(args) -> int:
    _guardian_pw(args)
    _client().set_captive_mode(args.uid, args.minutes)
    print(f"captive-portal window open for uid {args.uid} ({args.minutes}m)")
    return 0


def cmd_tailscale(args) -> int:
    """kosherctl tailscale [status|sign-in|sign-out]"""
    c = _client()
    if args.action == "sign-in":
        url = c.tailscale_sign_in(_guardian_pw(args))
        print(f"Open this address to finish signing in:\n  {url}" if url
              else "Signed in again; no sign-in page was needed.")
        return 0
    if args.action == "sign-out":
        c.tailscale_sign_out()
        print("signed out of Tailscale")
        return 0
    now = c.tailscale_status()
    if args.json:
        print(json.dumps(now, indent=2))
    elif not now.get("installed", True):
        print("Tailscale is not installed")
    elif not now.get("enabled", True):
        print("Tailscale is switched off on this computer (kosherctl advanced tailscale on)")
    elif not now.get("signed_in"):
        print(f"not signed in ({now.get('state')})"
              + (f": {now['error']}" if now.get("error") else ""))
        if now.get("login_url"):
            print(f"waiting for sign-in at {now['login_url']}")
    else:
        print(f"signed in as {now.get('user')} on {now.get('tailnet')}, "
              + ("connected" if now.get("connected") else f"not connected ({now.get('state')})"))
        print(f"this computer: {now.get('name')} "
              f"({', '.join(now.get('addresses') or []) or 'no address yet'})")
    return 0


def _ask_guardian(console) -> tuple[str, tuple | None]:
    """The wizard's guardian step: (password, None), ("", account) or ("", None).
    The account is (username, full name, password, two_way)."""
    def new_password(prompt: str) -> str:
        while True:
            password = console.ask_secret(prompt)
            if len(password) >= 6 and password == console.ask_secret("Confirm: "):
                return password
            console.say("  At least 6 characters, and both must match.")

    console.say("\nA guardian is a second person who approves changes to accounts and filtering.")
    console.say("  1. No guardian")
    console.say("  2. A guardian password, for someone who will not use this computer")
    console.say("  3. A guardian account: a second administrator")
    while True:
        choice = console.ask("Guardian [1]: ").strip() or "1"
        if choice in ("1", "2", "3"):
            break
        console.say("  1, 2 or 3, please.")
    if choice == "1":
        return "", None
    if choice == "2":
        return new_password("Guardian password: "), None
    while True:
        username = console.ask("Guardian's username: ").strip()
        if re.fullmatch(r"[a-z_][a-z0-9_-]*", username):
            break
        console.say("  Use lowercase letters, digits, - or _ (starting with a letter).")
    full_name = console.ask(f"Guardian's full name [{username}]: ").strip() or username
    console.say("\nWho approves whose changes?")
    console.say("  1. Two-way: each of you approves the other's changes")
    console.say("  2. One-way: the guardian approves yours, and makes their own freely")
    two_way = (console.ask("Guardian [1]: ").strip() or "1") != "2"
    console.say("\nThe guardian types their password now. They sign in with it too.")
    return "", (username, full_name, new_password("Guardian's password: "), two_way)


def cmd_guardian(args) -> int:
    c = _client()
    if args.action == "status":
        print(f"guardian: {_guardian_word(c.get_policy())}")
        waiting = c.guardian_needed()["approvers"]
        if waiting:
            print("changes from this account need: "
                  + " and ".join(a["username"] or "the guardian password" for a in waiting))
    elif args.action == "account":
        policy = c.get_policy()
        users = {u["username"]: u["uid"] for u in policy["users"] if u.get("admin")}
        if not args.guarded or not args.guardian:
            print("say whose changes need approval and who approves them: "
                  "kosherctl guardian account --guarded NAME --guardian NAME [--two-way]",
                  file=sys.stderr)
            return 1
        for name in (args.guarded, args.guardian):
            if name not in users:
                print(f"{name} is not an administrator here", file=sys.stderr)
                return 1
        _guardian_pw(args, fresh=True)
        agreed = {os.getuid(), *(a["uid"] for a in c.guardian_needed()["everyone"])}
        passwords = {users[name]: _interactive_password(f"{name}'s password, to agree to this: ")
                     for name in (args.guarded, args.guardian) if users[name] not in agreed}
        c.set_guardian_accounts(users[args.guarded], users[args.guardian], args.two_way,
                                passwords)
        print(f"guardian: {_guardian_word(c.get_policy())}")
    elif args.action == "enable" or args.action == "set-password":
        old = ""
        guardian = c.get_policy()["guardian"]
        if guardian["enabled"] and not guardian.get("guards"):
            old = _interactive_password("Current guardian password: ")
        else:
            _guardian_pw(args, fresh=True)
        new = _interactive_password("New guardian password: ")
        if new != _interactive_password("Repeat new guardian password: "):
            print("passwords do not match", file=sys.stderr)
            return 1
        c.set_guardian_password(old, new)
        print("guardian password set; guardian mode enabled")
    elif args.action == "disable":
        c.disable_guardian(_guardian_pw(args, fresh=True))
        print("guardian mode disabled")
    return 0


AUTO_WORDS = {"off": "off", "daily": "every day", "weekly": "every week",
              "biweekly": "every 2 weeks", "monthly": "every month"}


def _when(stamp) -> str:
    import time as _time

    if not stamp:
        return "never"
    return _time.strftime("%a %d %b %H:%M", _time.localtime(float(stamp)))


def cmd_updates(args) -> int:
    """Automatic updates (#19): the schedule, the notice, and the run the
    timer starts."""
    if getattr(args, "apps", False):
        return cmd_app_updates(args)
    if args.action == "mode":
        print("mode is for app updates; add --apps", file=sys.stderr)
        return 2
    c = _client()
    value = (args.value or "").strip().lower()
    if args.action == "run":
        try:
            result = c.run_auto_update(now=args.now)
        except Exception:  # noqa: BLE001 - kosherd logs it; the timer tries again
            if args.quiet:
                return 0
            raise
        if not args.quiet:
            print(auto_run_sentence(result))
        return 1 if result.get("result") == "failed" and not args.quiet else 0
    st = c.auto_update_status()
    if args.action == "auto" and value:
        if value in ("every-2-weeks", "fortnightly"):
            value = "biweekly"
        if value not in AUTO_WORDS:
            print(f"unknown schedule: {args.value} (off, daily, weekly, biweekly or monthly)",
                  file=sys.stderr)
            return 2
        c.set_auto_updates(value, bool(st.get("notify", True)))
        print("automatic updates are off; 'kosherctl system check' still checks by hand"
              if value == "off" else
              f"this computer looks for updates {AUTO_WORDS[value]} and downloads them; "
              "it never restarts on its own")
        return 0
    if args.action == "notify" and value:
        if value not in ("on", "off"):
            print("say on or off", file=sys.stderr)
            return 2
        c.set_auto_updates(st.get("schedule") or "weekly", value == "on")
        print("people are told once when an update is ready" if value == "on"
              else "no pop-up when an update is ready; the mark in the panel still shows")
        return 0
    schedule = st.get("schedule") or "weekly"
    print(f"automatic updates: {AUTO_WORDS.get(schedule, schedule)}")
    print(f"notice when ready: {'on' if st.get('notify', True) else 'off'}")
    print(f"last check that worked: {_when(st.get('last_success'))}")
    if st.get("last_error") and (st.get("last_attempt") or 0) >= (st.get("last_success") or 0):
        print(f"last try failed ({_when(st.get('last_attempt'))}): {st['last_error']}")
    if schedule != "off":
        due = st.get("next_due")
        print("next check: " + ("at the next daily run" if not due else f"from {_when(due)}"))
    pending = st.get("pending")
    if pending:
        print(f"waiting for a restart: {pending.get('version') or 'an update'}")
    return 0


def cmd_app_updates(args) -> int:
    c = _client()
    value = (args.value or "").strip().lower()
    if args.action == "run":
        result = c.run_auto_app_update(now=args.now)
        if not args.quiet:
            print("App update check started." if result.get("result") == "started" else
                  f"Not checking apps: {result.get('reason', 'check failed')}")
        return 0
    st = c.auto_app_update_status()
    if args.action == "auto" and value:
        if value not in AUTO_WORDS:
            print("choose off, daily, weekly, biweekly or monthly", file=sys.stderr)
            return 2
        c.set_auto_app_updates(value, st.get("mode", "update"))
        print(f"App update schedule: {AUTO_WORDS[value]}")
        return 0
    if args.action == "mode" and value:
        if value not in ("update", "notify"):
            print("choose update or notify", file=sys.stderr)
            return 2
        c.set_auto_app_updates(st.get("schedule", "off"), value)
        print("App updates install automatically." if value == "update" else
              "App updates are announced; install them from the Store.")
        return 0
    if args.action == "notify":
        print("use --apps mode notify, or --apps auto off to stop scheduled checks", file=sys.stderr)
        return 2
    print(f"App update schedule: {st.get('schedule', 'off')}")
    print(f"When available: {st.get('mode', 'update')}")
    print(f"Last successful run: {_when(st.get('last_success'))}")
    if st.get("running"):
        print("App updates are running.")
    if st.get("last_error"):
        print(f"Last run did not finish: {st['last_error']}")
    return 0


def auto_run_sentence(result: dict) -> str:
    """One line from a RunAutoUpdate answer."""
    what = result.get("result")
    version = result.get("version") or "a new version"
    if what == "skipped":
        return f"not checking: {result.get('reason')}"
    if what == "failed":
        return f"could not check for updates, will try again at the next run: {result.get('error')}"
    if what == "downloading":
        return f"downloading {version} in the background; it is used from the next restart"
    if what == "staged":
        return f"{version} is already downloaded; restart to use it"
    if what == "left":
        return (f"the newest is {version}, the version this computer went back from; "
                "it is not downloaded again on its own")
    return "up to date"


def cmd_update(args) -> int:
    c = _client()
    if args.apply:
        c.apply_update()
        print("update staged; reboot to apply")
    else:
        print(check_sentence(c.check_update()))
    return 0


def _load_local_policy(path: str) -> policy_mod.Policy:
    return policy_mod.Policy.from_dict(json.loads(Path(path).read_text()))


def cmd_validate(args) -> int:
    _load_local_policy(args.policy)
    print(f"{args.policy}: valid")
    return 0


def cmd_render_nft(args) -> int:
    """Render the ruleset exactly as the daemon would apply it.

    It used to pass only dns_uid, so it silently left out the redirect
    into the filtering proxy, the guard on the search back end and the
    plain resolver for unfiltered accounts — a different ruleset from the
    one actually enforced, printed by the command documented as the fast
    loop for enforcement changes.
    """
    from . import apply as apply_mod

    def uid_of(name: str) -> int | None:
        import pwd

        try:
            return pwd.getpwnam(name).pw_uid
        except KeyError:
            return None

    mitm_uid = uid_of("kosher-mitm")
    search_uid = uid_of("kosher-search")
    for name, found in (("kosher-mitm", mitm_uid), ("kosher-search", search_uid)):
        if found is None:
            # Say so rather than quietly omitting the rules that depend on
            # it: a missing line is the hardest kind of difference to see.
            print(f"# NOTE: no {name} user on this machine, so the rules "
                  f"that need it are missing from what follows.")
    try:
        dns_uid = args.dns_uid if args.dns_uid else apply_mod.dnsmasq_uid()
    except apply_mod.ApplyError:
        dns_uid = 0
        print("# NOTE: no dnsmasq user on this machine; using 0.")
    print(nft.render(_load_local_policy(args.policy), dns_uid=dns_uid,
                     mitm_uid=mitm_uid, search_uid=search_uid), end="")
    return 0


def cmd_render_dnsmasq(args) -> int:
    print(dns.render(_load_local_policy(args.policy)), end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="kosherctl", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show managed users and their filter modes").set_defaults(func=cmd_status)
    s = sub.add_parser("log", help="the filter's recent journal lines, no root needed")
    s.add_argument("-n", "--lines", type=int, default=200, help="how many lines (default 200)")
    s.add_argument("-g", "--grep", default="", help="show only lines matching this pattern")
    s.set_defaults(func=cmd_log)
    sub.add_parser("get-policy", help="dump the full policy JSON").set_defaults(func=cmd_get_policy)

    s = sub.add_parser("developer-tools",
                       help="may an account use nix, devbox and devenv itself (and the registries)")
    s.add_argument("uid", type=int)
    s.add_argument("state", choices=["on", "off"])
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_developer_tools)

    s = sub.add_parser("lan-sites", help="home-network web devices an account may reach")
    s.add_argument("uid", type=int)
    s.add_argument("hosts", nargs="*", help="exact device names or addresses; 'none' clears")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_lan_sites)

    s = sub.add_parser("ssh-in",
                       help="may an account with developer tools be signed in to over SSH, "
                            "with a key")
    s.add_argument("uid", type=int)
    s.add_argument("state", choices=["on", "off"])
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_ssh_in)

    s = sub.add_parser("test-vms",
                       help="may an account with developer tools run POM OS test machines "
                            "with a network of their own")
    s.add_argument("uid", type=int)
    s.add_argument("state", choices=["on", "off"])
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_test_vms)

    s = sub.add_parser("test-vm",
                       help="a POM OS test machine's own network: status, run QEMU with "
                            "one, stop one")
    s.add_argument("action", choices=["status", "run", "stop"])
    s.add_argument("command", nargs="*",
                   help="with 'run': -- and the QEMU command, with {netfd} where the "
                        "socket goes; with 'stop': the session")
    s.add_argument("--ssh-port", type=int, default=2222,
                   help="loopback port for the machine's SSH (default 2222)")
    s.add_argument("--host-port", type=int, action="append",
                   help="a port on this computer's loopback the machine may reach as "
                        "10.0.2.2:PORT; repeat for more")
    s.add_argument("--for-uid", type=int, default=-1, help=argparse.SUPPRESS)
    s.add_argument("--quiet", action="store_true", help="with 'status': exit status only")
    s.set_defaults(func=cmd_test_vm)

    s = sub.add_parser("build-sources",
                       help="where a Nix build may download from while a developer account "
                            "is on approved sites only")
    s.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove"])
    s.add_argument("hosts", nargs="*")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_build_sources)

    s = sub.add_parser("network",
                       help="what an account may reach beyond the web: video calls, extra ports")
    s.add_argument("uid", type=int)
    s.add_argument("--video-calls", choices=["on", "off"])
    s.add_argument("--extra-ports", help="comma-separated TCP ports, or 'none'")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_network)

    s = sub.add_parser("ssh", help="which other machines an account may ssh to (#257)")
    s.add_argument("uid", type=int)
    s.add_argument("--hosts", help="comma-separated names, addresses, ranges or 'tailnet', "
                                   "each with :PORT if not 22; or 'none'")
    s.add_argument("--anywhere", choices=["on", "off"])
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_ssh)

    s = sub.add_parser("set-mode", help="change a user's filter mode")
    s.add_argument("uid", type=int)
    s.add_argument("mode", choices=policy_mod.MODES)
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_set_mode)

    s = sub.add_parser("set-whitelist", help="replace a user's whitelist")
    s.add_argument("uid", type=int)
    s.add_argument("domains", nargs="*")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_set_whitelist)

    s = sub.add_parser("create-user", help="create a managed user account")
    s.add_argument("username")
    s.add_argument("mode", choices=policy_mod.MODES)
    s.add_argument("--full-name")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_create_user)

    s = sub.add_parser("guest", help="enable/disable and configure the guest account")
    s.add_argument("action", choices=["enable", "disable"])
    s.add_argument("--mode", choices=policy_mod.MODES, default="whitelist")
    s.add_argument("domains", nargs="*", help="guest whitelist (whitelist mode)")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_guest)

    s = sub.add_parser("adopt", help="bring an existing user under filter management")
    s.add_argument("username")
    s.add_argument("mode", choices=policy_mod.MODES)
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_adopt)

    s = sub.add_parser("rules", help="URL rules: block, allow, pictures or bypass (filtered mode)")
    s.add_argument("uid", type=int)
    s.add_argument("action", choices=["list", "allow", "block", "pictures", "bypass", "remove", "clear"],
                   help="allow opens the page but still filters its pictures, video "
                        "and words; pictures also shows its pictures; bypass filters "
                        "nothing on it")
    s.add_argument("pattern", nargs="?", default="",
                   help="URL pattern, or the rule number for 'remove'")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_rules)

    s = sub.add_parser("admin", help="grant or revoke administrator rights")
    s.add_argument("action", choices=["grant", "revoke"])
    s.add_argument("uid", type=int)
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_admin)

    s = sub.add_parser("group", aliases=["profile"],
                       help="put an account in a group, save its settings as one, "
                            "or delete a group")
    s.add_argument("action", choices=["list", "set", "save", "delete"])
    # `delete` takes only a group key, so the first positional is not
    # always a uid; it is checked as one only where a uid is meant.
    s.add_argument("uid", nargs="?", default="0",
                   help="account uid (set/save); the group key for delete")
    s.add_argument("profile", nargs="?", default="",
                   help="group key (set) or name (save); `none` takes the account out")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_profile)

    s = sub.add_parser("words", help="add or remove a few entries from a list")
    s.add_argument("action", choices=["show", "add", "remove"])
    s.add_argument("list_name", choices=list(EDITABLE))
    s.add_argument("term", nargs="?", default="")
    s.add_argument("--replacement", help="what to substitute (words list)")
    s.add_argument("--level", choices=["immodest", "suggestive", "nsfw"],
                   help="how bad it is (content list)")
    s.add_argument("--weight", type=int, help="how much evidence it is worth")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_words)

    s = sub.add_parser("lists", help="what the filter is actually holding")
    s.set_defaults(func=cmd_lists)

    s = sub.add_parser("site-lists", help="ready-made approved-site lists")
    s.add_argument("action", choices=["show", "set"])
    s.add_argument("username", nargs="?", default="")
    s.add_argument("bundles", nargs="*", help="keys to switch on (none switches all off)")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_site_lists)

    s = sub.add_parser("activity", help="what the filter did, newest first")
    s.add_argument("--user", help="only this account")
    s.add_argument("--days", type=int, default=1, help="how far back (default: today)")
    s.set_defaults(func=cmd_activity)

    s = sub.add_parser("requests", help="pages users have asked for")
    s.add_argument("action", choices=["list", "allow", "dismiss"])
    s.add_argument("request_id", nargs="?", default="")
    s.add_argument("--whole-site", action="store_true",
                   help="allow the whole site, not just the page")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_requests)

    s = sub.add_parser("media", help="how much of the web's imagery to hide")
    s.add_argument("uid", type=int)
    s.add_argument("level", choices=list(policy_mod.MEDIA_LEVELS))
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_media)

    s = sub.add_parser("ai-filter", help="filter AI answers for this account")
    s.add_argument("uid", type=int)
    s.add_argument("setting", choices=["on", "off"])
    s.add_argument("--guardian-password")
    s.set_defaults(func=cmd_ai_filter)

    s = sub.add_parser("language", help="what to do about bad language")
    s.add_argument("uid", type=int)
    s.add_argument("setting", choices=["off", "substitute", "block"])
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_language)

    s = sub.add_parser("adblock", help="block ads and trackers for every account (like a Pi-hole)")
    s.add_argument("action", choices=["on", "off", "allowed", "allow", "disallow"],
                   help="on/off for everyone; allowed lists the hosts it leaves reachable; "
                        "allow/disallow HOST... change that list")
    s.add_argument("hosts", nargs="*")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_adblock)

    s = sub.add_parser("cover", help="how a user's covered pictures look")
    s.add_argument("uid", type=int)
    s.add_argument("style", choices=list(policy_mod.COVER_STYLES))
    s.set_defaults(func=cmd_cover)

    s = sub.add_parser("layout", help="how a user's desktop is laid out")
    s.add_argument("uid", type=int)
    s.add_argument("layout", choices=list(policy_mod.LAYOUTS))
    s.set_defaults(func=cmd_layout)

    s = sub.add_parser("youtube", help="YouTube limits for one user")
    s.add_argument("action", choices=["show", "categories", "restrict", "block",
                                      "unblock", "allow-channel",
                                      "limit-channel", "remove-channel",
                                      "other-channels"],
                   help="allow-channel: everything on it plays; limit-channel: "
                        "the blocked kinds apply to it too; other-channels: "
                        "'blocked' or 'categories' (the blocked kinds decide)")
    s.add_argument("uid", type=int, nargs="?", default=0)
    s.add_argument("value", nargs="?", default="")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_youtube)

    s = sub.add_parser("youtube-search",
                       help="find a YouTube channel's ID by its name, for allow-channel")
    s.add_argument("query", nargs="+")
    s.set_defaults(func=cmd_youtube_search)

    s = sub.add_parser("apps", help="what the Store offers a user, and what is blocked")
    s.add_argument("action", choices=["show", "access", "block-kind", "unblock-kind",
                                      "block", "unblock", "kinds", "install",
                                      "approve", "unapprove", "syncthing-lan"])
    s.add_argument("uid", type=int, nargs="?", default=0)
    s.add_argument("values", nargs="*", default=[],
                   help="approved|store, kinds (see 'kinds'), app ids, "
                        "for 'install' the app to install for that account, "
                        "for 'approve'/'unapprove' the app to allow for that account "
                        "alone (nixpkgs#syncthing), for 'syncthing-lan' on|off")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_apps)

    s = sub.add_parser("store", help="what is installed from the Store, and updates")
    s.add_argument("action", choices=["installed", "updates", "update", "clean"])
    s.add_argument("apps", nargs="*", default=[], help="apps to update (update)")
    s.add_argument("--check", action="store_true",
                   help="ask the store for news before listing updates")
    s.add_argument("--all", action="store_true", help="update everything that has an update")
    s.set_defaults(func=cmd_store)

    s = sub.add_parser("categories", help="content categories to block for a user")
    s.add_argument("uid", type=int, nargs="?", default=0)
    s.add_argument("action", choices=["list", "block", "allow", "clear", "available"])
    s.add_argument("categories", nargs="*", default=[])
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_categories)

    s = sub.add_parser("portal", help="enrol with, or check, a remote portal")
    s.add_argument("action", choices=["status", "enrol", "unenrol"])
    s.add_argument("value", nargs="?", default="", help="portal URL when enrolling")
    s.add_argument("--code", help="one-time enrolment code")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_portal)

    s = sub.add_parser("system",
                       help="which system version is running, which channel "
                            "it follows, going back, trying a build, and "
                            "which system services have failed (health)")
    s.add_argument("action",
                   choices=["status", "health", "check", "update", "rollback", "channel", "try"])
    s.add_argument("value", nargs="?", default="",
                   help="with 'channel': the channel to switch to (omit to "
                        "list them); with 'try': a pull request number or a "
                        "tag to run while keeping the current version, or "
                        "'done' to return to the kept one")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_system)

    s = sub.add_parser("sync", help="pull policy from the portal now")
    s.add_argument("--quiet", action="store_true",
                   help="stay silent and succeed even when the portal is unreachable")
    s.set_defaults(func=cmd_sync)

    s = sub.add_parser("disk-tpm", help="check or enroll automatic encrypted-disk unlock")
    s.add_argument("action", choices=("status", "enroll"), default="status", nargs="?")
    s.set_defaults(func=cmd_disk_tpm)

    s = sub.add_parser(
        "setup", help="text-mode first-boot setup (fallback for the GUI wizard)")
    s.add_argument("--username", help="run non-interactively for this admin")
    s.add_argument("--full-name")
    s.add_argument("--password-stdin", action="store_true",
                   help="read the password from stdin (with --username)")
    s.add_argument("--guardian-password", default="")
    s.add_argument("--timezone", default="",
                   help="set this time zone (with --username), e.g. Asia/Jerusalem")
    s.set_defaults(func=cmd_setup)

    sub.add_parser(
        "check-catalog", help="verify approved apps exist on the remote"
    ).set_defaults(func=cmd_check_catalog)

    s = sub.add_parser("captive", help="open a temporary captive-portal window")
    s.add_argument("uid", type=int)
    s.add_argument("minutes", type=int, choices=range(1, 11), nargs="?", default=5,
                   help="web-only sign-in window, 1-10 minutes (default: 5)")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_captive)

    s = sub.add_parser("tailscale", help="this computer's Tailscale sign-in")
    s.add_argument("action", nargs="?", default="status",
                   choices=["status", "sign-in", "sign-out"])
    s.add_argument("--json", action="store_true", help="status as JSON")
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_tailscale)

    s = sub.add_parser("advanced", help="Tailscale, Syncthing and key remapping, off until switched on")
    s.add_argument("feature", nargs="?", choices=["tailscale", "syncthing", "keyd"])
    s.add_argument("value", nargs="?", choices=["on", "off"])
    s.add_argument("--guardian-password", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_advanced)

    s = sub.add_parser("guardian", help="who approves changes to accounts and filtering: "
                                        "a guardian password, another administrator, or nobody")
    s.add_argument("action", choices=["status", "enable", "set-password", "account", "disable"],
                   help="account: an administrator approves another's changes with their "
                        "own login password")
    s.add_argument("--guarded", metavar="NAME", help="whose changes need approval")
    s.add_argument("--guardian", metavar="NAME", help="who approves them")
    s.add_argument("--two-way", action="store_true", help="each approves the other's changes")
    s.set_defaults(func=cmd_guardian)

    s = sub.add_parser("updates", help="automatic system and app update schedules")
    s.add_argument("action", nargs="?", default="status",
                   choices=["status", "auto", "notify", "run", "mode"])
    s.add_argument("value", nargs="?", default="",
                   help="with 'auto': off, daily, weekly, biweekly or monthly; "
                        "with 'notify': on or off")
    s.add_argument("--now", action="store_true",
                   help="with 'run': check even when the next check is not due yet")
    s.add_argument("--quiet", action="store_true",
                   help="with 'run': say nothing (the timer's way)")
    s.add_argument("--apps", action="store_true",
                   help="manage app updates independently of system updates; mode: update or notify")
    s.set_defaults(func=cmd_updates)

    s = sub.add_parser("update", help="check for or apply OS updates")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(func=cmd_update)

    s = sub.add_parser("validate", help="[offline] validate a policy file")
    s.add_argument("policy")
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("render-nft", help="[offline] render the nftables ruleset for a policy file")
    s.add_argument("policy")
    s.add_argument("--dns-uid", type=int, default=0,
                   help="override the dnsmasq uid; by default "
                        "the one on this machine is used")
    s.set_defaults(func=cmd_render_nft)

    s = sub.add_parser("render-dnsmasq", help="[offline] render the dnsmasq drop-in for a policy file")
    s.add_argument("policy")
    s.set_defaults(func=cmd_render_dnsmasq)

    args = p.parse_args(argv)
    # Keep empty placeholders for existing provisioners. First boot creates
    # the initial secret and cannot approve changes after setup closes.
    if args.func is not cmd_setup and getattr(args, "guardian_password", None):
        print("Enter the Guardian password at the prompt, not on the command line.", file=sys.stderr)
        return 1
    try:
        return args.func(args)
    except policy_mod.PolicyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001
        # Daemon-side refusals arrive as GLib.GError like
        # "GDBus.Error:org.kosherlinux.Daemon1.Error: <message> (36)".
        if e.__class__.__module__.startswith("gi."):
            msg = re.sub(r"^.*?GDBus\.Error:[\w.]+: ", "", str(e))
            print(f"error: {re.sub(r' \(\d+\)$', '', msg)}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
