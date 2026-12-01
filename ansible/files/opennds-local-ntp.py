"""Reconcile one guest-local UDP service in openNDS's existing input chain."""
import json
import subprocess
import sys

NFT = "/usr/sbin/nft"
CHAIN = ["ip", "nds_filter", "ndsRTR"]
MARK = "owl-guest-local-ntp"


def match(proto, field, value):
    return {"match": {"op": "==", "left": {"payload": {"protocol": proto, "field": field}}, "right": value}}


EXPECTED = [match("ip", "daddr", "10.0.30.1"), match("udp", "dport", 123), {"counter": None}, {"accept": None}]


def normalized(rule):
    return [{"counter": None} if "counter" in e else e for e in rule["expr"]]


def transaction(rules, enabled):
    if not rules or normalized(rules[-1]) != [{"counter": None}, {"reject": {"type": "icmp", "expr": "port-unreachable"}}]:
        raise ValueError("Unexpected openNDS terminal verdict")
    owned = []
    for row in rules:
        expr = normalized(row)
        for item in expr:
            predicate = item.get("match", {})
            if predicate.get("left") == {"payload": {"protocol": "udp", "field": "dport"}}:
                if predicate.get("op") != "==" or type(predicate.get("right")) is not int:
                    raise ValueError("Unreviewed UDP port set, range or operator")
        if row.get("comment") == MARK or match("udp", "dport", 123) in expr:
            if expr != EXPECTED or row.get("comment") not in (None, MARK):
                raise ValueError("Unreviewed guest NTP rule")
            owned.append(row)
    if len(owned) > 1:
        raise ValueError("Duplicate guest NTP rules")
    if bool(owned) == enabled:
        return None
    handle = (rules[-1] if enabled else owned[0])["handle"]
    if type(handle) is not int or handle <= 0:
        raise ValueError("Invalid kernel handle")
    if enabled:
        return f'insert rule ip nds_filter ndsRTR position {handle} ip daddr 10.0.30.1 udp dport 123 counter accept comment "{MARK}"\n'
    return f"delete rule ip nds_filter ndsRTR handle {handle}\n"


def read_rules():
    response = subprocess.run([NFT, "-j", "-a", "list", "chain", *CHAIN], capture_output=True, check=True, timeout=5)
    return [obj["rule"] for obj in json.loads(response.stdout)["nftables"] if "rule" in obj]


def unrelated(rules):
    return [(r["handle"], r.get("comment"), normalized(r)) for r in rules if normalized(r) != EXPECTED]


def main(args):
    if len(args) != 1 or args[0] not in ("plan", "apply", "rollback"):
        raise ValueError("Expected plan, apply or rollback")
    phase = args[0]
    before = read_rules()
    batch = transaction(before, phase != "rollback")
    if batch is None:
        print("unchanged")
        return
    subprocess.run([NFT, "-c", "-f", "-"], input=batch.encode(), check=True, timeout=5)
    if phase == "plan":
        print("planned")
        return
    subprocess.run([NFT, "-f", "-"], input=batch.encode(), check=True, timeout=5)
    after = read_rules()
    if transaction(after, phase == "apply") is not None or unrelated(before) != unrelated(after):
        raise RuntimeError("Kernel readback differs from the scoped change")
    print("changed")


if __name__ == "__main__":
    main(sys.argv[1:])
