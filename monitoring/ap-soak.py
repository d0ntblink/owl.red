"""Seven-day, credential-free AP management reachability campaign on CP2."""
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time


PERIOD = 300
SLOTS = 7 * 86400 // PERIOD
DB = Path("/var/lib/owl-ap-soak/samples.sqlite")
START = Path("/usr/local/lib/owl-ap-soak/start")


def ping(address):
    p = subprocess.run(["/usr/bin/ping", "-n", "-c", "1", "-W", "2", address],
                       capture_output=True, timeout=4)
    if p.returncode not in (0, 1):
        raise RuntimeError("ICMP probe unavailable")
    return p.returncode == 0


def observe():
    switch, ap = ping("10.0.10.2"), ping("10.0.10.107")
    r = subprocess.run(["/usr/bin/curl", "--disable", "--noproxy", "*", "--silent", "--fail",
                        "--max-time", "5", "--max-filesize", "32768", "--resolve", "gwn.owl.red:443:10.0.10.201",
                        "-H", "Content-Type: application/json", "--data", "{}", "https://gwn.owl.red/app/wizard/initial_info"],
                       capture_output=True, timeout=8)
    if r.returncode in (2, 3, 4):
        raise RuntimeError("controller probe unavailable")
    controller = False
    if r.returncode == 0:
        try:
            data = json.loads(r.stdout)
            controller = isinstance(data, dict) and type(data.get("retCode")) is int and data["retCode"] == 0
        except (ValueError, UnicodeError):
            pass  # An invalid application response is a failed readiness observation.
    return switch, ap, controller


def record(db, start, now, probe):
    slot = (now-start)//PERIOD
    if not 0 <= slot < SLOTS:
        return "outside-window"
    with db:
        db.execute("create table if not exists sample(slot integer primary key, at integer, sw integer, ap integer, ctl integer)")
        if db.execute("select 1 from sample where slot=?", (slot,)).fetchone():
            return "already-sampled"
        values = probe()
        db.execute("insert into sample values (?,?,?,?,?)", (slot,now,*values))
        return "recorded"


def summary(db, start, now):
    if now < start:
        raise ValueError("observer clock predates campaign")
    expected = min((now-start)//PERIOD+1, SLOTS)
    n, sw, ap, ctl, ap_only, last = db.execute(
        "select count(*),sum(sw),sum(ap),sum(ctl),sum(sw=1 and ap=0),max(at) from sample where slot < ?",
        (expected,)).fetchone()
    return {"start_utc":dt.datetime.fromtimestamp(start,dt.timezone.utc).isoformat(),
            "end_utc":dt.datetime.fromtimestamp(start+SLOTS*PERIOD,dt.timezone.utc).isoformat(),
            "window_elapsed":now>=start+SLOTS*PERIOD, "expected_so_far":expected, "samples":n,
            "unobserved_slots":expected-n, "seconds_since_last":None if last is None else now-last,
            "switch_replies":sw or 0, "ap_replies":ap or 0, "controller_ready":ctl or 0,
            "switch_up_ap_no_reply":ap_only or 0}


def finalize(db, start, now):
    if now < start + SLOTS * PERIOD:
        raise ValueError("campaign has not elapsed")
    with db:
        db.execute("begin immediate")
        db.execute("create table if not exists final_receipt(id integer primary key check(id=1), "
                   "start integer not null, body text not null)")
        saved = db.execute("select start,body from final_receipt where id=1").fetchone()
        if saved:
            if saved[0] != start:
                raise ValueError("receipt belongs to a different campaign")
            return json.loads(saved[1])
        invalid = db.execute(
            "select count(*) from sample where slot not between 0 and ? or at is null "
            "or at < ?+slot*? or at >= ?+(slot+1)*? or sw is null or sw not in (0,1) "
            "or ap is null or ap not in (0,1) or ctl is null or ctl not in (0,1)",
            (SLOTS-1, start, PERIOD, start, PERIOD)).fetchone()[0]
        if invalid:
            raise ValueError("invalid observations; refusing final receipt")
        result = summary(db, start, now)
        result["recorded_utc"] = dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat()
        result["scope"] = "wired management reachability only"
        result["coverage"] = "incomplete" if result["unobserved_slots"] else "complete"
        result["failed_checks"] = {key:result["samples"]-result[key]
                                   for key in ("switch_replies","ap_replies","controller_ready")}
        db.execute("insert into final_receipt values (1,?,?)", (start,json.dumps(result)))
        return result


def main(mode):
    os.umask(0o077)
    start = int(START.read_text().strip())
    now = int(time.time())
    if mode == "sample":
        if now >= start+SLOTS*PERIOD:
            with sqlite3.connect(DB.as_uri()+"?mode=rw", uri=True) as db:
                return finalize(db,start,now)
        if now < start:
            return {"result":"outside-window"}
        with sqlite3.connect(DB) as db:
            return {"result":record(db,start,now,observe)}
    if mode == "summary":
        with sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True) as db:
            return summary(db,start,now)
    if mode == "final":
        if now < start+SLOTS*PERIOD:
            raise SystemExit("Campaign has not elapsed; no final result.")
        with sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True) as db:
            exists = db.execute("select 1 from sqlite_master where type='table' and name='final_receipt'").fetchone()
            row = db.execute("select body from final_receipt where id=1 and start=?", (start,)).fetchone() if exists else None
            if not row:
                raise SystemExit("No recorded final result for this campaign.")
            return json.loads(row[0])
    raise ValueError("expected sample, summary or final")


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1])))
