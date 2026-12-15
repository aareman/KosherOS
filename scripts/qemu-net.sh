#!/usr/bin/env bash
# Run QEMU with a network, its SSH forwarded to 127.0.0.1:PORT.
#
#   scripts/qemu-net.sh PORT [--host-port P]... -- qemu-system-x86_64 ARGS...
#
# On a KosherOS computer whose administrator turned on "Test KosherOS in
# virtual machines" for this account (#307), the machine gets a network
# of its own from kosherd: family DNS, but this computer's filter does not
# read its traffic, so the guest's own filter is the one being tested.
# --host-port P lets the guest reach this computer's 127.0.0.1:P as
# 10.0.2.2:P. Anywhere else, or with KOSHER_TEST_VM_NETWORK=off, it is
# QEMU's user network, whose traffic is this account's.
set -euo pipefail

port=${1:?usage: qemu-net.sh PORT [--host-port P]... -- QEMU ARGS...}
shift
host_ports=()
while [ $# -gt 0 ] && [ "$1" != "--" ]; do
    case $1 in
        --host-port) host_ports+=(--host-port "$2"); shift 2 ;;
        *) echo "qemu-net.sh: unknown option $1" >&2; exit 2 ;;
    esac
done
[ "${1:-}" = "--" ] && shift
[ $# -gt 0 ] || { echo "qemu-net.sh: no QEMU command" >&2; exit 2; }

if [ "${KOSHER_TEST_VM_NETWORK:-auto}" != off ] && command -v kosherctl >/dev/null 2>&1 \
        && kosherctl test-vm status --quiet 2>/dev/null; then
    echo "network: the test machine's own (kosherctl test-vm)" >&2
    exec kosherctl test-vm run --ssh-port "$port" "${host_ports[@]}" -- "$@" \
        -netdev "stream,id=n0,server=off,addr.type=fd,addr.str={netfd}" \
        -device virtio-net-pci,netdev=n0
fi
exec "$@" -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$port-:22" -device virtio-net-pci,netdev=n0
