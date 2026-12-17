"""POM OS test machines with a network of their own (#307).

A developer account an administrator allowed may ask kosherd for a test
machine's network: passt as kosher-testvm, family DNS, only to addresses
that DNS handed out, never the home network, not read by the proxy. These
tests cover the switch, the ruleset, the session manager and the command.
"""

import json
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from kosherd import access, cli, nft, testvm
# The real one: conftest stands in for testvm._orphans in every test, so
# no unit test hunts the developer's own running scopes.
from kosherd.testvm import _orphans as real_orphans
from kosherd.daemon import Daemon
from kosherd.policy import Policy, PolicyError, UserPolicy

ROOT = Path(__file__).parents[2]
TESTVM_UID = 845


def _policy(*users: UserPolicy) -> Policy:
    return Policy(revision=1, users=list(users))


def _dev(**kw) -> UserPolicy:
    kw.setdefault("test_vms", True)
    return UserPolicy(uid=1002, username="dev", mode="filtered", developer_tools=True, **kw)


def _chain(out: str, name: str) -> list[str]:
    start = out.index(f"chain {name} {{") + len(f"chain {name} {{")
    depth, i = 1, start
    while depth:
        depth += (out[i] == "{") - (out[i] == "}")
        i += 1
    lines = [l.strip() for l in out[start:i - 1].splitlines()]
    return [l for l in lines if l and not l.startswith("#") and not l.startswith("type ")]


# ---- the switch ------------------------------------------------------------------

def test_it_is_off_by_default_and_round_trips():
    assert UserPolicy(uid=1001, username="kid", mode="filtered").test_vms is False
    assert "test_vms" not in UserPolicy(uid=1001, username="kid", mode="filtered").to_dict()
    doc = _policy(_dev()).to_dict()
    assert doc["users"][0]["test_vms"] is True
    assert Policy.from_dict(doc).user(1002).test_vms is True


def test_only_a_developer_account_with_internet_and_the_switch_has_it():
    policy = _policy(
        _dev(),
        UserPolicy(uid=1003, username="nodev", mode="filtered", test_vms=True),
        UserPolicy(uid=1004, username="off", mode="none", developer_tools=True, test_vms=True),
        UserPolicy(uid=1005, username="plain", mode="filtered", developer_tools=True),
    )
    assert [u.uid for u in policy.test_vm_accounts()] == [1002]


def _daemon(monkeypatch, *users):
    daemon = Daemon.__new__(Daemon)
    daemon.policy = _policy(*users)
    applied = []
    monkeypatch.setattr(Daemon, "_save_and_apply", lambda self: applied.append(True))
    return daemon, applied


def test_it_needs_developer_tools(monkeypatch):
    daemon, applied = _daemon(monkeypatch, UserPolicy(uid=1001, username="kid", mode="filtered"))
    with pytest.raises(PolicyError):
        daemon.impl_SetTestVms(1001, True, "")
    assert not daemon.policy.user(1001).test_vms and not applied


def test_setting_it_records_and_applies(monkeypatch):
    daemon, applied = _daemon(monkeypatch, _dev(test_vms=False))
    daemon.impl_SetTestVms(1002, True, "")
    assert daemon.policy.user(1002).test_vms is True and applied


def test_turning_developer_tools_off_takes_it_away(monkeypatch):
    daemon, _ = _daemon(monkeypatch, _dev())
    daemon.impl_SetDeveloperTools(1002, False, "")
    daemon.impl_SetDeveloperTools(1002, True, "")
    assert daemon.policy.user(1002).test_vms is False


def test_the_switch_is_an_administrators_guardian_gated_change():
    assert access.ACTIONS["SetTestVms"] == access.ACTION_MANAGE_FILTER
    assert "SetTestVms" in access.GUARDIAN_GATED
    assert "SetTestVms" in access.CHANGES and "SetTestVms" in access.PER_USER


def test_using_it_is_the_callers_own_and_asks_no_password():
    for method in ("StartTestVm", "StopTestVm", "TestVmStatus"):
        assert access.ACTIONS[method] == access.ACTION_USE_TEST_VMS
        assert method in access.UID_AWARE
        assert method not in access.GUARDIAN_GATED
        assert not access.needs_admin_session(method)


def test_polkit_answers_it_for_an_active_local_account_only():
    rules = (ROOT / "os-image/files/etc/polkit-1/rules.d/49-kosher-admin.rules").read_text()
    assert '"org.kosherlinux.use-test-vms"' in rules
    actions = (ROOT / "os-image/files/usr/share/polkit-1/actions/org.kosherlinux.policy").read_text()
    block = actions[actions.index('id="org.kosherlinux.use-test-vms"'):]
    block = block[:block.index("</action>")]
    assert "<allow_any>no</allow_any>" in block and "<allow_inactive>no</allow_inactive>" in block


def test_the_service_user_is_a_system_user_with_no_login():
    conf = (ROOT / "os-image/files/usr/lib/sysusers.d/kosher-testvm.conf").read_text()
    assert "u kosher-testvm -" in conf and "/usr/sbin/nologin" in conf


def test_only_root_may_start_one_for_another_account(monkeypatch):
    daemon, _ = _daemon(monkeypatch, _dev())
    with pytest.raises(PolicyError):
        daemon.impl_StartTestVm(1002, 2222, [], _uid=1003)


def test_the_status_says_who_may(monkeypatch):
    daemon, _ = _daemon(monkeypatch, _dev(), UserPolicy(uid=1001, username="kid", mode="filtered"))
    monkeypatch.setattr(testvm, "service_uid", lambda: TESTVM_UID)
    monkeypatch.setattr(testvm, "sessions_of", lambda uid: [])
    assert json.loads(daemon.impl_TestVmStatus(_uid=1002).unpack()[0])["allowed"] is True
    assert json.loads(daemon.impl_TestVmStatus(_uid=1001).unpack()[0])["allowed"] is False


# ---- the ruleset -------------------------------------------------------------------

def _rendered(**kw) -> str:
    return nft.render(_policy(_dev(), UserPolicy(uid=1001, username="kid", mode="filtered")),
                      dns_uid=989, mitm_uid=990, testvm_uid=TESTVM_UID, **kw)


def test_without_the_user_nothing_reaches_the_chain():
    out = nft.render(_policy(_dev()), dns_uid=989)
    assert "jump test_vm" not in out
    assert "@testvm_host accept" not in out and "@testvm_fwd accept" not in out


def test_its_dns_goes_to_the_dnsfilter_resolver_before_loopback_is_left_alone():
    nat = _chain(_rendered(), "dns_redirect")
    for proto in ("udp", "tcp"):
        rule = f"meta skuid {TESTVM_UID} {proto} dport 53 redirect to :{nft.DNSFILTER_DNS_PORT}"
        assert rule in nat
        assert nat.index(rule) < nat.index('oif "lo" return')


def test_it_is_dispatched_before_the_system_users_are_let_through():
    out = _chain(_rendered(), "output")
    jump = f"meta skuid {TESTVM_UID} jump test_vm"
    assert out.index(jump) < out.index(f"meta skuid < {nft.UID_MIN} accept")


def test_on_loopback_it_reaches_the_resolver_and_its_host_ports_only():
    out = _chain(_rendered(), "output")
    mine = [l for l in out if l.startswith(f"meta skuid {TESTVM_UID} ")]
    assert mine[:6] == [
        # the forwarded SSH port's replies to its owner (a VM check caught
        # these refused: the owner's connection hung)
        f"meta skuid {TESTVM_UID} ct state established,related accept",
        f"meta skuid {TESTVM_UID} ip daddr 127.0.0.1 udp dport {nft.DNSFILTER_DNS_PORT} accept",
        f"meta skuid {TESTVM_UID} ip daddr 127.0.0.1 tcp dport {nft.DNSFILTER_DNS_PORT} accept",
        f"meta skuid {TESTVM_UID} ip daddr 127.0.0.1 tcp dport @testvm_host accept",
        f'meta skuid {TESTVM_UID} oif "lo" reject',
        f"meta skuid {TESTVM_UID} ip daddr 127.0.0.0/8 reject",
    ]
    # ...all ahead of the general loopback accept
    assert out.index(mine[5]) < out.index('oif "lo" accept')


def test_a_sessions_ssh_port_is_its_owners_alone():
    out = _chain(_rendered(), "output")
    owner = "ip daddr 127.0.0.0/8 tcp dport . meta skuid @testvm_fwd accept"
    others = f"ip daddr 127.0.0.0/8 tcp dport @testvm_ports meta skuid >= {nft.UID_MIN} reject"
    assert out.index(owner) < out.index(others) < out.index('oif "lo" accept')


def test_what_it_may_reach():
    chain = _chain(_rendered(), "test_vm")
    assert chain[0] == "jump evasion_block"
    # never the home network or the tailnet
    assert "ip daddr @lan4 reject" in chain
    assert any("100.64.0.0/10" in l and l.endswith("reject") for l in chain)
    assert any("fd7a:115c:a1e0::/48" in l and l.endswith("reject") for l in chain)
    # the web and mail, only at addresses a resolver handed out
    assert "ip daddr @dns4 tcp dport { 80, 443, 465, 587, 993 } accept" in chain
    assert not any("tcp dport" in l and "daddr @" not in l and "accept" in l for l in chain)
    # SSH to the git hosts and nowhere else
    assert [l for l in chain if " 22" in l and "accept" in l] == [
        "ip daddr @git4 tcp dport { 80, 443, 465, 587, 993, 22 } accept",
        "ip6 daddr @git6 tcp dport { 80, 443, 465, 587, 993, 22 } accept"]
    assert chain[-1] == "reject"


def test_no_proxy_redirect_reaches_it():
    nat = _chain(_rendered(), "dns_redirect")
    assert not any(str(TESTVM_UID) in l and "redirect" in l and "dport 53" not in l for l in nat)


@pytest.mark.skipif(not shutil.which("nft") or not shutil.which("unshare"), reason="needs nft")
def test_the_ruleset_loads_and_takes_session_elements(tmp_path):
    f = tmp_path / "r.nft"
    f.write_text(_rendered())
    script = (f"nft -f {f} && nft add element inet kosher testvm_ports '{{ 2222 }}' "
              f"&& nft add element inet kosher testvm_fwd '{{ 2222 . 1002 }}' "
              f"&& nft add element inet kosher testvm_host '{{ 5078 }}'")
    res = subprocess.run(["unshare", "-rn", "sh", "-c", script], capture_output=True, text=True)
    if "unshare" in res.stderr and res.returncode != 0:
        pytest.skip("no user namespaces here")
    assert res.returncode == 0, res.stderr


# ---- the session manager ------------------------------------------------------------

def test_listeners_are_read_with_their_owners(tmp_path):
    tcp = tmp_path / "tcp"
    tcp.write_text(
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        "   0: 0100007F:13D6 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1002        0 1\n"
        "   1: 0100007F:08AE 00000000:0000 0A 00000000:00000000 00:00000000 00000000   845        0 2\n"
        "   2: 0100007F:9C40 0100007F:13D6 01 00000000:00000000 00:00000000 00000000  1002        0 3\n")
    assert testvm.listeners((str(tcp),)) == {5078: {1002}, 2222: {845}}


@pytest.mark.parametrize("ssh, host, listening, why", [
    (80, [], {}, "from 1024"),
    (2222, [2222], {}, "both"),
    (2222, [], {2222: {1002}}, "already in use"),
    (2222, [nft.DNSFILTER_DNS_PORT], {}, "POM OS's own"),
    (2222, [nft.MITM_PORT_BASE + 3], {}, "POM OS's own"),
    (2222, [7101], {}, "POM OS's own"),          # a devenv proxy port
    (2222, [8385], {}, "POM OS's own"),          # an account's Syncthing page
    (2222, [5078], {5078: {1001}}, "another account"),
    (2222, [5078], {5078: {0}}, "another account"),
])
def test_ports_that_are_not_the_callers_are_refused(ssh, host, listening, why):
    with pytest.raises(testvm.TestVmError, match=why):
        testvm.check_ports(1002, ssh, host, [], listening)


def test_a_port_another_session_has_is_refused():
    other = testvm.Session(id="a", uid=1003, ssh_port=2222)
    with pytest.raises(testvm.TestVmError, match="in use"):
        testvm.check_ports(1002, 2222, [], [other], {})
    with pytest.raises(testvm.TestVmError, match="another test machine"):
        testvm.check_ports(1002, 2300, [2222], [other], {})


def test_the_callers_own_registry_is_a_host_port_it_may_name():
    testvm.check_ports(1002, 2222, [5078], [], {5078: {1002}})
    testvm.check_ports(1002, 2222, [5078], [], {})


def test_passt_runs_as_the_service_user_on_the_handed_socket():
    s = testvm.Session(id="abc", uid=1002, ssh_port=2222)
    argv = testvm.passt_argv(s, 7)
    assert argv[:2] == ["systemd-run", "--scope"]
    assert f"--property=RuntimeMaxSec={testvm.MAX_SECONDS}" in argv
    passt = argv[argv.index(testvm.PASST):]
    def opt(name):
        return passt[passt.index(name) + 1]
    assert opt("--runas") == "kosher-testvm"
    assert opt("--fd") == "7"
    assert "--one-off" in passt and "--foreground" in passt
    # SSH forwarded on loopback only; no UDP forwarded in
    assert opt("--tcp-ports") == "127.0.0.1/2222:22"
    assert opt("--udp-ports") == "none"
    # the guest sees QEMU's usual addresses, and its gateway is the host's
    # loopback, which the firewall narrows
    assert opt("--gateway") == opt("--map-host-loopback") == "10.0.2.2"
    assert opt("--dns-forward") == opt("--dns") == "10.0.2.3"
    # without this, passt finds only 127.0.0.1 in resolv.conf, skips it,
    # and the guest's 10.0.2.3 answers nothing
    assert opt("--dns-host") == "127.0.0.1"


class FakeProc:
    def __init__(self, pid=4242, rc=None):
        self.pid, self._rc, self.stderr = pid, rc, None

    def poll(self):
        return self._rc

    def wait(self):
        return 0

    def kill(self):
        self._rc = -9


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(testvm, "STATE", tmp_path / "testvm.json")
    monkeypatch.setattr(testvm, "service_uid", lambda: TESTVM_UID)
    # This file describes the orphan hunt itself; put the real one back,
    # with this fixture's fake run standing in for the live systemd.
    monkeypatch.setattr(testvm, "_orphans", real_orphans)
    alive = set()
    monkeypatch.setattr(testvm, "_alive", lambda s, uid: s.pid in alive)
    nft_calls = []

    def run(argv, **kw):
        nft_calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    started = []

    def popen(argv, **kw):
        started.append((argv, kw))
        alive.add(4242 + len(started))
        return FakeProc(pid=4242 + len(started))

    monkeypatch.setattr(testvm, "listeners",
                        lambda *a: {p: {TESTVM_UID} for p in (2222, 2300)})
    monkeypatch.setattr(testvm.threading, "Thread",
                        lambda **kw: type("T", (), {"start": lambda self: None})())
    return {"run": run, "popen": popen, "nft": nft_calls, "started": started, "alive": alive}


def test_an_account_without_the_switch_is_refused(manager):
    policy = _policy(UserPolicy(uid=1001, username="kid", mode="filtered", developer_tools=True))
    with pytest.raises(testvm.TestVmError, match="administrator"):
        testvm.start(policy, 1001, 2222, [], popen=manager["popen"], run=manager["run"])
    assert not manager["started"]


def test_a_session_starts_hands_back_a_socket_and_owns_its_port(manager, monkeypatch):
    # the SSH port is free until passt listens on it
    calls = iter([{}, {2222: {TESTVM_UID}}])
    monkeypatch.setattr(testvm, "listeners", lambda *a: next(calls))
    session, ours = testvm.start(_policy(_dev()), 1002, 2222, [5078],
                                 popen=manager["popen"], run=manager["run"])
    try:
        assert isinstance(ours, socket.socket)
        argv, kw = manager["started"][0]
        assert kw["pass_fds"] and argv[argv.index("--fd") + 1] == str(kw["pass_fds"][0])
        nft_cmds = [" ".join(c[1:]) for c in manager["nft"]]
        assert "add element inet kosher testvm_fwd { 2222 . 1002 }" in nft_cmds
        assert "add element inet kosher testvm_host { 5078 }" in nft_cmds
        saved = json.loads(testvm.STATE.read_text())["sessions"]
        assert [(s["uid"], s["ssh_port"]) for s in saved] == [(1002, 2222)]
        assert testvm.sessions_of(1002)[0]["id"] == session.id
        assert testvm.sessions_of(1001) == []
    finally:
        ours.close()


def test_a_passt_that_stops_at_once_is_reported_and_leaves_nothing(manager):
    def popen(argv, **kw):
        p = FakeProc(rc=1)
        p.stderr = type("E", (), {"read": lambda self: b"bind failed"})()
        return p
    with pytest.raises(testvm.TestVmError, match="bind failed"):
        testvm.start(_policy(_dev()), 1002, 2400, [], popen=popen, run=manager["run"])
    assert not testvm.STATE.exists() or json.loads(testvm.STATE.read_text())["sessions"] == []


def test_an_account_has_a_limited_number(manager, monkeypatch):
    testvm.save([testvm.Session(id=str(i), uid=1002, ssh_port=3000 + i, pid=4242 + i)
                 for i in range(testvm.MAX_PER_ACCOUNT)])
    manager["alive"].update(4242 + i for i in range(testvm.MAX_PER_ACCOUNT))
    with pytest.raises(testvm.TestVmError, match="at once"):
        testvm.start(_policy(_dev()), 1002, 2400, [], popen=manager["popen"], run=manager["run"])


def test_ended_sessions_leave_the_sets(manager):
    testvm.save([testvm.Session(id="gone", uid=1002, ssh_port=2222, pid=1)])
    assert testvm.prune(run=manager["run"]) == []
    assert any(c[1:3] == ["delete", "element"] for c in manager["nft"])


def test_turning_it_off_ends_the_accounts_sessions(manager):
    kept = testvm.Session(id="k", uid=1002, ssh_port=2222, pid=11)
    ended = testvm.Session(id="e", uid=1003, ssh_port=2300, pid=12)
    manager["alive"].update({11, 12})
    testvm.save([kept, ended])
    stopped = []
    real_run = manager["run"]

    def run(argv, **kw):
        if argv[:2] == ["systemctl", "stop"]:
            stopped.append(argv[2])
        return real_run(argv, **kw)

    testvm.apply(_policy(_dev()), run=run)
    assert stopped == [ended.unit]
    assert [s.id for s in testvm.load()] == ["k"]
    # the kept one is back in the freshly loaded sets
    assert ["nft", "add", "element", "inet", "kosher", "testvm_fwd", "{", "2222", ".",
            "1002", "}"] in manager["nft"]


def test_a_running_network_with_no_record_is_ended(manager):
    stopped = []
    real_run = manager["run"]

    def run(argv, **kw):
        if argv[:2] == ["systemctl", "list-units"]:
            return subprocess.CompletedProcess(
                argv, 0, "kosher-testvm-lost.scope loaded active running x\n"
                         "kosher-testvm-k.scope loaded active running y\n", "")
        if argv[:2] == ["systemctl", "stop"]:
            stopped.append(argv[2])
        return real_run(argv, **kw)

    manager["alive"].add(11)
    testvm.save([testvm.Session(id="k", uid=1002, ssh_port=2222, pid=11)])
    testvm.apply(_policy(_dev()), run=run)
    assert stopped == ["kosher-testvm-lost.scope"]


def test_the_record_outlives_a_restart_of_kosherd():
    # kosherd's RuntimeDirectory (/run/kosherd) is emptied when it stops
    service = (ROOT / "os-image/files/usr/lib/systemd/system/kosherd.service").read_text()
    assert "RuntimeDirectory=kosherd" in service
    assert not str(testvm.STATE).startswith("/run/kosherd/")


def test_only_the_owner_or_root_stops_one(manager):
    manager["alive"].add(11)
    testvm.save([testvm.Session(id="k", uid=1002, ssh_port=2222, pid=11)])
    with pytest.raises(testvm.TestVmError):
        testvm.stop(1003, "k", run=manager["run"])
    testvm.stop(1002, "k", run=manager["run"])
    assert testvm.load() == []


# ---- the command ---------------------------------------------------------------------

class FakeClient:
    def __init__(self):
        self.started = None

    def start_test_vm(self, ssh_port, host_ports, uid=-1):
        self.started = (ssh_port, list(host_ports), uid)
        a, b = socket.socketpair()
        self._keep = b
        return a.detach(), {"id": "s1"}

    def test_vm_status(self):
        return {"allowed": True, "available": True, "sessions": []}


def test_run_needs_the_placeholder(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_client", FakeClient)
    assert cli.main(["test-vm", "run", "--", "qemu-system-x86_64", "-m", "1G"]) == 2
    assert "{netfd}" in capsys.readouterr().err


def test_run_hands_qemu_the_socket(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(cli, "_client", lambda: client)
    seen = {}

    def execvpe(path, argv, env):
        seen.update(path=path, argv=argv, env=env)
        raise SystemExit(0)

    monkeypatch.setattr(cli.os, "execvpe", execvpe)
    with pytest.raises(SystemExit):
        cli.main(["test-vm", "run", "--ssh-port", "2300", "--host-port", "5078", "--",
                  "qemu-system-x86_64", "-netdev", "stream,id=n0,addr.type=fd,addr.str={netfd}"])
    assert client.started == (2300, [5078], -1)
    fd = seen["argv"][-1].rsplit("=", 1)[1]
    assert fd.isdigit() and "{netfd}" not in " ".join(seen["argv"])
    assert seen["env"]["KOSHER_TEST_VM_SESSION"] == "s1"


def test_status_quiet_is_an_exit_status(monkeypatch):
    monkeypatch.setattr(cli, "_client", FakeClient)
    assert cli.main(["test-vm", "status", "--quiet"]) == 0


# ---- the harness ----------------------------------------------------------------------

def test_the_shell_wrapper_falls_back_to_qemus_own_network(tmp_path):
    out = subprocess.run(
        [str(ROOT / "scripts/qemu-net.sh"), "2223", "--", "echo"],
        capture_output=True, text=True, env={"PATH": "/usr/bin:/bin",
                                            "KOSHER_TEST_VM_NETWORK": "off"})
    assert out.returncode == 0
    assert out.stdout.strip() == ("-netdev user,id=n0,hostfwd=tcp:127.0.0.1:2223-:22 "
                                  "-device virtio-net-pci,netdev=n0")
