"""Source-local, bounded counts for exactly Gatus or the NAS PostgreSQL container."""
import datetime as dt
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
import sys

UTC = dt.timezone.utc
MAX_BYTES = 64 * 1024**2
MAX_LINE = 1024**2
STAMP = re.compile(rb"(\d{4}-\d\d-\d\d)T\d\d:\d\d:\d\d(?:\.\d{1,9})?Z")


def tally(stream, source, end, size=None):
    if source not in ("postgresql", "gatus"):
        raise ValueError("unapproved source")
    if size is not None and not 0 <= size <= MAX_BYTES:
        raise ValueError("snapshot size outside bound")
    start = end - dt.timedelta(days=7)
    days = {(start + dt.timedelta(days=i)).isoformat(): {"events": 0, "bytes": 0} for i in range(7)}
    before = after = False
    total = 0
    partial_tail = False
    while size is None or total < size:
        limit = MAX_LINE + 1 if size is None else min(MAX_LINE + 1, size-total)
        line = stream.readline(limit)
        if not line:
            if size is not None and total != size:
                raise ValueError("source truncated during measurement")
            break
        total += len(line)
        if total > MAX_BYTES or len(line) > MAX_LINE:
            raise ValueError("source exceeded measurement bound")
        if not line.endswith(b"\n"):
            partial_tail = True
            break
        if source == "gatus":
            timestamp, sep, payload = line.partition(b" ")
            if not sep:
                raise ValueError("missing timestamp boundary")
            count = len(payload)
        else:
            rec = json.loads(line)
            if rec["stream"] not in ("stderr", "stdout") or not isinstance(rec["log"], str):
                raise ValueError("unknown Docker record")
            timestamp = rec["time"].encode("ascii")
            count = len(rec["log"].encode())
        match = STAMP.fullmatch(timestamp)
        if not match:
            raise ValueError("unrecognized UTC timestamp")
        day = dt.date.fromisoformat(match[1].decode())
        before |= day < start
        after |= day >= end
        if start <= day < end:
            row = days[day.isoformat()]
            row["events"] += 1
            row["bytes"] += count
    return {"source": source, "days": days, "retained_records_before": before,
            "retained_records_after": after, "partial_final_record": partial_tail,
            "read_bytes": total}


def postgres(end):
    def docker(*args):
        return subprocess.check_output(["/usr/bin/docker", *args], stderr=subprocess.DEVNULL,
                                       timeout=8, text=True).strip()
    cid, driver, location = docker("inspect", "--type=container", "-f",
                                   "{{.Id}} {{.HostConfig.LogConfig.Type}} {{.LogPath}}", "postgresql").split()
    root = Path(docker("info", "--format", "{{.DockerRootDir}}"))
    path = root/"containers"/cid/(cid+"-json.log")
    if driver != "json-file" or not re.fullmatch(r"[a-f0-9]{64}", cid) or not root.is_absolute() or path != Path(location):
        raise ValueError("unexpected PostgreSQL log owner")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0:
            raise ValueError("unexpected file ownership")
        os.setgroups([])
        os.setresgid(65534, 65534, 65534)
        os.setresuid(65534, 65534, 65534)
        return tally(f, "postgresql", end, info.st_size)


def gatus(end):
    name = os.environ.get("GATUS_POD", "")
    if not re.fullmatch(r"gatus-[a-z0-9]{6,12}-[a-z0-9]{5}", name):
        raise ValueError("unexpected Gatus pod")
    auth = Path("/var/run/measure")
    ctx = ssl.create_default_context(cafile=str(auth/"ca.crt"))
    since = (end - dt.timedelta(days=8)).isoformat()+"T00:00:00Z"
    conn = http.client.HTTPSConnection("kubernetes.default.svc", 443, timeout=12, context=ctx)
    try:
        conn.request("GET", f"/api/v1/namespaces/gatus/pods/{name}/log?container=gatus&timestamps=true"
                     f"&sinceTime={since}&limitBytes={MAX_BYTES}", headers={
                         "Authorization": "Bearer "+(auth/"token").read_text().strip()})
        res = conn.getresponse()
        if res.status != 200:
            raise RuntimeError(f"source returned HTTP {res.status}")
        report = tally(res, "gatus", end)
        if report["read_bytes"] >= MAX_BYTES:
            raise ValueError("API byte limit reached; completeness unknown")
        return report
    finally:
        conn.close()


if __name__ == "__main__":
    if sys.argv[1:] not in (["postgresql"], ["gatus"]):
        sys.exit("expected one fixed source: postgresql or gatus")
    try:
        report = (postgres if sys.argv[1] == "postgresql" else gatus)(dt.datetime.now(UTC).date())
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        sys.exit(f"retained-log measurement unavailable ({type(exc).__name__}); no raw records exported")
    print(json.dumps(report))
