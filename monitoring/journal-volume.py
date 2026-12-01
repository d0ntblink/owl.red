"""Count seven complete UTC days on the source host. Never emit journal contents."""
import datetime as dt
import json
import subprocess
import sys


DAY = 86400
SOURCES = {"pve": ("pvestatd.service", "corosync.service"),
           "vyos": ("suricata.service", "chrony.service")}
FIREWALL_PREFIX = r"^\[ipv[46]-(INP|FWD|OUT)-filter-(default|[0-9]+)-[ADR]\]"


def tally(records, start):
    bins = [{"day": dt.datetime.fromtimestamp(start + i * DAY, dt.timezone.utc).date().isoformat(),
             "events": 0, "message_bytes": 0, "unknown_sizes": 0} for i in range(7)]
    for rec in records:
        idx = (int(rec["__REALTIME_TIMESTAMP"]) // 1_000_000 - start) // DAY
        if not 0 <= idx < 7:
            continue
        row = bins[idx]
        row["events"] += 1
        msg = rec.get("MESSAGE")
        if isinstance(msg, str):
            row["message_bytes"] += len(msg.encode("utf-8"))
        elif isinstance(msg, list) and all(type(x) is int and 0 <= x < 256 for x in msg):
            row["message_bytes"] += len(msg)
        else:
            row["unknown_sizes"] += 1
    return bins


def main(source):
    if source not in (*SOURCES, "vyos-firewall"):
        raise ValueError("expected pve, vyos or vyos-firewall")
    now = dt.datetime.now(dt.timezone.utc)
    end = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    start = end - 7 * DAY
    base = ["journalctl", "--quiet", "--no-pager", "--output=json"]
    def boundary(flag, value):
        p = subprocess.run([*base, "-n", "1", "--output-fields=__REALTIME_TIMESTAMP", f"{flag}=@{value}"],
                           capture_output=True, check=True, timeout=15)
        return any("__REALTIME_TIMESTAMP" in json.loads(line) for line in p.stdout.splitlines())
    bracket = boundary("--until", start - 1) and boundary("--since", end)
    units = SOURCES.get(source, ())
    select = (["--grep", FIREWALL_PREFIX, "_TRANSPORT=kernel"] if source == "vyos-firewall"
              else ["_SYSTEMD_UNIT=" + unit for unit in units])
    cmd = ["timeout", "60", *base, "--output-fields=MESSAGE", f"--since=@{start}", f"--until=@{end}", *select]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        bins = tally((json.loads(line) for line in proc.stdout), start)
        if proc.wait() != 0:
            raise RuntimeError("journal measurement failed; do not use partial counts")
    return {"source": source, "units": units, "journal_brackets_window": bracket,
            "days": bins}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("expected one source class")
    print(json.dumps(main(sys.argv[1])))
