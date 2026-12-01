"""Validate local feed inputs for review. No fetch, lookup, publication or enforcement."""
import datetime as dt
import hashlib
import ipaddress
import json
import re
import sys
from pathlib import Path


LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
PROTECTED = ("owl.red", "localhost", "local", "home.arpa", "in-addr.arpa", "ip6.arpa")
DNS_UPSTREAMS = tuple(map(ipaddress.ip_address, ["1.1.1.1", "1.0.0.1"]))
TIME = dt.timezone.utc


def relevant(name, protected):
    return name == protected or protected.endswith("." + name)


def parse_domains(text):
    entries = set()
    modified = None
    for line in text.splitlines():
        if line.startswith("# Last modified: "):
            if modified is not None:
                raise ValueError("duplicate DNS timestamp")
            modified = dt.datetime.strptime(line[17:], "%d %b %Y %H:%M UTC").replace(tzinfo=TIME)
        if not line or line.startswith("#"):
            continue
        name = line.lower()
        if len(name) > 253 or "." not in name or not all(LABEL.fullmatch(s) for s in name.split(".")):
            raise ValueError("not a plain domain list")
        if name.split(".")[-1].isdigit() or name in entries:
            raise ValueError("IP literal or duplicate DNS entry")
        if any(relevant(name, p) or name.endswith("." + p) for p in PROTECTED):
            raise ValueError("internal or parent domain listed")
        entries.add(name)
    if not modified or not entries:
        raise ValueError("missing DNS metadata or empty list")
    return len(entries), modified


def parse_drop(text, family):
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not rows or not isinstance(rows[-1], dict) or rows[-1].get("type") != "metadata":
        raise ValueError("missing final DROP metadata")
    meta = rows.pop()
    if (not rows or type(meta.get("records")) is not int or len(rows) != meta["records"]
            or type(meta.get("timestamp")) is not int or not meta.get("copyright")
            or meta.get("terms") != "https://www.spamhaus.org/drop/terms/"):
        raise ValueError("empty, incomplete or unrecognized DROP metadata")
    nets = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("cidr"), str):
            raise ValueError("missing CIDR")
        net = ipaddress.ip_network(row["cidr"], strict=True)
        if (net.version != family or not net.is_global or net.is_multicast or
                net.prefixlen < (8 if family == 4 else 16) or any(addr in net for addr in DNS_UPSTREAMS)):
            raise ValueError("wrong family, non-public, too broad or protected network")
        nets.append(net)
    nets.sort()
    if any(a.overlaps(b) for a,b in zip(nets, nets[1:])):
        raise ValueError("overlapping or duplicate prefixes")
    return len(rows), dt.datetime.fromtimestamp(meta["timestamp"], TIME)


def preview(kind, data, now):
    if len(data) > 8 * 1024**2:
        raise ValueError("oversized feed")
    if kind == "dns-light":
        count, modified = parse_domains(data.decode())
    elif kind in ("drop-v4", "drop-v6"):
        count, modified = parse_drop(data.decode(), 4 if kind == "drop-v4" else 6)
    else:
        raise ValueError("unknown source")
    age = (now - modified).total_seconds()
    if age < -3600 or age > 7 * 86400:
        raise ValueError("future or stale publication")
    return {"source": kind, "entries": count, "sha256": hashlib.sha256(data).hexdigest(),
            "published": modified.isoformat(), "enforcement": False}


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: reputation-preview.py {dns-light|drop-v4|drop-v6} local-file")
    try:
        with Path(sys.argv[2]).open("rb") as f:
            print(json.dumps(preview(sys.argv[1], f.read(8 * 1024**2 + 1), dt.datetime.now(TIME))))
    except (OSError, ValueError, OverflowError):
        sys.exit("Feed unavailable or invalid; no policy generated")
