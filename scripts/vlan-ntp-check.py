"""Single read-only NTP exchange on each documented CT200 client interface."""

import json
import socket
import struct
import sys
import time


VLANS = (10, 20, 30, 40, 50)
SECOND = 1 << 32
MODULUS = 1 << 64


def timestamp(ns):
    seconds, fraction = divmod(ns, 1_000_000_000)
    return ((seconds + 2_208_988_800) * SECOND + fraction * SECOND // 1_000_000_000) % MODULUS


def delta(left, right):
    # Subtract in the current NTP era even when a pair straddles the wrap.
    return ((left - right + MODULUS // 2) % MODULUS - MODULUS // 2) / SECOND


def decode(data, sent, received):
    if len(data) < 48:
        raise ValueError("short NTP response")
    flags, stratum = data[:2]
    if flags & 7 != 4 or (flags >> 3) & 7 not in (3, 4):
        raise ValueError("not a supported NTP server response")
    if flags >> 6 == 3 or not 1 <= stratum <= 15:
        raise ValueError("server not synchronized or request refused")
    origin, arrival, departure = struct.unpack_from("!QQQ", data, 24)
    if origin != sent or not arrival or not departure or delta(departure, arrival) < 0:
        raise ValueError("invalid or uncorrelated NTP timestamps")
    offset = (delta(arrival, sent) + delta(departure, received)) * 500
    return {"stratum": stratum, "offset_ms": round(offset, 3)}


def probe(vlan):
    source, server = f"10.0.{vlan}.30", f"10.0.{vlan}.1"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(3)
        sock.bind((source, 0))
        sock.connect((server, 123))
        sent = timestamp(time.time_ns())
        sock.send(b"\x23" + bytes(39) + struct.pack("!Q", sent))
        data = sock.recv(2048)
        received = timestamp(time.time_ns())
    return {"vlan": vlan, "source": source, "server": server, **decode(data, sent, received)}


def main():
    failed = False
    for vlan in VLANS:
        try:
            print(json.dumps(probe(vlan)))
        except (OSError, ValueError) as error:
            print(json.dumps({"vlan": vlan, "error": str(error)}), file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
