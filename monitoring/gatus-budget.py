"""Finite native-Prometheus measurement. No alert routes, dashboards or remote write."""
import base64
import datetime as dt
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse

OWNED = Path("/usr/local/lib/owl-gatus-budget")
STATE = Path("/var/lib/owl-gatus-budget")
RUNTIME = Path("/run/owl-gatus-budget")
PIN = "fe90274df34154770b9455ab036555b602dccbea709be398b640e45eeed48f53"
PORT = 19094
PERIOD = 300
SLOTS = 7 * 86400 // PERIOD
UTC = dt.timezone.utc


def slot(start, now):
    return (now - start) // PERIOD


def store(db, bucket, evidence):
    if not 0 <= bucket < SLOTS:
        raise ValueError("outside observation window")
    with db:
        db.execute("insert into observations values (?,?) on conflict(bucket) do nothing",
                   (bucket, json.dumps(evidence)))


def summary(db, start, now):
    n = min(SLOTS, max(0, slot(start, now)+1))
    rows = [json.loads(body) for (body,) in db.execute(
        "select body from observations where bucket < ? order by bucket", (n,))]
    maxima = {k:max((r[k] for r in rows if r.get(k) is not None), default=None) for k in
              ("series","allocated_bytes","memory_peak_bytes","blocks","wal_bytes","scrape_seconds")}
    runs = {run:[row for row in rows if row["run"]==run] for run in {row["run"] for row in rows}}
    def observed_delta(group, name):
        windows = [[row[group][name] for row in receipts if name in row.get(group,{})]
                   for receipts in runs.values()]
        deltas = [values[-1]-values[0] for values in windows if len(values)>=2]
        return sum(deltas) if deltas else None
    return {"start_utc":dt.datetime.fromtimestamp(start, UTC).isoformat(),
            "end_utc":dt.datetime.fromtimestamp(start+SLOTS*PERIOD, UTC).isoformat(),
            "elapsed":now >= start+SLOTS*PERIOD, "expected_slots":n, "observed_slots":len(rows),
            "missing_slots":n-len(rows), "valid_scrape_observations":sum(r["valid_scrape"] for r in rows),
            "observed_process_runs":len(runs), "peaks":maxima,
            "observed_cpu_seconds":((cpu/1e6) if (cpu:=observed_delta("cpu","usage_usec")) is not None else None),
            "observed_compactions":observed_delta("native","prometheus_tsdb_compactions_total"),
            "observed_failed_compactions":observed_delta("native","prometheus_tsdb_compactions_failed_total"),
            "scope":"two Gatus client paths only; slots are checks, not individual scrapes"}


def disk(data):
    allocated = []
    for f in data.rglob("*"):
        try:
            if f.is_file():
                allocated.append((f, f.stat().st_blocks * 512))
        except FileNotFoundError:
            continue  # Compaction can remove a file between directory walk and stat.
    return (sum(v for _,v in allocated), sum(v for f,v in allocated if f.parent.name=="wal"),
            sum(f.name=="meta.json" for f,_ in allocated))


def collect(header, cg, data, run):
    def request(path):
        connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=4)
        try:
            connection.request("GET", path, headers={"Authorization":header})
            r = connection.getresponse()
            raw = r.read(256*1024+1)
            if r.status != 200 or len(raw)>256*1024:
                raise RuntimeError(f"local measurement API failed ({r.status})")
            return raw
        finally:
            connection.close()

    def vector(expr):
        result = json.loads(request("/api/v1/query?"+urllib.parse.urlencode({"query":expr})))
        if result.get("status") != "success" or result["data"]["resultType"] != "vector":
            raise RuntimeError("invalid native query result")
        return result["data"]["result"]

    def single(expr):
        rows = vector(expr)
        if len(rows)>1:
            raise RuntimeError("unexpected duplicate measurement series")
        return float(rows[0]["value"][1]) if rows else None

    up = single('up{job="gatus"}')
    post = single('scrape_samples_post_metric_relabeling{job="gatus"}')
    duration = single('scrape_duration_seconds{job="gatus"}')
    wanted_keys = {"client-paths_guest-portal","client-paths_homepage"}
    keys = {r["metric"]["key"] for r in vector('gatus_results_endpoint_success{job="gatus"}')}
    counter_keys = {r["metric"]["key"] for r in vector('gatus_results_total{job="gatus"}')}
    age = single('time() - timestamp(up{job="gatus"})')
    valid = (up==1 and age is not None and 0<=age<=65 and keys==counter_keys==wanted_keys and post in (4,5,6))
    stats = json.loads(request("/api/v1/status/tsdb?limit=1"))
    if stats.get("status") != "success":
        raise RuntimeError("TSDB status unavailable")
    wanted = {"prometheus_tsdb_compactions_total", "prometheus_tsdb_compactions_failed_total",
              "prometheus_tsdb_head_samples_appended_total", "prometheus_tsdb_wal_truncations_total"}
    native = {}
    for line in request("/metrics").decode().splitlines():
        parts = line.split()
        if len(parts)==2 and parts[0] in wanted:
            native[parts[0]] = float(parts[1])
    if "prometheus_tsdb_compactions_total" not in native:
        raise RuntimeError("native compaction counter unavailable")
    allocated, wal, blocks = disk(data)
    vfs = os.statvfs(data)
    if vfs.f_bavail*vfs.f_frsize < 4*1024**3 or allocated > 1024**3:
        raise RuntimeError("pilot disk budget exceeded")
    def counters(file):
        return {key:int(value) for key,value in (line.split() for line in (cg/file).read_text().splitlines())}
    return {"utc":int(time.time()),"run":run,"up":up,"valid_scrape":valid,"scrape_age_s":age,"selected_samples":post,
            "scrape_seconds":duration,"series":stats["data"]["headStats"]["numSeries"],
            "allocated_bytes":allocated,"wal_bytes":wal,"blocks":blocks,
            "memory_peak_bytes":int((cg/"memory.peak").read_text()),"cpu":counters("cpu.stat"),
            "memory_events":counters("memory.events"),"native":native}


def observe(start):
    import bcrypt
    data = STATE/"tsdb"
    now = int(time.time())
    if now < start:
        raise RuntimeError("clock predates fixed campaign")
    if slot(start,now) >= SLOTS:
        return
    data.mkdir(mode=0o700, exist_ok=True)
    binary = OWNED/"prometheus"
    with binary.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest() != PIN:
            raise ValueError("unexpected Prometheus binary")
    cg_rel = next(line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines() if line.startswith("0::"))
    cg = Path("/sys/fs/cgroup") / cg_rel.lstrip("/")
    # Only the supervisor can query the private loopback API. No reusable
    # secret on disk: the receiver sees a hash; the read token dies on exit.
    password = secrets.token_urlsafe(32).encode()
    header = "Basic "+base64.b64encode(b"fixture:"+password).decode()
    web = RUNTIME/"web.json"
    web.write_text(json.dumps({"basic_auth_users":{"fixture":bcrypt.hashpw(password,bcrypt.gensalt(6)).decode()}}))
    run = secrets.token_hex(8)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    with sqlite3.connect(STATE/"budget.sqlite") as db:
        db.execute("create table if not exists observations(bucket integer primary key, body text not null)")
        p = subprocess.Popen([binary,"--config.file="+str(OWNED/"scrape.yml"),"--web.config.file="+str(web),
                              "--web.listen-address=127.0.0.1:"+str(PORT),"--storage.tsdb.path="+str(data),
                              "--storage.tsdb.retention.time=7d","--storage.tsdb.retention.size=256MB",
                              "--query.max-concurrency=2","--query.max-samples=100000","--log.level=warn"])
        try:
            # Allow the first real 30-second scrape before recording a slot.
            stop.wait(36)
            while not stop.is_set() and (bucket:=slot(start,int(time.time()))) < SLOTS:
                if p.poll() is not None:
                    raise RuntimeError(f"scraper exited ({p.returncode})")
                evidence = collect(header,cg,data,run)
                store(db,bucket,evidence)
                stop.wait(max(1, start+(bucket+1)*PERIOD-time.time()+1))
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(15)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
                    raise
            web.unlink(missing_ok=True)
        if p.returncode != 0:
            raise RuntimeError(f"unclean scraper stop ({p.returncode})")


if __name__ == "__main__":
    os.umask(0o077)
    start = int((OWNED/"start").read_text())
    if sys.argv[1:] == ["run"]:
        observe(start)
    elif sys.argv[1:] == ["summary"]:
        with sqlite3.connect((STATE/"budget.sqlite").as_uri()+"?mode=ro", uri=True) as db:
            print(json.dumps(summary(db,start,int(time.time()))))
    else:
        sys.exit("expected run or summary")
