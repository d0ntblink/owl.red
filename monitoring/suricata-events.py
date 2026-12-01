"""Counts only: EVE alerts and anomalies from the local native Suricata journal."""
import argparse
import collections
import json
import subprocess
import sys
import time


FIELDS = {"_SYSTEMD_UNIT":"suricata.service", "_EXE":"/usr/bin/suricata", "_TRANSPORT":"syslog"}
CAP = 5000


def project(message):
    if not isinstance(message, str) or len(message) > 65536:
        return "unreadable", None
    try:
        event = json.loads(message)
    except ValueError:
        return ("malformed" if message.lstrip().startswith("{") else "not_json"), None
    if not isinstance(event, dict):
        return "malformed", None
    if event.get("event_type") == "anomaly":
        return ("anomaly" if isinstance(event.get("anomaly"), dict) else "malformed"), None
    if event.get("event_type") != "alert":
        return "other", None
    alert = event.get("alert")
    if not isinstance(alert, dict):
        return "malformed", None
    sid = alert.get("signature_id")
    if type(sid) is not int or not 1 <= sid <= 0xffffffff:
        return "malformed", None
    return "alert", sid


def summarize(records, start, end, sid=None):
    counts = collections.Counter()
    signatures = collections.Counter()
    scanned = 0
    truncated = False
    for record in records:
        if scanned == CAP:
            truncated = True
            break
        scanned += 1
        if not isinstance(record, dict) or any(record.get(k) != v for k,v in FIELDS.items()):
            raise ValueError("unexpected journal producer")
        stamp = int(record["__REALTIME_TIMESTAMP"])
        if not start*1_000_000 <= stamp <= end*1_000_000:
            raise ValueError("journal entry outside query window")
        kind, signature = project(record.get("MESSAGE"))
        counts[kind] += 1
        if signature is not None and (sid is None or sid == signature):
            signatures[signature] += 1
    return {"start_unix":start, "end_unix":end, "records_read":scanned, "truncated":truncated,
            "alerts":counts["alert"], "anomalies":counts["anomaly"], "other":counts["other"],
            "not_json":counts["not_json"], "malformed":counts["malformed"], "unreadable":counts["unreadable"],
            "matched_alerts":sum(signatures.values()), "top_sids":signatures.most_common(10),
            "scope":"retained EVE syslog records only; not signature coverage or an enforcement verdict"}


def query(minutes, sid):
    selectors = [f"{k}={v}" for k,v in FIELDS.items()]
    journal = ["journalctl", "--quiet", "--no-pager", "-o", "json"]
    # A user without access to the system journal can otherwise receive a
    # successful, empty result. Verify one genuine producer marker first.
    marker = subprocess.run([*journal, "-n", "1", "--output-fields="+",".join(FIELDS), *selectors],
                            capture_output=True, check=True, timeout=8)
    producer = json.loads(marker.stdout) if marker.stdout.strip() else {}
    if not isinstance(producer, dict) or any(producer.get(k)!=v for k,v in FIELDS.items()):
        raise ValueError("no readable trusted producer marker; coverage unknown")
    end = int(time.time())
    start = end-minutes*60
    cmd = ["timeout", "20", *journal, "--reverse", "-n", str(CAP+1), f"--since=@{start}", f"--until=@{end}",
           "--output-fields=MESSAGE,"+",".join(FIELDS), *selectors]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        result = summarize((json.loads(line) for line in proc.stdout), start, end, sid)
        if proc.wait() != 0:
            raise RuntimeError("journal query failed; partial counts discarded")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, default=15)
    parser.add_argument("--sid", type=int)
    args = parser.parse_args()
    if not 1 <= args.minutes <= 1440 or args.sid is not None and not 1 <= args.sid <= 0xffffffff:
        parser.error("minutes must be 1..1440; SID must be 1..4294967295")
    try:
        print(json.dumps(query(args.minutes, args.sid)))
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"Native EVE query unavailable ({type(error).__name__}); no reliable result")
