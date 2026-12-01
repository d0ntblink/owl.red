"""Reconcile only Shield DNS-SD input; do not touch forwarding or portal sessions."""
import json
import subprocess
import sys

MARK = "owl-shield-nds-input"
TARGETS = ["10.0.30.1", "224.0.0.251"]
NFT = "/usr/sbin/nft"


def match(left, right):
    return {"match": {"op": "==", "left": left, "right": right}}


def field(proto, name):
    return {"payload":{"protocol":proto,"field":name}}


IIF = match({"meta":{"key":"iifname"}}, "br-guest")
PORT = match(field("udp","dport"), 5353)
ADDRS = match(field("ip","daddr"), {"set":TARGETS})
ALLOW = [{"counter":None},{"accept":None}]
LEASE = [IIF,match(field("ip","saddr"), "@technitium_leases"),ADDRS,PORT,*ALLOW]
BOOTSTRAP = [IIF,match(field("ip","saddr"),{"prefix":{"addr":"10.0.30.0","len":24}}),ADDRS,PORT,*ALLOW]
GENERATED = [[match(field("ip","daddr"), dest),PORT,*ALLOW] for dest in TARGETS]


def expr(row):
    return [{"counter":None} if "counter" in v else v for v in row["expr"]]


def guard(rules):
    if not rules or rules[0].get("comment")!="owl-shield-discovery" or expr(rules[0])!=LEASE:
        raise ValueError("Missing or changed lease-constrained local discovery guard")
    if expr(rules[-1]) != [IIF,{"drop": None}]:
        raise ValueError("Unexpected guest terminal guard")
    # Intermediate input rules may not override lease-gated mDNS for other sources.
    for r in rules[1:-1]:
        e = expr(r)
        if {"accept":None} not in e:
            continue
        subnet = match(field("ip","saddr"), {"prefix":{"addr":"10.0.30.0","len":24}})
        if e not in ([IIF,subnet,match(field("udp","dport"),{"set":[53,123]}),{"accept":None}],
                     [IIF,subnet,match(field("tcp","dport"),{"set":[53,2050]}),{"accept":None}]):
            raise ValueError("Unexpected additional local service allow")


def plan(rules, enabled):
    if not rules or expr(rules[-1]) != [{"counter":None},{"reject":{"type":"icmp","expr":"port-unreachable"}}]:
        raise ValueError("Missing native terminal reject")
    owned = []
    for r in rules:
        e = expr(r)
        for m in e:
            pred = m.get("match",{})
            if pred.get("left")==field("udp","dport") and (pred["op"]!="==" or type(pred["right"]) is not int):
                raise ValueError("Ambiguous native UDP match")
        if r.get("comment")==MARK or PORT in e:
            owned.append(r)
    if owned and not (
        (len(owned)==1 and owned[0].get("comment")==MARK and expr(owned[0])==BOOTSTRAP)
        or (len(owned)==2 and all(r.get("comment") is None for r in owned)
            and all(sum(expr(r)==expected for r in owned)==1 for expected in GENERATED))
    ):
        raise ValueError("Unexpected DNS-SD rule ownership")
    if any(type(r.get("handle")) is not int or r["handle"]<=0 for r in [*owned,rules[-1]]):
        raise ValueError("Invalid kernel handle")
    unchanged = [(r["handle"], r.get("comment"),expr(r)) for r in rules if r not in owned]
    if bool(owned)==enabled:
        return "", unchanged
    if enabled:
        command = (f'insert rule ip nds_filter ndsRTR position {rules[-1]["handle"]} iifname "br-guest" '
                   'ip saddr 10.0.30.0/24 ip daddr { 10.0.30.1, 224.0.0.251 } '
                   f'udp dport 5353 counter accept comment "{MARK}"\n')
    else:
        command = "".join(f'delete rule ip nds_filter ndsRTR handle {r["handle"]}\n' for r in owned)
    return command, unchanged


def chain(*args):
    p = subprocess.run([NFT,"-j","-a","list","chain",*args],check=True,capture_output=True,timeout=5)
    return [v["rule"] for v in json.loads(p.stdout)["nftables"] if "rule" in v]


def main(phase):
    if phase not in ("plan","repair","rollback"):
        raise ValueError("unknown phase")
    if phase!="rollback":
        guard(chain("inet","owl_portal_guard","input"))
    cmd, other = plan(chain("ip","nds_filter","ndsRTR"),phase!="rollback")
    if not cmd:
        print("unchanged")
        return
    subprocess.run([NFT,"-c","-f","-"],input=cmd.encode(),check=True,timeout=5)
    if phase=="plan":
        print("planned")
        return
    subprocess.run([NFT,"-f","-"],input=cmd.encode(),check=True,timeout=5)
    if plan(chain("ip","nds_filter","ndsRTR"),phase!="rollback") != ("",other):
        raise RuntimeError("native readback differs")
    print("changed")


if __name__=="__main__":
    main(sys.argv[1])
