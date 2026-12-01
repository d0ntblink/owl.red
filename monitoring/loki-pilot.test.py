"""Cold restore and query test. Run only inside a loopback-only network namespace."""
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse

BINARY_HASH = "16b7d99cde375204912f33a3ab20b2e6e229128e8872e1693f12afc7e07bb67c"
DAY = 86400 * 10**9


def api(method, route, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", 13100, timeout=8)
    try:
        conn.request(method, route, body, {"Content-Type":"application/json"} if body else {})
        reply = conn.getresponse()
        return reply.status, reply.read(1024**2)
    finally:
        conn.close()


def start(binary, path, *, expiry=None):
    data = path/"data"
    data.mkdir(exist_ok=True)
    config = {"auth_enabled":False, "analytics":{"reporting_enabled":False},
              "server":{"http_listen_address":"127.0.0.1","http_listen_port":13100,
                        "grpc_listen_address":"127.0.0.1","grpc_listen_port":19096,"log_level":"warn"},
              "common":{"instance_addr":"127.0.0.1","path_prefix":str(data),"replication_factor":1,
                        "ring":{"kvstore":{"store":"inmemory"}},
                        "storage":{"filesystem":{"chunks_directory":str(data/"chunks"),"rules_directory":str(data/"rules")}}},
              "ingester":{"wal":{"dir":str(data/"wal"),"flush_on_shutdown":True}},
              # Backfilled fixture events can still be in the ingester when queried.
              "querier":{"query_ingesters_within":"168h"},
              "schema_config":{"configs":[{"from":"2024-01-01","store":"tsdb","object_store":"filesystem",
                                           "schema":"v13","index":{"prefix":"idx_","period":"24h"}}]},
              "limits_config":{"reject_old_samples":True,"reject_old_samples_max_age":"168h",
                               "retention_period":"168h","split_queries_by_interval":"0s"},
              "compactor":{"working_directory":str(data/"compactor"),"retention_enabled":True,
                           "delete_request_store":"filesystem"}}
    if expiry is not None:
        # Keep the seven-day policy fixed. Let a nine-day-old fixture enter storage
        # before starting the compactor, so a rejected write cannot count as expiry.
        config["limits_config"]["reject_old_samples_max_age"] = "240h"
        config["querier"]["query_ingesters_within"] = "0s"
        config["ingester"]["flush_check_period"] = "1s"
        config["ingester"]["wal"]["checkpoint_duration"] = "5s"
        config["compactor"].update(retention_enabled=expiry, compaction_interval="3s",
                                   apply_retention_interval="6s", retention_delete_delay="5s",
                                   retention_delete_worker_count=1)
    conf = path/"loki.json"
    conf.write_text(json.dumps(config))
    with (path/"runtime.log").open("ab") as log:
        p = subprocess.Popen([binary,"-config.file="+str(conf)], cwd=path, stdout=log, stderr=log,
                             env={"PATH":"/usr/bin:/bin","HOME":str(path),"GOMAXPROCS":"2","GOMEMLIMIT":"384MiB"})
    try:
        for _ in range(90):
            if p.poll() is not None:
                raise RuntimeError("fixture failed to start: " + (path/"runtime.log").read_text()[-1000:])
            try:
                if api("GET","/ready")[0]==200:
                    return p
            except OSError:
                pass
            time.sleep(.5)
        raise RuntimeError("fixture readiness timeout")
    except BaseException:
        stop(p)
        raise


def stop(p):
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=45)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            raise


def results(selector, lo, hi):
    query = urllib.parse.urlencode({"query":selector, "start":lo, "end":hi, "limit":1000, "direction":"forward"})
    status, data = api("GET","/loki/api/v1/query_range?"+query)
    if status != 200:
        raise RuntimeError(f"fixture query failed ({status}): {data[:220]!r}")
    return [int(json.loads(line)["seq"]) for stream in json.loads(data)["data"]["result"] for _,line in stream["values"]]


def verify(now):
    sel = '{source="fixture",service="firewall"}'
    checks = [(sel, now-7*DAY, now, list(range(7))),
              (sel+' | json | verdict="drop" | rule="policy-b"', now-DAY, now, [6]),
              (sel+' | json | interface="test0" | protocol="UDP" | dport="123" | src="192.0.2.1"', now-7*DAY, now, [0,2,4,6]),
              (sel, now-2*DAY+3600*10**9, now-2*DAY+7200*10**9, [])]
    samples = []
    for query,lo,hi,want in checks:
        for _ in range(5):
            t = time.monotonic()
            observed = results(query,lo,hi)
            if observed != want:
                raise ValueError(f"fixture query {query}: expected {want}, received {observed}")
            samples.append((time.monotonic()-t)*1000)
    return round(sorted(samples)[math.ceil(.95*len(samples))-1], 2)


def test_expiry(binary, work):
    now = time.time_ns()
    tenant_dir = work/"data/chunks/fake"
    def chunks():
        return {p for p in tenant_dir.rglob("*") if p.is_file()}
    def read(label):
        return results('{source="fixture",age="'+label+'"}', now-10*DAY, now)
    def write(label, stamp, seq):
        previous = chunks()
        payload = {"streams":[{"stream":{"source":"fixture","age":label},
                               "values":[[str(stamp),json.dumps({"seq":seq})]]}]}
        if api("POST","/loki/api/v1/push",json.dumps(payload))[0] != 204 or api("POST","/flush")[0] != 204:
            raise RuntimeError(f"fixture ingest or flush failed for {label}")
        for _ in range(50):
            new = chunks()-previous
            if len(new)==1 and read(label)==[seq]:
                return new.pop()
            time.sleep(.5)
        raise RuntimeError(f"cannot identify a readable flushed {label} chunk")
    p = start(binary,work,expiry=False)
    try:
        old = write("expired", now-9*DAY, 1)
        keep = write("retained", now-DAY, 2)
        if chunks() != {old,keep} or read("expired") != [1] or read("retained") != [2]:
            raise RuntimeError("retention positive controls failed")
        keep_digest = hashlib.sha256(keep.read_bytes()).digest()
        # Backdating a timestamp doesn't age its WAL record. Wait for eviction
        # and a *completed* checkpoint, not just for a flush acknowledgement.
        wal = work/"data/wal"
        def latest_checkpoint():
            return max((int(d.name.split(".")[1]) for d in wal.iterdir()
                        if d.is_dir() and re.fullmatch(r"checkpoint\.\d+",d.name)),default=-1)
        first_empty = None
        for _ in range(90):
            status, metrics = api("GET","/metrics")
            empty = status == 200 and re.search(rb"^loki_ingester_memory_chunks 0(?:\.0+)?$",metrics,re.M)
            if empty:
                seq = latest_checkpoint()
                if first_empty is not None and seq >= first_empty+2:
                    break
                if first_empty is None:
                    first_empty = seq
            else:
                first_empty = None
            time.sleep(.5)
        else:
            raise RuntimeError(f"source WAL never reached a settled checkpoint (first empty: {first_empty})")
    finally:
        stop(p)
    if p.returncode != 0:
        raise RuntimeError("unclean pre-retention shutdown")
    t = time.monotonic()
    p = start(binary,work,expiry=True)
    try:
        for _ in range(240):
            if p.poll() is not None or not keep.is_file():
                raise RuntimeError("lost server or in-policy control chunk")
            if not old.exists():
                break
            time.sleep(1)
        else:
            raise RuntimeError("out-of-policy chunk was not physically removed within trial limit")
        if chunks() != {keep} or hashlib.sha256(keep.read_bytes()).digest()!=keep_digest:
            raise RuntimeError("unexpected retained chunk state")
    finally:
        stop(p)
    if p.returncode != 0:
        raise RuntimeError("unclean post-retention shutdown")
    if old.exists():
        raise RuntimeError("expired object returned during graceful shutdown")
    p = start(binary,work,expiry=True)
    try:
        observed_old, observed_keep = read("expired"), read("retained")
        if old.exists() or observed_old != [] or observed_keep != [2]:
            raise RuntimeError(f"fresh reader: old object present={old.exists()}, "
                               f"expired query={observed_old}, retained query={observed_keep}")
        print(json.dumps({"retention_hours":168,"physically_deleted_chunks":1,
                          "unchanged_retained_chunks":1,"fresh_reader_verified":True,
                          "trial_elapsed_s":round(time.monotonic()-t,2)}))
    finally:
        stop(p)


def test_load(binary, work):
    cg = next(line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines() if line.startswith("0::"))
    budget = Path("/sys/fs/cgroup") / cg.lstrip("/")
    quota, period = (budget/"cpu.max").read_text().split()
    if quota == "max" or int(quota) > int(period) or int((budget/"memory.max").read_text()) > 512*1024**2:
        raise RuntimeError("run the replay under the documented cgroup limits")
    def counter(file, key):
        return int(dict(r.split() for r in (budget/file).read_text().splitlines())[key])
    now = time.time_ns()
    def measure(func):
        expr = f'sum({func}({{source="replay"}}[2h]))'
        q = urllib.parse.urlencode({"query":expr,"time":now})
        status, body = api("GET","/loki/api/v1/query?"+q)
        if status != 200:
            raise RuntimeError(f"receiver count failed ({status}): {body[:220]!r}")
        values = json.loads(body)["data"]["result"]
        return int(float(values[0]["value"][1])) if len(values)==1 else None
    expected, total_bytes, acknowledgements = 20000, 0, 0
    p = start(binary,work)
    try:
        cpu = counter("cpu.stat","usage_usec")
        throttled = counter("cpu.stat","throttled_usec")
        tick = time.monotonic()
        for start_at in range(0,expected,250):
            streams = [[], []]
            for i in range(start_at,start_at+250):
                # One hour of history plus a denser final ten minutes. All identifiers are fixtures.
                age = 3600-i if i<3000 else 600-(i-3000)*599/17000
                stamp = now-round(age*1e9)
                line = json.dumps({"seq":i,"rule":"fixture-"+str(i%7),"verdict":"drop" if i%7==0 else "accept",
                                   "interface":"test0","protocol":"UDP" if i%3==0 else "TCP",
                                   "src":"192.0.2."+str(1+i%240),"dst":"198.51.100.1","dport":443,
                                   "request":hashlib.sha256(str(i).encode()).hexdigest()[:16]},separators=(",",":"))
                streams[i%2].append([str(stamp),line])
                total_bytes += len(line.encode())
            request = {"streams":[{"stream":{"source":"replay","class":c},"values":v}
                                  for c,v in zip(("router-fixture","app-fixture"),streams)]}
            status, _ = api("POST","/loki/api/v1/push",json.dumps(request))
            if status != 204:
                raise RuntimeError(f"batch rejected ({status})")
            acknowledgements += 1
        ingest_s = time.monotonic()-tick
        if api("POST","/flush")[0] != 204:
            raise RuntimeError("receiver flush failed")
        for _ in range(30):
            if measure("count_over_time")==expected and measure("bytes_over_time")==total_bytes:
                break
            time.sleep(1)
        else:
            raise RuntimeError("receiver line or byte totals do not match sent payloads")
        timings = []
        for _ in range(10):
            t = time.monotonic()
            if measure("count_over_time") != expected:
                raise RuntimeError("repeat count drifted")
            timings.append((time.monotonic()-t)*1000)
        replay_cpu = counter("cpu.stat","usage_usec")-cpu
        replay_throttled = counter("cpu.stat","throttled_usec")-throttled
    finally:
        stop(p)
    if p.returncode != 0:
        raise RuntimeError("unclean stop after replay")
    stored = sum(f.stat().st_size for f in (work/"data").rglob("*") if f.is_file())
    p = start(binary,work)
    try:
        if (measure("count_over_time"),measure("bytes_over_time")) != (expected,total_bytes):
            raise RuntimeError("cold receiver counts diverged")
    finally:
        stop(p)
    if p.returncode != 0 or counter("memory.events","oom_kill") != 0:
        raise RuntimeError("unclean or OOM-killed fixture")
    print(json.dumps({"lines":expected,"message_bytes":total_bytes,"successful_batches":acknowledgements,
                      "ingest_s":round(ingest_s,3),"replay_and_query_cpu_s":round(replay_cpu/1e6,3),
                      "cgroup_throttled_s":round(replay_throttled/1e6,3),
                      "cgroup_peak_bytes":int((budget/"memory.peak").read_text()),
                      "query_p95_ms":round(sorted(timings)[math.ceil(.95*len(timings))-1],2),
                      "data_bytes_after_stop":stored,"reopen_counts_match":True}))


def main(binary, *, mode=None):
    if os.getuid()!=0 or Path("/proc/self/uid_map").read_text().split()[1] == "0":
        raise RuntimeError("use an unprivileged user namespace")
    links = json.loads(subprocess.check_output(["ip","-j","link","show"]))
    if {r["ifname"] for r in links} != {"lo"}:
        raise RuntimeError("refusing a network namespace with a non-loopback interface")
    with open(binary, "rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!=BINARY_HASH:
            raise ValueError("unexpected Loki binary")
    os.umask(0o077)
    binary = str(Path(binary).resolve())
    with tempfile.TemporaryDirectory(prefix="owl-loki-synthetic-") as work:
        work = Path(work)
        if mode=="--expiry":
            test_expiry(binary,work)
            return
        if mode=="--load":
            test_load(binary,work)
            return
        live, restored = work/"one", work/"two"
        live.mkdir()
        restored.mkdir()
        now = time.time_ns()
        values = [[str(now-(6-i)*DAY-300*10**9),json.dumps(
            {"seq":i,"rule":"policy-b" if i>=4 else "policy-a","interface":"test0","protocol":"UDP" if i%2==0 else "TCP",
             "verdict":"drop" if i%2==0 else "accept","src":"192.0.2.1","dst":"198.51.100.1","dport":123 if i%2==0 else 443})] for i in range(7)]
        p = start(binary,live)
        try:
            status, body = api("POST","/loki/api/v1/push",json.dumps({"streams":[{
                "stream":{"source":"fixture","service":"firewall"},"values":values}]}))
            if status!=204:
                raise RuntimeError(f"fixture push failed ({status}): {body[:180]!r}")
            flush_status, _ = api("POST","/flush")
            if flush_status != 204:
                raise RuntimeError(f"fixture flush failed ({flush_status})")
            for _ in range(25):
                if results('{source="fixture",service="firewall"}',now-7*DAY,now)==list(range(7)):
                    break
                time.sleep(1)
            before = verify(now)
        finally:
            stop(p)
        if p.returncode != 0:
            raise RuntimeError("unclean shutdown; not a qualified cold snapshot")
        t = time.monotonic()
        shutil.copytree(live/"data",restored/"data")
        size = sum(f.stat().st_size for f in (restored/"data").rglob("*") if f.is_file())
        p = start(binary,restored)
        try:
            after = verify(now)
            print(json.dumps({"events":7,"queries_per_run":20,"before_p95_ms":before,"restored_p95_ms":after,
                              "cold_snapshot_bytes":size,"recovery_through_checks_s":round(time.monotonic()-t,2)}))
        finally:
            stop(p)


if __name__=="__main__":
    if len(sys.argv) not in (2,3) or sys.argv[2:] not in ([],["--expiry"],["--load"]):
        sys.exit("usage: loki-pilot.test.py PINNED_BINARY [--expiry|--load]")
    main(sys.argv[1], mode=sys.argv[2] if len(sys.argv)==3 else None)
