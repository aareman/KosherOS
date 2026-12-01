#!/usr/bin/env python3
"""A pretend guest on a test machine's network (#307), for 92-test-vms.sh.

The image has no QEMU, so this stands in for one: it speaks QEMU's stream
framing (a 4-byte length, then an Ethernet frame) on the descriptor
`kosherctl test-vm run` hands it, and does just enough IPv4 to ask passt
for things the way a guest would.

    fake_guest.py FD dns NAME           the A record, or "none"
    fake_guest.py FD tcp ADDRESS PORT   "open", "refused" or "silent"

Several commands may follow each other, separated by "--"; each prints
one line. Nothing here is a network stack: one ARP, one DNS question, one
SYN per command.
"""

import os
import random
import select
import socket
import struct
import sys
import time

MAC = bytes.fromhex("525400123456")
ADDRESS = "10.0.2.15"
GATEWAY = "10.0.2.2"
DNS = "10.0.2.3"


def checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


class Guest:
    def __init__(self, fd: int):
        self.sock = socket.socket(fileno=fd)
        self.buf = b""
        self.gw_mac = b"\xff" * 6

    def send(self, frame: bytes) -> None:
        self.sock.sendall(struct.pack("!I", len(frame)) + frame)

    def frames(self, seconds: float):
        deadline = time.monotonic() + seconds
        while True:
            while len(self.buf) >= 4:
                n = struct.unpack("!I", self.buf[:4])[0]
                if len(self.buf) < 4 + n:
                    break
                frame, self.buf = self.buf[4:4 + n], self.buf[4 + n:]
                yield frame
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.sock], [], [], left)[0]:
                return
            data = self.sock.recv(65536)
            if not data:
                return
            self.buf += data

    def arp(self) -> None:
        body = struct.pack("!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, 1, MAC,
                           socket.inet_aton(ADDRESS), b"\0" * 6, socket.inet_aton(GATEWAY))
        self.send(b"\xff" * 6 + MAC + b"\x08\x06" + body)
        for f in self.frames(3):
            if f[12:14] == b"\x08\x06" and struct.unpack("!H", f[20:22])[0] == 2:
                self.gw_mac = f[22:28]
                return

    def ip(self, proto: int, dst: str, payload: bytes) -> None:
        header = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(payload),
                             random.randrange(65536), 0x4000, 64, proto, 0,
                             socket.inet_aton(ADDRESS), socket.inet_aton(dst))
        header = header[:10] + struct.pack("!H", checksum(header)) + header[12:]
        self.send(self.gw_mac + MAC + b"\x08\x00" + header + payload)

    def replies(self, proto: int, seconds: float):
        for f in self.frames(seconds):
            if f[12:14] != b"\x08\x00" or f[23] != proto:
                continue
            ihl = (f[14] & 0x0F) * 4
            yield socket.inet_ntoa(f[26:30]), f[14 + ihl:]

    def dns(self, name: str) -> str:
        qid = random.randrange(65536)
        q = struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0)
        q += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
        q += struct.pack("!HH", 1, 1)
        sport = random.randrange(20000, 60000)
        udp = struct.pack("!HHHH", sport, 53, 8 + len(q), 0) + q
        pseudo = socket.inet_aton(ADDRESS) + socket.inet_aton(DNS) + struct.pack("!BBH", 0, 17, len(udp))
        udp = udp[:6] + struct.pack("!H", checksum(pseudo + udp) or 0xFFFF) + udp[8:]
        self.ip(17, DNS, udp)
        for _src, seg in self.replies(17, 8):
            if struct.unpack("!H", seg[2:4])[0] != sport:
                continue
            msg = seg[8:]
            if struct.unpack("!H", msg[:2])[0] != qid:
                continue
            count = struct.unpack("!H", msg[6:8])[0]
            i = 12
            while msg[i]:
                i += msg[i] + 1
            i += 5
            for _ in range(count):
                if msg[i] & 0xC0 == 0xC0:
                    i += 2
                else:
                    while msg[i]:
                        i += msg[i] + 1
                    i += 1
                rtype, _cls, _ttl, rlen = struct.unpack("!HHIH", msg[i:i + 10])
                i += 10
                if rtype == 1 and rlen == 4:
                    return socket.inet_ntoa(msg[i:i + 4])
                i += rlen
            return "none"
        return "no answer"

    def tcp(self, dst: str, port: int) -> str:
        sport = random.randrange(20000, 60000)
        seq = random.randrange(2 ** 32)

        def segment(flags: int, seq_no: int, ack: int = 0) -> bytes:
            seg = struct.pack("!HHIIBBHHH", sport, port, seq_no, ack, 5 << 4, flags, 64240, 0, 0)
            pseudo = socket.inet_aton(ADDRESS) + socket.inet_aton(dst) + struct.pack("!BBH", 0, 6, len(seg))
            return seg[:16] + struct.pack("!H", checksum(pseudo + seg)) + seg[18:]

        self.ip(6, dst, segment(0x02, seq))
        for src, seg in self.replies(6, 8):
            if src != dst or struct.unpack("!H", seg[2:4])[0] != sport:
                continue
            flags = seg[13]
            if flags & 0x12 == 0x12:
                self.ip(6, dst, segment(0x04, seq + 1))
                return "open"
            if flags & 0x04:
                return "refused"
        return "silent"


def main(argv: list[str]) -> int:
    guest = Guest(int(argv[0]))
    guest.arp()
    rest = argv[1:]
    while rest:
        cmd, rest = rest, []
        if "--" in cmd:
            i = cmd.index("--")
            cmd, rest = cmd[:i], cmd[i + 1:]
        if cmd[0] == "dns":
            print(guest.dns(cmd[1]), flush=True)
        elif cmd[0] == "tcp":
            print(guest.tcp(cmd[1], int(cmd[2])), flush=True)
        elif cmd[0] == "sleep":
            time.sleep(float(cmd[1]))
        else:
            print(f"unknown command {cmd[0]}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
