"""Offline stage of suricata-offline.test.sh; never install rules on a live sensor."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time


SOURCE = "https://rules.emergingthreats.net/open/suricata-7.0.10/emerging.rules.tar.gz"
HASH = "8722acd9d993c586f302258ab0b4a75980b689abfdf59c7532a7aa81f3f88e0f"
ALLOWED = {"emerging-dns.rules","emerging-icmp.rules"}


def runtime_budget(root):
    """Compare two native offline runs over the same ordinary DNS query/reply exchanges."""
    relative = next(s[3:] for s in Path("/proc/self/cgroup").read_text().splitlines() if s.startswith("0::"))
    group = Path("/sys/fs/cgroup") / relative.lstrip("/")
    quota, period = (group/"cpu.max").read_text().split()
    if quota == "max" or int(quota) > int(period) or int((group/"memory.max").read_text()) > 1024**3:
        raise ValueError("use a fresh user cgroup limited to one CPU and at most 1 GiB")
    fixture = root/"fixture"
    trace = fixture/"ordinary-dns.pcap"
    client, server = bytes([192,0,2,1]), bytes([192,0,2,53])
    question = b"\x07fixture\x04test\x00\x00\x01\x00\x01"
    answer = b"\xc0\x0c" + struct.pack("!HHIH",1,1,60,4) + bytes([192,0,2,44])
    exchanges = 10000
    with trace.open("xb") as f:
        f.write(struct.pack("<IHHIIII",0xa1b2c3d4,2,4,0,0,65535,1))
        for i in range(exchanges):
            for reply in (False, True):
                dns = struct.pack("!6H",i,0x8180 if reply else 0x0100,1,int(reply),0,0) + question + (answer if reply else b"")
                sport = 49152 + i % 1024
                udp = struct.pack("!4H",53 if reply else sport,sport if reply else 53,8+len(dns),0) + dns
                ip = struct.pack("!BBHHHBBH4s4s",0x45,0,20+len(udp),i,0,64,17,0,
                                 server if reply else client,client if reply else server)
                total = sum(struct.unpack("!10H",ip))
                while total >> 16:
                    total = (total & 65535) + (total >> 16)
                ip = ip[:10] + struct.pack("!H",total ^ 65535) + ip[12:]
                pkt = bytes.fromhex("0200000000020200000000010800") + ip + udp
                f.write(struct.pack("<IIII",1700000000+i//1000,(i%1000)*1000+int(reply),len(pkt),len(pkt)) + pkt)
    (fixture/"empty.rules").touch(exist_ok=False)
    results = {}
    for label, rules in (("empty","/fixture/empty.rules"),("vendor","/fixture/merged/suricata.rules")):
        out = root/("out-"+label)
        out.mkdir()
        usage = root.parent/("usage-"+label)
        cmd = ["unshare","-Urn","timeout","60","/usr/bin/time","-o",str(usage),"-f","%e %U %S %M",
               "prlimit","--as=2147483648","--cpu=30","--fsize=67108864","--",
               "chroot",str(root),"/usr/bin/suricata","--runmode","single","--init-errors-fatal",
               "--set","unix-command.enabled=no",
               "-c","/etc/suricata/suricata.yaml","-l","/"+out.name,"-S",rules,"-r","/fixture/ordinary-dns.pcap"]
        p = subprocess.run(cmd, capture_output=True, env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"})
        if p.returncode:
            logfile = out/"suricata.log"
            logs = (p.stderr+p.stdout).decode(errors="replace")
            if logfile.is_file():
                with logfile.open("rb") as stream:
                    stream.seek(max(0, logfile.stat().st_size-8192))
                    logs += "\n"+stream.read(8192).decode(errors="replace")
            diagnostics = [line[:320] for line in logs.splitlines()
                           if re.search(r"\b(?:error|warning|fatal|failed)\b|^(?:chroot|prlimit|timeout):", line, re.I)]
            raise RuntimeError(f"offline {label} replay failed ({p.returncode}): {diagnostics[-5:]}")
        counters = None
        alerts = 0
        dns_events = {}
        ids = {"query": set(), "answer": set()}
        with (out/"eve.json").open() as events:
            for line in events:
                row = json.loads(line)
                if row["event_type"] == "stats":
                    counters = row["stats"]
                if row["event_type"] == "dns":
                    kind = row["dns"]["type"]
                    dns_events[kind] = dns_events.get(kind, 0) + 1
                    if kind in ids:
                        ids[kind].add(row["dns"]["id"])
                alerts += row["event_type"] == "alert"
        packets = counters["decoder"]["pkts"] if counters else None
        dns_tx = counters["app_layer"]["tx"]["dns_udp"] if counters else None
        # This pin counts the request and response separately in app_layer.tx.dns_udp.
        if (packets != 2*exchanges or dns_tx != 2*exchanges or alerts
                or dns_events != {"query": exchanges, "answer": exchanges}
                or any(seen != set(range(exchanges)) for seen in ids.values())):
            raise RuntimeError(f"{label} replay: packet count={packets}, native DNS tx={dns_tx}, "
                               f"EVE event counts={dns_events}, alerts={alerts}; "
                               f"expected {exchanges} complete, distinct ordinary exchanges")
        elapsed, user, system, rss = usage.read_text().split()
        results[label] = {"packets":packets, "dns_exchanges":exchanges, "native_dns_tx":dns_tx, "alerts":alerts,
                          "elapsed_s":float(elapsed), "cpu_s":round(float(user)+float(system),3),
                          "peak_rss_kib":int(rss), "eve_bytes":(out/"eve.json").stat().st_size}
    print(json.dumps({"offline_dns_runtime":results, "trace_bytes":trace.stat().st_size}))


def main(root, archive):
    root = root.resolve()
    if not root.parent.name.startswith("owl-ids-fixture.") or root.name!="root" or root.parent.parent!=Path("/tmp"):
        raise ValueError("tool only operates in the parent test's disposable root")
    if archive.stat().st_size>32*1024**2:
        raise ValueError("oversized source")
    with archive.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!=HASH:
            raise ValueError("unreviewed rule revision")
    with tarfile.open(archive,mode="r:gz") as t:
        members=t.getmembers()
        if len(members)>200 or sum(m.size for m in members)>128*1024**2 or any(
                not (m.isfile() or m.isdir()) or Path(m.name).is_absolute() or ".." in Path(m.name).parts for m in members):
            raise ValueError("unexpected archive structure")
        files=[Path(m.name).name for m in members if m.isfile() and m.name.endswith(".rules")]
        if len(files)!=len(set(files)) or not ALLOWED.issubset(files):
            raise ValueError("missing or ambiguous rule categories")
        expected=set()
        for name in ALLOWED:
            for line in t.extractfile("rules/"+name).read().decode().splitlines():
                if not line or line.startswith("#"):
                    continue
                if not line.startswith("alert ") or re.search(r";\s*(lua|luajit|dataset|datarep)[:.]",line):
                    raise ValueError("unreviewed action or dependency")
                sid=re.search(r";\s*sid:(\d+);",line)
                if not sid or sid[1] in expected:
                    raise ValueError("invalid signature identity")
                expected.add(sid[1])
    work=root.parent
    data=root/"fixture/state"
    cache=data/"update/cache"
    cache.mkdir(parents=True)
    out=root/"fixture/merged"
    out.mkdir()
    # 1.2.7 uses MD5 solely to name the URL cache file. SHA-256 above pins the content.
    shutil.copyfile(archive, cache/(hashlib.md5(SOURCE.encode(),usedforsecurity=False).hexdigest()+"-emerging.rules.tar.gz"))
    env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","HOME":"/fixture","LC_ALL":"C"}
    cmd=["unshare","-Urn","timeout","90","chroot",str(root),"/usr/bin/python3","/usr/bin/suricata-update",
         "--offline","--no-reload","--no-test","--fail","--suricata-version","7.0.10",
         "-D","/fixture/state","-o","/fixture/merged","--url",SOURCE]
    for name in sorted(set(files)-ALLOWED):
        cmd.extend(["--ignore",name])
    proc=subprocess.run(cmd,cwd=work,capture_output=True,env=env)
    if proc.returncode:
        raise RuntimeError(f"offline native updater failed ({proc.returncode}): "+proc.stderr.decode(errors="replace")[-450:])
    rules=(out/"suricata.rules").read_text().splitlines()
    active=[l for l in rules if l and not l.startswith("#")]
    sids={m[1] for l in active if l.startswith("alert ") and (m:=re.search(r";\s*sid:(\d+);",l))}
    if sids!=expected or len(active)!=len(expected):
        raise ValueError("native merged set differs from approved enabled SIDs")
    start=time.monotonic()
    metric=work/"native-peak-kib"
    proc=subprocess.run(["unshare","-Urn","timeout","60","/usr/bin/time","-o",str(metric),"-f","%M",
                         "prlimit","--as=2147483648","--cpu=30","--fsize=8388608","--","chroot",str(root),
                         "/usr/bin/suricata","-T","--init-errors-fatal","-l","/out","-c","/etc/suricata/suricata.yaml",
                         "-S","/fixture/merged/suricata.rules"],capture_output=True,env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"})
    log=(proc.stdout+proc.stderr).decode(errors="replace")
    if proc.returncode or "Configuration provided was successfully loaded" not in log:
        # Never dump raw vendor rules or packet data.
        raise RuntimeError(f"native validation failed: rc={proc.returncode}, diagnostics="+
                           str(sorted(set(re.findall(r"(?:Error|Warning): ([\w-]+):",log)))))
    print(json.dumps({"updater":"1.2.7","engine":"7.0.10","source_sha256":HASH,"enabled_alert_rules":len(active),
                      "config_test_seconds":round(time.monotonic()-start,3),"config_test_peak_kib":int(metric.read_text()),
                      "production_write":False}))


if __name__=="__main__":
    if len(sys.argv) not in (3,4) or (len(sys.argv)==4 and sys.argv[3]!="--runtime-budget"):
        sys.exit("expected disposable root, reviewed rule archive, and optional --runtime-budget")
    root = Path(sys.argv[1])
    main(root, Path(sys.argv[2]))
    if len(sys.argv)==4:
        runtime_budget(root.resolve())
