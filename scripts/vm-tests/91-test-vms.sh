#!/usr/bin/env bash
# A KosherOS test machine's own network (#307).
#
# With "Test KosherOS in virtual machines" on, an account with developer
# tools may ask kosherd for a test machine's network: passt, as the
# kosher-testvm system user, on a socket QEMU takes. There is no QEMU in
# the image, so fake_guest.py stands in for the guest: it sends frames on
# the socket the way QEMU would and asks for a name, a connection, and so
# on. The checks are what the guest may reach (family DNS, the web at
# resolved addresses, the registry's host port) and may not (typed
# addresses, the home network, KosherOS's own services), that its traffic
# is not read by this computer's proxy, and that the session belongs to
# its account and ends when it should.
set -uo pipefail
. "$(dirname "$0")/lib.sh"

ensure_test_users
here="$(cd "$(dirname "$0")" && pwd)"
dev=wlkid
dev_uid=$(id -u "$dev")
other=nokid
ssh_port=2459
host_port=5079
had_tools=$(kosherctl get-policy 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); \
print(next((u.get('developer_tools', False) for u in d['users'] if u['uid'] == $dev_uid), False))")
# The suite's guest asks as the developer would, through kosherctl; root
# names the account, because a harness session has no seat to ask from.
guest() {
    timeout 60 kosherctl test-vm run --for-uid "$dev_uid" --ssh-port "$ssh_port" \
        --host-port "$host_port" -- python3 "$here/fake_guest.py" '{netfd}' "$@"
}
wait_for_dns >/dev/null 2>&1 || true

section "The switch"
check "kosher-testvm is a system user" 0 sh -c "[ \$(id -u kosher-testvm) -lt 1000 ]"
kctl developer-tools "$dev_uid" off >/dev/null
check_contains "it needs developer tools" "developer tools" kctl test-vms "$dev_uid" on
kctl developer-tools "$dev_uid" on >/dev/null
check_contains "without it, no network is given" "administrator" guest dns example.com
check "an administrator turns it on" 0 kctl test-vms "$dev_uid" on

section "What the guest reaches"
runuser -u "$dev" -- python3 -m http.server "$host_port" --bind 127.0.0.1 >/dev/null 2>&1 &
server=$!
sleep 1
out=$(guest dns example.com -- dns pornhub.com -- tcp 10.0.2.2 "$host_port" \
      -- tcp 10.0.2.2 8888 -- tcp 10.0.2.2 22 -- tcp 203.0.113.10 80 \
      -- tcp 192.168.1.1 80 -- tcp 1.1.1.1 443 2>&1)
mapfile -t r <<< "$out"
addr=${r[0]:-}
if [[ "$addr" =~ ^[0-9.]+$ ]] && [ "$addr" != 0.0.0.0 ]; then
    ok "a name resolves through the guest's DNS ($addr)"
else
    bad "example.com did not resolve in the guest: $out"
fi
assert_that "family DNS still blocks adult sites (${r[1]:-})" test "${r[1]:-}" = 0.0.0.0
assert_that "the developer's own host port is reachable at 10.0.2.2" test "${r[2]:-}" = open
assert_that "the search front end on loopback is not" test "${r[3]:-}" = refused
assert_that "nor this computer's SSH" test "${r[4]:-}" = refused
assert_that "a typed address nobody resolved is refused" test "${r[5]:-}" = refused
# Not this machine's own gateway: in a VM that is 10.0.2.2, which the guest
# knows as this computer's loopback.
assert_that "the home network is refused (192.168.1.1)" test "${r[6]:-}" = refused
assert_that "a DNS-over-HTTPS resolver's address is refused" test "${r[7]:-}" = refused
if [[ "$addr" =~ ^[0-9.]+$ ]] && [ "$addr" != 0.0.0.0 ]; then
    assert_that "a resolved address is reachable on 443" \
        test "$(guest tcp "$addr" 443 2>&1)" = open
fi
kill "$server" 2>/dev/null

section "Not read by this computer's proxy"
issuer=$(runuser -u kosher-testvm -- curl -sS --max-time 15 -v -o /dev/null https://example.com/ 2>&1 \
         | sed -n 's/.*issuer: //p' | head -1)
if [ -n "$issuer" ] && ! printf '%s' "$issuer" | grep -qi kosher; then
    ok "its HTTPS carries the site's own certificate ($issuer)"
else
    bad "its HTTPS was not the site's own: '${issuer:-no answer}'"
fi
check_contains "its DNS, even aimed elsewhere, is the family resolver's" "0.0.0.0" \
    runuser -u kosher-testvm -- dig +time=5 +short @8.8.8.8 pornhub.com

section "The session is its account's"
guest sleep 15 >/dev/null 2>&1 &
g=$!
for _ in $(seq 50); do
    nft list set inet kosher testvm_fwd 2>/dev/null | grep -q "$ssh_port . $dev_uid" && break
    sleep 0.1
done
check_contains "passt runs as kosher-testvm" "kosher-testvm" ps -o user:20= -C passt,passt.avx2
check_contains "its SSH port is in the owner's set" "$ssh_port . $dev_uid" \
    nft list set inet kosher testvm_fwd
check "the owner reaches the machine's SSH port" 0 \
    runuser -u "$dev" -- timeout 3 bash -c "exec 3<>/dev/tcp/127.0.0.1/$ssh_port"
check "another account does not" 1 \
    runuser -u "$other" -- timeout 3 bash -c "exec 3<>/dev/tcp/127.0.0.1/$ssh_port"
check_contains "a KosherOS service is never a host port" "KosherOS's own" \
    timeout 20 kosherctl test-vm run --for-uid "$dev_uid" --ssh-port 2460 --host-port 8888 \
        -- python3 "$here/fake_guest.py" '{netfd}' sleep 0
# kosherd restarting (an update, a deploy) leaves the session running,
# still its owner's and still known to kosherd.
systemctl restart kosherd
for _ in $(seq 50); do busctl status org.kosherlinux.Daemon1 >/dev/null 2>&1 && break; sleep 0.2; done
kosherctl get-policy >/dev/null 2>&1
check "a restart of kosherd leaves it running" 0 pgrep -x 'passt|passt.avx2'
check "and still closed to another account" 1 \
    runuser -u "$other" -- timeout 3 bash -c "exec 3<>/dev/tcp/127.0.0.1/$ssh_port"
kctl test-vms "$dev_uid" off >/dev/null
sleep 1
check "turning it off ends the running session" 1 pgrep -x 'passt|passt.avx2'
wait "$g" 2>/dev/null
check "and takes its port out of the owner's set" 1 \
    sh -c "nft list set inet kosher testvm_fwd | grep -q '$ssh_port . $dev_uid'"
check_contains "nothing is left running" '"sessions": \[\]' cat /run/kosher-testvm/sessions.json

section "A session ends with its guest"
kctl test-vms "$dev_uid" on >/dev/null
guest sleep 0.2 >/dev/null 2>&1
sleep 1
check "passt is gone when the guest closes the socket" 1 pgrep -x 'passt|passt.avx2'
check_contains "and the session with it" '"sessions": \[\]' cat /run/kosher-testvm/sessions.json

kctl test-vms "$dev_uid" off >/dev/null
[ "$had_tools" = True ] || kctl developer-tools "$dev_uid" off >/dev/null
report
