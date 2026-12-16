"""Signing in to a hotel's Wi-Fi through the filter (#352): finding the page,
what is let through meanwhile, and for how long."""

import json
import re
import struct
from pathlib import Path

import pytest

from kosherd import access, dns, nft, wifiportal as wp
from kosherd.policy import Policy, UserPolicy
from kosherd.wifiwindow import Helper

ROOT = Path(__file__).resolve().parents[2]
FILES = ROOT / "os-image/files"
HOTEL_DNS = ["10.9.0.1"]


class Hotel:
    """A network: names -> addresses, and url -> answer. The computer's own
    resolver answers only once `online`."""

    def __init__(self, pages, names=None, online=False):
        self.pages, self.names, self.online = pages, names or {}, online
        self.asked = []

    def resolve(self, name, servers):
        if tuple(servers) == wp.OWN_RESOLVER:
            return "38.145.60.20" if self.online else ""
        self.asked.append(name)
        return self.names.get(name, "10.9.0.1")

    def fetch(self, url, address):
        if self.online and url == wp.CHECK_URL:
            return wp.Answer(200, body="OK\n")
        answer = self.pages.get(url)
        if answer is None:
            raise OSError("no route")
        return answer

    def find(self, servers=HOTEL_DNS, refused=lambda h: False):
        return wp.find(servers, resolve=self.resolve, fetch=self.fetch, refused=refused)


def redirect(to):
    return wp.Answer(302, location=to)


LOGIN = wp.Answer(200, body="""<form action="https://pay.example/go"><input name=room></form>
<link href="/style.css"><script src="//cdn.example/a.js"></script>
<a href="https://elsewhere.example/">Our hotel</a>""")


def test_a_redirect_is_followed_and_the_page_and_what_it_uses_are_named():
    hotel = Hotel({wp.CHECK_URL: redirect("http://login.hotel.example/?from=x"),
                   "http://login.hotel.example/?from=x": LOGIN})
    found = hotel.find()
    assert (found.state, found.url) == ("sign-in", "http://login.hotel.example/?from=x")
    # Not the address that was asked for, and not where a plain link goes.
    assert found.hosts == ["login.hotel.example", "pay.example", "cdn.example"]
    assert found.ports == []


@pytest.mark.parametrize("body", [
    '<meta http-equiv="Refresh" content="0; url=http://10.9.0.1:8080/in">',
    '<script>window.location.href = "http://10.9.0.1:8080/in";</script>',
    "<script>location.replace('http://10.9.0.1:8080/in')</script>",
])
def test_a_page_that_sends_the_browser_on_is_followed_to_its_own_port(body):
    hotel = Hotel({wp.CHECK_URL: wp.Answer(200, body=body),
                   "http://10.9.0.1:8080/in": LOGIN}, {"10.9.0.1": "10.9.0.1"})
    found = hotel.find()
    assert found.url == "http://10.9.0.1:8080/in"
    assert "10.9.0.1" in found.hosts and found.ports == [("10.9.0.1", 8080)]


def test_a_form_that_posts_to_another_port_works_too():
    hotel = Hotel({wp.CHECK_URL: wp.Answer(200, body='<form action="http://gw.example:8880/in">')},
                  {"gw.example": "10.9.0.7"})
    assert hotel.find().ports == [("10.9.0.7", 8880)]


def test_the_page_opens_at_the_first_redirect_and_later_hops_are_let_through():
    hotel = Hotel({wp.CHECK_URL: redirect("http://a.example/"),
                   "http://a.example/": redirect("https://b.example/in"),
                   "https://b.example/in": LOGIN})
    found = hotel.find()
    assert found.url == "http://a.example/"
    assert found.hosts[:2] == ["a.example", "b.example"]


def test_a_page_answered_in_place_keeps_the_checked_address():
    found = Hotel({wp.CHECK_URL: LOGIN}).find()
    assert found.url == wp.CHECK_URL and "fedoraproject.org" in found.hosts


def test_a_page_whose_certificate_kosherd_refuses_is_still_handed_to_the_person():
    """The window says what is wrong with it; kosherd only could not read on."""
    hotel = Hotel({wp.CHECK_URL: redirect("https://login.hotel.example/")})
    assert hotel.find().url == "https://login.hotel.example/"


def test_a_working_internet_connection_never_asks_the_networks_resolver():
    hotel = Hotel({}, online=True)
    assert hotel.find().state == "online"
    assert hotel.asked == []


def test_a_network_with_nothing_behind_it_is_not_a_sign_in():
    assert Hotel({}).find().state == "offline"


def test_a_redirect_loop_ends():
    assert Hotel({wp.CHECK_URL: redirect(wp.CHECK_URL)}).find().state == "sign-in"


@pytest.mark.parametrize("target", ["http://127.0.0.1:8888/", "http://localhost/", "ftp://x.example/",
                                    "javascript:alert(1)", "http://[bad/", "http://x.example:99999/"])
def test_the_network_cannot_point_at_this_computer_or_at_nothing(target):
    hotel = Hotel({wp.CHECK_URL: redirect(target)},
                  {"127.0.0.1": "127.0.0.1", "localhost": "127.0.0.1"})
    found = hotel.find()
    assert not {"127.0.0.1", "localhost"} & set(found.hosts)
    assert not any(a.startswith("127.") for a, _p in found.ports)


def test_a_name_refused_for_everybody_is_not_followed_nor_handed_on():
    hotel = Hotel({wp.CHECK_URL: redirect("http://refused.example/"),
                   "http://refused.example/": LOGIN})
    found = hotel.find(refused=lambda h: h == "refused.example")
    assert found.state == "offline" and found.hosts == []


def test_the_search_engines_stay_with_the_family_resolver():
    for names in dns.SAFESEARCH_CNAMES.values():
        assert all(wp.refused_for_everybody(name) for name in names)


def test_a_page_cannot_bring_along_any_number_of_names():
    body = "".join(f'<img src="http://h{i}.example/">' for i in range(200))
    assert len(Hotel({wp.CHECK_URL: wp.Answer(200, body=body)}).find().hosts) == wp.MAX_HOSTS


def test_the_dns_question_and_its_answer():
    query = wp.dns_query("login.hotel.example", 7)
    assert query[12:] == b"\x05login\x05hotel\x07example\x00\x00\x01\x00\x01"
    answer = struct.pack("!HHHHHH", 7, 0x8180, 1, 2, 0, 0) + query[12:] \
        + b"\xc0\x0c" + struct.pack("!HHIH", 5, 1, 60, 2) + b"\xc0\x0c" \
        + b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + bytes([10, 9, 0, 1])
    assert wp.dns_answer(answer, 7) == ["10.9.0.1"]
    assert wp.dns_answer(answer, 8) == []
    assert all(wp.dns_answer(answer[:n], 7) in ([], ["10.9.0.1"]) for n in range(len(answer)))


# -- what is put in force ------------------------------------------------------------

def test_only_the_named_hosts_go_to_the_networks_resolver():
    text = wp.render_servers(["login.hotel.example", "10.9.0.1", "bad/name\nserver=1.1.1.1"],
                             wp.checked_servers(["10.9.0.1", "127.0.0.1", "x\nserver=9.9.9.9"]))
    assert [l for l in text.splitlines() if not l.startswith("#")] == \
        ["server=/login.hotel.example/10.9.0.1"]


def test_every_resolver_reads_the_file_and_the_image_ships_it():
    for name in ("dnsmasq", "dnsmasq-open", "dnsmasq-dnsfilter"):
        assert f"servers-file={wp.SERVERS_PATH}" in \
            (FILES / f"etc/kosher/{name}.conf").read_text().splitlines()
    shipped = (FILES / str(wp.SERVERS_PATH).lstrip("/")).read_text()
    assert all(line.startswith("#") for line in shipped.splitlines())


def test_put_in_force_and_taken_away(tmp_path, monkeypatch):
    monkeypatch.setattr(wp, "SERVERS_PATH", tmp_path / "servers")
    monkeypatch.setattr(wp, "PROXY_PATH", tmp_path / "proxy.json")
    ran = []

    def run(args, **kw):
        ran.append((args, kw.get("input", "")))
        return type("R", (), {"returncode": 0, "stderr": ""})()

    def put(*a):
        ran.clear()
        wp.put_in_force(*a, write_file=lambda p, t: p.write_text(t), run=run, now=lambda: 1000)

    put(["a.example"], HOTEL_DNS, [("10.9.0.1", 8080)])
    assert json.loads(wp.PROXY_PATH.read_text()) == {"hosts": ["a.example"], "until": 1060}
    assert "10.9.0.1 . 8080 timeout 60s" in ran[0][1]
    assert len(ran) == 1 + len(wp.DNS_SERVICES)
    put(["a.example"], HOTEL_DNS, [])
    assert len(ran) == 1                       # renewed: the resolvers are left alone
    put([], [], [])
    assert "server=" not in wp.SERVERS_PATH.read_text()
    assert json.loads(wp.PROXY_PATH.read_text())["until"] == 0
    assert ran[0][1] == "flush set inet kosher portal4\n"


def test_name_only_accounts_have_a_page_on_another_port_read_too():
    policy = Policy(users=[UserPolicy(uid=1001, username="a", mode="whitelist"),
                           UserPolicy(uid=1002, username="b", mode="filtered")])
    rules = nft.render(policy, dns_uid=980, mitm_uid=979)
    ports = nft.mitm_ports(policy)
    assert re.search(rf"meta skuid .*1001.* ip daddr \. tcp dport @portal4 redirect to :{ports[1001]}\n", rules)
    assert rules.count("@portal4") == 1        # 1002 has every port read already


# -- for how long --------------------------------------------------------------------

class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def sign_in(state="sign-in"):
    clock, written, told = Clock(), [], []
    found = wp.Found(state, "http://login.example/", ["login.example"], [])
    s = wp.SignIn(write=lambda h, v, p: written.append(h), tell=told.append,
                  find=lambda servers, refused: found, clock=clock)
    return s, clock, written, told, found


def test_the_page_opens_once_and_everything_goes_when_the_internet_answers():
    s, clock, written, told, found = sign_in()
    assert s.check("/c/1", HOTEL_DNS) and s.check("/c/1", HOTEL_DNS)
    assert told == ["http://login.example/"]
    found.state = "online"
    assert not s.check("/c/1", HOTEL_DNS)
    assert told[-1] == "" and written[-1] == [] and not s.open


def test_leaving_the_network_closes_it():
    s, _clock, written, told, _found = sign_in()
    s.check("/c/1", HOTEL_DNS)
    assert not s.check("", [])
    assert told[-1] == "" and written[-1] == []


def test_the_time_is_counted_over_every_network():
    s, clock, written, told, _found = sign_in()
    s.check("/c/1", HOTEL_DNS)
    clock.now += wp.OPEN_SECONDS
    assert not s.check("/c/1", HOTEL_DNS)
    assert written[-1] == []
    assert not s.check("/c/renamed", HOTEL_DNS)
    clock.now += wp.BUDGET_SECONDS
    assert s.check("/c/renamed", HOTEL_DNS)


def test_a_quick_sign_in_leaves_time_for_the_next_one():
    s, clock, _written, _told, found = sign_in()
    s.check("/airport", HOTEL_DNS)
    clock.now += 120
    found.state = "online"
    s.check("/airport", HOTEL_DNS)
    found.state = "sign-in"
    assert s.check("/hotel", HOTEL_DNS)


def test_a_silent_moment_keeps_the_page_but_renews_nothing():
    s, _clock, written, _told, found = sign_in()
    s.check("/c/1", HOTEL_DNS)
    found.state = "offline"
    assert s.check("/c/1", HOTEL_DNS) and len(written) == 1


# -- the session's side --------------------------------------------------------------

class Window:
    ended = False

    def terminate(self):
        self.ended = True


def test_the_window_opens_closes_and_can_be_opened_again():
    opened, notices = [], []
    h = Helper(lambda url: opened.append(Window()) or opened[-1],
               lambda: notices.append(1) or 7)
    h.changed("")
    h.changed("http://login.example/")
    h.changed("http://login.example/")
    assert len(opened) == 1
    h.closed(opened[0])                         # the person closed it
    assert notices == [1]
    h.action(6, "open")
    assert len(opened) == 1                     # somebody else's notice
    h.action(7, "open")
    assert len(opened) == 2
    h.changed("")
    assert opened[1].ended
    h.closed(opened[1])
    assert notices == [1]                       # signed in: nothing more to say
    h.action(7, "open")
    assert len(opened) == 2


def test_any_account_may_ask_and_the_helper_is_shipped():
    assert access.ACTIONS["WifiSignIn"] in access.FREE_ACTIONS
    assert "ExecStart=/usr/bin/kosher-wifi-sign-in" in \
        (FILES / "usr/lib/systemd/user/kosher-wifi-sign-in.service").read_text()
    assert 'kosher-wifi-sign-in = "kosherd.wifiwindow:main"' in (ROOT / "kosherd/pyproject.toml").read_text()
    assert "--global enable kosher-wifi-sign-in.service" in (ROOT / "os-image/Containerfile").read_text()
