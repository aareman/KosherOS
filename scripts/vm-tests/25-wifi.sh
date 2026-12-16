#!/usr/bin/env bash
# A hotel's or an airport's Wi-Fi sign-in page, through the filter (#352).
set -uo pipefail
. "$(dirname "$0")/lib.sh"

ensure_test_users
for pair in wifikid:filtered wifiadult:unfiltered; do
    user="${pair%%:*}"
    id "$user" >/dev/null 2>&1 || useradd -m "$user"
    kosherctl adopt "$user" "${pair#*:}" >/dev/null 2>&1
done
kctl set-mode "$(id -u wlkid)" whitelist >/dev/null
kctl set-mode "$(id -u nokid)" none >/dev/null
kctl set-mode "$(id -u dnskid)" dnsfilter >/dev/null
wait_for_dns
wait_for_proxy_as wifikid

in_policy() { kosherctl get-policy | grep -q "\"$1\""; }

section "Hotel Wi-Fi sign-in"
# The probe prints its own PASS and FAIL lines; count them here.
while IFS= read -r line; do
    case "$line" in
        "  PASS "*) ok "${line#  PASS }" ;;
        "  FAIL "*) bad "${line#  FAIL }" ;;
        *) printf '  %s\n' "$line" ;;
    esac
done < <(python3 "$(dirname "$0")/wifi_probe.py" wifikid dnskid wlkid wifiadult nokid 2>&1 \
         || echo "  FAIL the hotel probe finished with no failure of its own")

wait_for_dns
check "the ordinary internet works again afterwards" 0 fetch_as wifikid https://example.com
for user in wifikid wifiadult; do
    # Through kosherd: an account deleted with userdel alone stays in the
    # policy, and the next suite's new account gets its number and settings.
    python3 -c 'import sys; from kosherd.client import DaemonClient; DaemonClient().remove_user(int(sys.argv[1]))' \
        "$(id -u "$user")" >/dev/null
    check "$user is gone from the policy" 1 in_policy "$user"
done

report
