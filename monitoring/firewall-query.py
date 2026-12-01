"""Read-only, bounded query over structured VyOS firewall journal messages."""
import argparse
import collections
import datetime as dt
import ipaddress
import json
import re
import subprocess
import sys


TAG = re.compile(r"^\[(ipv[46])-(INP|FWD|OUT)-filter-(default|\d+)-([ADR])\]\s*")
VERDICTS = {"A": "accept", "D": "drop", "R": "reject"}
CAP = 5000


def event(item):
    msg = item.get("MESSAGE")
    if item.get("_TRANSPORT") != "kernel" or not isinstance(msg, str) or not (tag := TAG.match(msg)):
        return None
    fields = dict(re.findall(r"(?:^| )([A-Z]+)=([^ ]*)", msg[tag.end():]))
    try:
        src, dst = (ipaddress.ip_address(fields[k]) for k in ("SRC", "DST"))
        if src.version != dst.version or src.version != int(tag[1][-1]):
            return None
        stamp = int(item["__REALTIME_TIMESTAMP"])
        if stamp < 0:
            return None
        proto = fields["PROTO"]
        if not re.fullmatch(r"[A-Za-z0-9-]{1,16}", proto):
            return None
        ports = {label: int(fields[k]) if k in fields else None for label,k in (("sport","SPT"),("dport","DPT"))}
        if any(p is not None and not 0 <= p <= 65535 for p in ports.values()):
            return None
        return {"utc": dt.datetime.fromtimestamp(stamp/1e6, dt.timezone.utc).isoformat(),
                "src": str(src), "dst": str(dst), "in": fields.get("IN", ""), "out": fields.get("OUT", ""),
                "protocol": proto.upper(), "chain": tag[2], "rule": tag[3], "verdict": VERDICTS[tag[4]], **ports}
    except (ValueError, KeyError, OverflowError, OSError):
        return None


def matches(row, f):
    return (all(value is None or row[k] == value for k,value in f.items() if k != "interface")
            and (not f.get("interface") or f["interface"] in (row["in"], row["out"])))


def query(minutes, end, filters, show, limit):
    stop = int(end.timestamp())
    start = stop - minutes*60
    # Match the trusted producer independently of the text supplied by an application.
    cmd = ["timeout", "20", "journalctl", "--quiet", "--no-pager", "--reverse", "-n", str(CAP+1),
           f"--since=@{start}", f"--until=@{stop}", "--grep", r"^\[ipv[46]-(INP|FWD|OUT)-filter-",
           "-o", "json", "--output-fields=MESSAGE,_TRANSPORT", "_TRANSPORT=kernel"]
    counts = collections.Counter()
    result = {"since":start, "until":stop, "candidates":0, "unparsed":0, "matched":0, "truncated":False}
    if show:
        result["rows"] = []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        for line in proc.stdout:
            if result["candidates"] == CAP:
                result["truncated"] = True
                continue
            result["candidates"] += 1
            row = event(json.loads(line))
            if row is None:
                result["unparsed"] += 1
            elif matches(row, filters):
                result["matched"] += 1
                counts[row["verdict"]] += 1
                if show and len(result["rows"]) < limit:
                    result["rows"].append(row)
        rc = proc.wait()
        # journalctl --grep returns 1 for no matches. Other read failures must not look healthy.
        if rc != 0:
            raise RuntimeError(f"journal query returned {rc}; no reliable result")
    result["verdicts"] = dict(counts)
    result["scope"] = "locally logged firewall events only"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, default=15)
    parser.add_argument("--until", help="UTC end of window, YYYY-MM-DDTHH:MM:SSZ")
    for k in ("src", "dst"):
        parser.add_argument("--"+k, type=lambda s: str(ipaddress.ip_address(s)))
    parser.add_argument("--protocol", type=str.upper)
    parser.add_argument("--interface")
    parser.add_argument("--chain", choices=("INP","FWD","OUT"))
    parser.add_argument("--rule")
    parser.add_argument("--verdict", choices=VERDICTS.values())
    for k in ("sport","dport"):
        parser.add_argument("--"+k, type=int)
    parser.add_argument("--show", action="store_true", help="display selected connection fields locally")
    parser.add_argument("--limit", type=int, default=10)
    args = vars(parser.parse_args())
    minutes, until = args.pop("minutes"), args.pop("until")
    show, limit = args.pop("show"), args.pop("limit")
    if not 1 <= minutes <= 1440 or not 1 <= limit <= 100:
        parser.error("window must be 1..1440 minutes and row limit 1..100")
    if any(p is not None and not 0 <= p <= 65535 for p in (args["sport"], args["dport"])):
        parser.error("port outside 0..65535")
    end = dt.datetime.strptime(until, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc) if until else dt.datetime.now(dt.timezone.utc)
    print(json.dumps(query(minutes, end, args, show, limit)))


if __name__ == "__main__":
    main()
