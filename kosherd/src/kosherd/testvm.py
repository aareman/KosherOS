"""A network of its own for a KosherOS test machine (#307).

Developing KosherOS on KosherOS means booting the OS under test in QEMU,
as the developer. With QEMU's own user-mode network every packet the guest
sends leaves as the developer's account, so it passes through the
developer's filter: the guest's TLS is inspected by the host's proxy as
well as its own, and protocols the proxy does not speak (Tailscale's
control connection) fail. The guest's filter cannot be tested that way.

An administrator can turn "Test KosherOS in virtual machines" on for an
account that has developer tools (UserPolicy.test_vms). That account may
then ask kosherd for a test machine's network: kosherd starts passt, the
user-mode network QEMU also uses through podman, as the kosher-testvm
system user, and hands the caller one end of a socket pair over D-Bus.
QEMU takes it as `-netdev stream,addr.type=fd`. What the guest sends
leaves as kosher-testvm, which the firewall (nft.TEST_VM_TCP_PORTS) gives:

- family DNS (the dnsfilter resolver), and connections only to addresses
  that resolver handed out: the web, mail and the git hosts' SSH;
- nothing on the home network or the tailnet, and on the host only DNS
  and the ports the developer named when starting the session (the
  pr-test registry), never a KosherOS service;
- no inspection: the guest's own filter is the one under test.

What this does not do is stop the developer from using the guest's
network for themselves. They are root in the guest, and any program they
run can be given the socket. That is the privilege the switch grants and
why it is an administrator's, guardian-gated decision; the family DNS and
the no-typed-addresses rule are what still hold.

A session ends when QEMU closes its end of the socket (passt exits with
its only client), when the developer stops it, after a day
(RuntimeMaxSec), when the switch is turned off (apply), and at shutdown.
Its forwarded SSH port belongs to its owner (the @testvm_fwd set); every
other account is refused on it. State is in /run, so nothing outlives a
restart.
"""

from __future__ import annotations

import json
import logging
import os
import pwd
import secrets
import socket
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import devenvproxy, nft
from . import syncthing as st

log = logging.getLogger(__name__)

SERVICE_USER = "kosher-testvm"
PASST = "/usr/bin/passt"
# Not in kosherd's RuntimeDirectory, which systemd empties whenever kosherd
# stops: the sessions outlive a restart of the daemon, so their record must.
STATE = Path("/run/kosher-testvm/sessions.json")
UNIT_PREFIX = "kosher-testvm-"
MAX_PER_ACCOUNT = 8
MAX_SECONDS = 24 * 3600
# The addresses QEMU's own user-mode network gives a guest, so a machine
# sees the same network either way: the harness's registry is 10.0.2.2.
GUEST_ADDRESS = "10.0.2.15"
GUEST_PREFIX = 24
GATEWAY = "10.0.2.2"
GUEST_DNS = "10.0.2.3"
GUEST_SSH_PORT = 22
LOWEST_PORT = 1024
STARTUP_SECONDS = 10.0

# KosherOS's own services on loopback, never a host port a guest may
# reach: the proxies, the search engine, the resolvers.
RESERVED_PORTS = frozenset({
    53, nft.MITM_PORT, nft.BUILDER_PORT, nft.SEARCH_PORT, nft.SEARCH_BACKEND_PORT,
    nft.OPEN_DNS_PORT, nft.DNSFILTER_DNS_PORT, nft.CHANNEL_SEARCH_PORT,
})
# One proxy listener per filtered account, from MITM_PORT_BASE up; each
# account's Syncthing page and listening port.
RESERVED_RANGES = ((nft.MITM_PORT_BASE, nft.MITM_PORT_BASE + 4096),
                   (st.GUI_PORT_BASE, st.GUI_PORT_BASE + st.PORT_SLOTS),
                   (st.LISTEN_PORT_BASE, st.LISTEN_PORT_BASE + st.PORT_SLOTS))

_lock = threading.RLock()


class TestVmError(Exception):
    """A test machine's network could not be given or was refused."""


@dataclass
class Session:
    id: str
    uid: int
    ssh_port: int
    host_ports: list[int] = field(default_factory=list)
    pid: int = 0
    started: float = 0.0

    @property
    def unit(self) -> str:
        return f"{UNIT_PREFIX}{self.id}.scope"

    def public(self) -> dict:
        """What the owner is told: no pid, nothing of anybody else's."""
        return {"id": self.id, "ssh_port": self.ssh_port,
                "host_ports": list(self.host_ports),
                "started": int(self.started),
                "ends": int(self.started + MAX_SECONDS)}


def service_uid() -> int | None:
    try:
        return pwd.getpwnam(SERVICE_USER).pw_uid
    except KeyError:
        return None


# -- state ---------------------------------------------------------------------

def load() -> list[Session]:
    try:
        doc = json.loads(STATE.read_text())
        return [Session(**s) for s in doc.get("sessions", [])]
    except FileNotFoundError:
        return []
    except (ValueError, TypeError, OSError) as e:
        log.warning("test machines: unreadable state, starting empty: %s", e)
        return []


def save(sessions: list[Session]) -> None:
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"sessions": [asdict(s) for s in sessions]}, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(STATE)


def _alive(session: Session, svc_uid: int | None) -> bool:
    """Is this session's passt still running? By pid, checked against
    the user it runs as, so a reused pid is not taken for it."""
    if session.pid <= 0 or svc_uid is None:
        return False
    try:
        status = Path(f"/proc/{session.pid}/status").read_text()
        comm = Path(f"/proc/{session.pid}/comm").read_text().strip()
    except OSError:
        return False
    uids = next((line.split()[1:] for line in status.splitlines()
                 if line.startswith("Uid:")), [])
    # Fedora's /usr/bin/passt runs passt.avx2 where the processor has it.
    return comm.startswith("passt") and str(svc_uid) in uids


# -- ports ---------------------------------------------------------------------

def listeners(paths=("/proc/net/tcp", "/proc/net/tcp6")) -> dict[int, set[int]]:
    """port -> the uids with a TCP socket listening on it, any address."""
    found: dict[int, set[int]] = {}
    for path in paths:
        try:
            lines = Path(path).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 8 or parts[3] != "0A":  # LISTEN
                continue
            port = int(parts[1].rsplit(":", 1)[1], 16)
            found.setdefault(port, set()).add(int(parts[7]))
    return found


def _reserved(port: int) -> bool:
    if port in RESERVED_PORTS:
        return True
    if any(lo <= port < hi for lo, hi in RESERVED_RANGES):
        return True
    # Every developer account's devenv proxy pair (devenvproxy.py).
    return devenvproxy.BASE <= port < devenvproxy.BASE + 2 * devenvproxy.SLOTS


def check_ports(uid: int, ssh_port: int, host_ports: list[int],
                sessions: list[Session], listening: dict[int, set[int]]) -> None:
    """Refuse a port that is not the caller's to use. TestVmError says why."""
    for port in [ssh_port, *host_ports]:
        if not isinstance(port, int) or not LOWEST_PORT <= port <= 65535:
            raise TestVmError(f"port {port}: use a port from {LOWEST_PORT} to 65535")
    if ssh_port in host_ports:
        raise TestVmError(f"port {ssh_port} cannot be both the machine's SSH and a host port")
    taken = {s.ssh_port for s in sessions}
    if ssh_port in taken or ssh_port in listening:
        raise TestVmError(f"port {ssh_port} is already in use")
    for port in host_ports:
        if _reserved(port):
            raise TestVmError(f"port {port} is one of KosherOS's own services")
        if port in taken:
            raise TestVmError(f"port {port} is another test machine's SSH")
        others = listening.get(port, set()) - {uid}
        if others:
            raise TestVmError(f"port {port} belongs to another account or service")


# -- the firewall's sets -------------------------------------------------------

def _nft(op: str, sessions: list[Session], run=subprocess.run) -> None:
    """Add or delete the sessions' elements in @testvm_ports, @testvm_fwd
    and @testvm_host. Deleting what is not there is not an error."""
    for s in sessions:
        cmds = [f"{op} element {nft.TABLE} testvm_ports {{ {s.ssh_port} }}",
                f"{op} element {nft.TABLE} testvm_fwd {{ {s.ssh_port} . {s.uid} }}"]
        cmds += [f"{op} element {nft.TABLE} testvm_host {{ {p} }}" for p in s.host_ports]
        for cmd in cmds:
            res = run(["nft", *cmd.split()], capture_output=True, text=True)
            if res.returncode != 0 and op == "add":
                raise TestVmError(f"the firewall refused the session: {res.stderr.strip()}")


# -- passt ---------------------------------------------------------------------

def passt_argv(session: Session, fd: int) -> list[str]:
    """passt for one guest, as kosher-testvm, on an already connected
    socket. Forwards only the guest's SSH, on loopback; the gateway is the
    host's loopback, which the firewall narrows to DNS and the session's
    host ports."""
    return [
        "systemd-run", "--scope", "--quiet", "--collect",
        f"--unit={session.unit}",
        f"--description=KosherOS test machine network for uid {session.uid}",
        f"--property=RuntimeMaxSec={MAX_SECONDS}",
        "--",
        PASST, "--foreground", "--one-off", "--quiet",
        "--runas", SERVICE_USER,
        "--fd", str(fd),
        "--address", GUEST_ADDRESS, "--netmask", str(GUEST_PREFIX),
        "--gateway", GATEWAY,
        "--map-host-loopback", GATEWAY,
        # passt skips a loopback resolver in resolv.conf, which is all
        # KosherOS has; the firewall sends this one to the family DNS.
        "--dns-forward", GUEST_DNS, "--dns", GUEST_DNS, "--dns-host", "127.0.0.1",
        "--tcp-ports", f"127.0.0.1/{session.ssh_port}:{GUEST_SSH_PORT}",
        "--udp-ports", "none",
    ]


def start(policy, uid: int, ssh_port: int, host_ports: list[int],
          *, popen=subprocess.Popen, run=subprocess.run,
          on_exit=None) -> tuple[Session, socket.socket]:
    """Start a test machine's network for `uid`. Returns the session and
    the caller's end of the socket pair, which the caller must close once
    it has been handed over."""
    if uid not in {u.uid for u in policy.test_vm_accounts()}:
        raise TestVmError("this account may not run test machines with their own network; "
                          "an administrator can turn it on under Developer tools")
    svc_uid = service_uid()
    if svc_uid is None:
        raise TestVmError(f"this KosherOS has no {SERVICE_USER} user")
    host_ports = sorted({int(p) for p in host_ports})
    with _lock:
        sessions = prune(run=run)
        mine = [s for s in sessions if s.uid == uid]
        if len(mine) >= MAX_PER_ACCOUNT:
            raise TestVmError(f"an account may have {MAX_PER_ACCOUNT} test machines running at once")
        check_ports(uid, int(ssh_port), host_ports, sessions, listeners())
        session = Session(id=secrets.token_hex(6), uid=uid, ssh_port=int(ssh_port),
                          host_ports=host_ports, started=time.time())
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            proc = popen(passt_argv(session, theirs.fileno()), pass_fds=(theirs.fileno(),),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE)
        except OSError as e:
            ours.close()
            raise TestVmError(f"passt could not be started: {e}") from e
        finally:
            theirs.close()
        session.pid = proc.pid
        try:
            _wait_listening(proc, session, svc_uid)
            _nft("add", [session], run=run)
        except TestVmError:
            ours.close()
            _end(session, run=run, proc=proc)
            raise
        sessions.append(session)
        save(sessions)
    threading.Thread(target=_reap, args=(proc, session, on_exit), daemon=True,
                     name=f"testvm-{session.id}").start()
    log.info("test machines: uid %d started %s (ssh %d, host ports %s)",
             uid, session.id, session.ssh_port, session.host_ports or "none")
    return session, ours


def _wait_listening(proc, session: Session, svc_uid: int) -> None:
    """Until passt, as kosher-testvm, listens on the SSH port: then it has
    dropped root and is serving. Its error if it exits first."""
    deadline = time.monotonic() + STARTUP_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            err = proc.stderr.read().decode(errors="replace").strip() if proc.stderr else ""
            raise TestVmError(f"passt stopped: {err[-400:] or f'exit {proc.returncode}'}")
        if svc_uid in listeners().get(session.ssh_port, set()):
            if proc.stderr:
                proc.stderr.close()
            return
        time.sleep(0.05)
    raise TestVmError("passt did not start in time")


def _reap(proc, session: Session, on_exit) -> None:
    proc.wait()
    with _lock:
        sessions = load()
        if any(s.id == session.id for s in sessions):
            _nft("delete", [session])
            save([s for s in sessions if s.id != session.id])
            log.info("test machines: %s of uid %d ended", session.id, session.uid)
    if on_exit:
        on_exit(session)


def _end(session: Session, run=subprocess.run, proc=None) -> None:
    """Stop one session's passt and take its ports out of the sets."""
    run(["systemctl", "stop", session.unit], capture_output=True, text=True)
    if proc is not None and proc.poll() is None:
        proc.kill()
        proc.wait()
    elif session.pid > 0 and _alive(session, service_uid()):
        try:
            os.kill(session.pid, 15)
        except OSError:
            pass
    _nft("delete", [session], run=run)


# -- the owner's view ----------------------------------------------------------

def prune(run=subprocess.run) -> list[Session]:
    """The sessions still running; the ended ones' ports leave the sets."""
    with _lock:
        sessions = load()
        svc_uid = service_uid()
        live = [s for s in sessions if _alive(s, svc_uid)]
        gone = [s for s in sessions if s not in live]
        if gone:
            _nft("delete", gone, run=run)
            save(live)
        return live


def sessions_of(uid: int) -> list[dict]:
    return [s.public() for s in prune() if s.uid == uid]


def stop(uid: int, session_id: str, run=subprocess.run) -> None:
    """End one of the caller's sessions; root may end anybody's."""
    with _lock:
        sessions = prune(run=run)
        match = [s for s in sessions if s.id == session_id and (uid == 0 or s.uid == uid)]
        if not match:
            raise TestVmError(f"no test machine network {session_id!r}")
        _end(match[0], run=run)
        save([s for s in sessions if s.id != session_id])


def _orphans(sessions: list[Session], run=subprocess.run) -> list[str]:
    """Running test machine networks with no record here: their record was
    lost (a hand-deleted file), so nobody could end them or guard their
    port."""
    res = run(["systemctl", "list-units", "--type=scope", "--plain", "--no-legend",
               f"{UNIT_PREFIX}*"], capture_output=True, text=True)
    known = {s.unit for s in sessions}
    units = [line.split()[0] for line in (res.stdout or "").splitlines() if line.strip()]
    return [u for u in units if u.startswith(UNIT_PREFIX) and u not in known]


def apply(policy, run=subprocess.run) -> None:
    """After every ruleset load: end the sessions of accounts no longer
    allowed them (the switch turned off, developer tools off, the account
    gone) and any running with no record, and put the rest back in the
    freshly emptied sets."""
    allowed = {u.uid for u in policy.test_vm_accounts()}
    with _lock:
        sessions = prune(run=run)
        for unit in _orphans(sessions, run=run):
            log.warning("test machines: ending %s, which has no record", unit)
            run(["systemctl", "stop", unit], capture_output=True, text=True)
        keep = []
        for s in sessions:
            if s.uid in allowed:
                keep.append(s)
            else:
                log.info("test machines: ending %s, uid %d is no longer allowed", s.id, s.uid)
                _end(s, run=run)
        if keep:
            try:
                _nft("add", keep, run=run)
            except TestVmError as e:
                log.error("test machines: %s", e)
        save(keep)
