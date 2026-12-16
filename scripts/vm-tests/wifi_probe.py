#!/usr/bin/env python3
"""A pretend hotel Wi-Fi, inside a disposable VM (#352).

The hotel is a network namespace joined through NetworkManager, so kosherd
learns of it the way it learns of a real one: a new main connection, whose own
resolver answers every name with the hotel's gateway, and nothing beyond it
answers at all until somebody signs in.

    wifi_probe.py FILTERED DNSFILTER WHITELIST UNFILTERED NONE   (user names)
    wifi_probe.py --hold SECONDS      only the hotel, to look at the window
"""

import os
import subprocess
import sys
import time

HOTEL, HOST = "10.99.7.1", "10.99.7.2"
PAGE = "http://login.hotel.test/in"
NETWORK = r"""
import http.server, socket, struct, threading
HOTEL = '%s'
signed_in = False

def dns():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((HOTEL, 53))
    while True:
        q, peer = s.recvfrom(4096)
        end = q.index(b'\0', 12) + 5
        a = q[end-4:end-2] == b'\0\1'
        s.sendto(q[:2] + struct.pack('!HHHHH', 0x8180, 1, int(a), 0, 0) + q[12:end]
                 + (b'\xc0\x0c' + struct.pack('!HHIH', 1, 1, 60, 4) + socket.inet_aton(HOTEL) if a else b''), peer)

class Page(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def answer(self, status, body, **headers):
        body = body.encode()
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        for k, v in headers.items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        host = self.headers.get('Host', '').split(':')[0]
        if signed_in and self.path == '/static/hotspot.txt':
            return self.answer(200, 'OK\n')
        if host != 'login.hotel.test':
            return self.answer(302, '', Location='http://login.hotel.test/in')
        self.answer(200, '''<!doctype html><title>Hotel</title><body style="font:18px sans-serif;margin:3em">
<h1>Welcome to the Test Hotel</h1><form method=post action="http://login.hotel.test:8880/go">
<p>Room number <input name=room autofocus><p><button>Connect</button></form>''')
    def do_POST(self):
        global signed_in
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        signed_in = True
        self.answer(200, 'You are connected')

threading.Thread(target=dns, daemon=True).start()
for port in (8880, 80):
    s = http.server.ThreadingHTTPServer((HOTEL, port), Page)
    threading.Thread(target=s.serve_forever).start()
""" % HOTEL

failed = 0


def run(*args, check=True, timeout=40):
    return subprocess.run(args, check=check, capture_output=True, text=True, timeout=timeout)


def report(ok, message, detail=""):
    global failed
    failed += not ok
    print(f"  {'PASS' if ok else 'FAIL'} {message}{f' ({detail})' if detail and not ok else ''}",
          flush=True)


def sign_in_url():
    out = run("gdbus", "call", "--system", "--dest", "org.kosherlinux.Daemon1", "--object-path",
              "/org/kosherlinux/Daemon1", "--method", "org.kosherlinux.Daemon1.Network.WifiSignIn",
              check=False)
    return out.stdout.strip().strip("(),'")


def wait_for(wanted, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if sign_in_url() == wanted:
            return True
        time.sleep(1)
    return False


def fetch(user, url, *more):
    return run("runuser", "-u", user, "--", "curl", "-sS", "--max-time", "10", *more, url,
               check=False)


def wired(on):
    """The machine's own way out, put aside while it is at the hotel: a laptop
    there has only the hotel's network. Its address stays, for ssh."""
    for line in run("nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device").stdout.splitlines():
        device, kind, state = line.split(":")[:3]
        if kind != "ethernet" or state != "connected":
            continue
        if on:
            run("nmcli", "device", "reapply", device, check=False)
        else:
            run("nmcli", "device", "modify", device, "ipv4.never-default", "yes",
                "ipv6.never-default", "yes", check=False)


def join(ns, host):
    peer = host + "p"
    run("ip", "netns", "add", ns)
    run("ip", "link", "add", host, "type", "veth", "peer", "name", peer)
    run("ip", "link", "set", peer, "netns", ns)
    run("ip", "-n", ns, "addr", "add", HOTEL + "/24", "dev", peer)
    run("ip", "-n", ns, "link", "set", peer, "up")
    run("ip", "-n", ns, "link", "set", "lo", "up")
    hotel = subprocess.Popen(["ip", "netns", "exec", ns, "python3", "-c", NETWORK])
    time.sleep(1)
    run("nmcli", "connection", "add", "type", "ethernet", "ifname", host, "con-name", ns,
        "autoconnect", "no", "ipv4.method", "manual", "ipv4.addresses", HOST + "/24",
        "ipv4.gateway", HOTEL, "ipv4.dns", HOTEL, "ipv4.route-metric", "1",
        "ipv6.method", "disabled")
    run("nmcli", "device", "set", host, "managed", "yes", check=False)
    run("nmcli", "--wait", "30", "connection", "up", ns)
    return hotel


def checks(filtered, dnsfilter, whitelist, unfiltered, none):
    report(wait_for(PAGE, 60), "the sign-in page is found", sign_in_url())
    for user, kind in ((filtered, "filtered"), (dnsfilter, "basic-protection"),
                       (whitelist, "approved-sites"), (unfiltered, "unfiltered")):
        got = fetch(user, PAGE)
        report("Room number" in got.stdout, f"the {kind} account opens it",
               (got.stdout[:200] + got.stderr).replace("\n", " "))
    report("Room number" not in fetch(none, PAGE).stdout, "the account with no internet does not")
    for user, kind in ((filtered, "filtered"), (dnsfilter, "basic-protection"),
                       (whitelist, "approved-sites")):
        report("Room number" not in fetch(user, f"http://{HOTEL}/in", "-H",
                                          "Host: 10.99.7.1").stdout,
               f"the {kind} account gets nothing else on the hotel's network")
        report(fetch(user, "http://other.hotel.test/", "-f").returncode != 0,
               f"the {kind} account gets no other name from the hotel")
    got = fetch(whitelist, "http://login.hotel.test:8880/go", "-d", "room=12")
    report("You are connected" in got.stdout, "the form is sent, on a port of its own",
           (got.stdout[:200] + got.stderr).replace("\n", " "))
    report(wait_for("", 60), "it is over once the internet answers")
    time.sleep(1)
    for user, kind in ((filtered, "filtered"), (dnsfilter, "basic-protection"),
                       (whitelist, "approved-sites")):
        report("Room number" not in fetch(user, PAGE, "--resolve", f"login.hotel.test:80:{HOTEL}").stdout,
               f"afterwards the page is shut to the {kind} account")
    left = run("nft", "list", "set", "inet", "kosher", "portal4").stdout
    report("8880" not in left, "nothing is left in the firewall", left)
    with open("/etc/kosher/wifi-sign-in.servers") as f:
        report("server=" not in f.read(), "nothing is left for the resolvers")


def main(argv):
    if os.geteuid() != 0:
        raise SystemExit("run only as root inside the test VM")
    ns, host = f"kosher-hotel-{os.getpid()}", f"ht{os.getpid() % 100000}"
    hotel = None
    try:
        wired(False)
        hotel = join(ns, host)
        if argv[0] == "--hold":
            time.sleep(int(argv[1]))
        else:
            checks(*argv)
    finally:
        run("nmcli", "connection", "delete", ns, check=False)
        if hotel is not None:
            hotel.kill()
        run("ip", "link", "del", host, check=False)
        run("ip", "netns", "del", ns, check=False)
        wired(True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
