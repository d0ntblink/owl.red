"""Verify passive reload/inverse and syslog receipts only in the ISO fixture's isolated root."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import time


def main(root):
    root = root.resolve()
    if root.name != "root" or root.parent.parent != Path("/tmp") or not root.parent.name.startswith("owl-ids-fixture."):
        raise ValueError("expected the disposable signed-image fixture")
    links = json.loads(subprocess.check_output(["ip","-j","link"]))
    if (os.getuid()!=0 or Path("/proc/self/uid_map").read_text().split()[1]=="0" or
            {r["ifname"] for r in links}!={"lo"} or subprocess.check_output(["ip","route","show","default"])):
        raise ValueError("requires an unprivileged user namespace and no uplink")
    spec = importlib.util.spec_from_file_location("events", Path(__file__).resolve().parents[1]/"monitoring/suricata-events.py")
    events = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(events)
    fixture = root/"fixture"
    vendor = (fixture/"merged/suricata.rules").read_bytes()
    baseline = b"# empty fixture baseline\n"
    canary = (fixture/"test.rules").read_bytes()
    active = fixture/"active.rules"
    active.write_bytes(baseline)
    conf = fixture/"reload.yaml"
    # Keep package variables/classification; replace outputs with the same EVE
    # transport and event classes as the production pin. No packet/payload log.
    import yaml
    cfg = yaml.safe_load((root/"etc/suricata/suricata.yaml").read_bytes())
    cfg.update({"rule-files":["active.rules"],"default-rule-path":"/fixture","default-log-dir":"/out",
                "unix-command":{"enabled":"yes","filename":"/fixture/command.sock"},
                "outputs":[{"eve-log":{"enabled":True,"filetype":"syslog",
                                      "types":[{"alert":{"tagged-packets":True}},{"anomaly":{"enabled":True}}]}}]})
    conf.write_text("%YAML 1.1\n---\n"+yaml.safe_dump(cfg))
    for ip in ("192.0.2.1","192.0.2.2"):
        subprocess.run(["ip","addr","add",ip+"/32","dev","lo"],check=True)
    (root/"dev").mkdir(exist_ok=True)
    env = {"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/fixture"}
    with (fixture/"reload.log").open("wb") as log, socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as receiver, \
            socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as target:
        receiver.setsockopt(socket.SOL_SOCKET,socket.SO_PASSCRED,1)
        receiver.bind(str(root/"dev/log"))
        target.bind(("192.0.2.2",9999))
        target.settimeout(2)
        command = ["prlimit","--as=2147483648","--cpu=30","--fsize=8388608","--","chroot",str(root)]
        native = [*command,"/usr/bin/suricata","--runmode","single","--init-errors-fatal","-c","/fixture/reload.yaml"]
        proc = subprocess.Popen([*native,"--pcap=lo"],cwd=root.parent,env=env,stdout=log,stderr=log)
        def ctl(op, check=True):
            if op not in ("ruleset-stats","ruleset-reload-rules"):
                raise ValueError("unapproved fixture operation")
            p = subprocess.run([*command,"/usr/bin/suricatasc","-c",op,"/fixture/command.sock"],
                               capture_output=True,env=env,timeout=12)
            if p.returncode:
                if check:
                    raise RuntimeError(f"fixture command {op} failed ({p.returncode}): {p.stderr[-200:]!r}")
                return None
            reply = json.loads(p.stdout)
            if reply.get("return")!="OK":
                raise RuntimeError("native operation was not acknowledged")
            return reply["message"]
        def loaded(count):
            stats = ctl("ruleset-stats")
            if len(stats)!=1 or [stats[0][k] for k in ("rules_loaded","rules_failed","rules_skipped")] != [count,0,0]:
                raise RuntimeError(f"unexpected native loader counts (expected {count})")
        def swap(candidate, count):
            pending = fixture/"candidate.rules"
            pending.write_bytes(candidate)
            preflight = subprocess.run([*native,"-T","-S","/fixture/candidate.rules"], capture_output=True,env=env,timeout=15)
            if preflight.returncode:
                raise ValueError("candidate failed native preflight")
            pending.replace(active)
            ctl("ruleset-reload-rules")
            loaded(count)
        def send(message, port):
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as client:
                client.bind(("192.0.2.1",port))
                client.sendto(message,("192.0.2.2",9999))
            if target.recvfrom(100)!=(message,("192.0.2.1",port)):
                raise RuntimeError("ordinary fixture message did not reach sink")
        def receipts(seconds):
            stop = time.monotonic()+seconds
            result = []
            while time.monotonic()<stop:
                receiver.settimeout(max(.001,stop-time.monotonic()))
                try:
                    raw, anc, flags, _ = receiver.recvmsg(65536,socket.CMSG_SPACE(12))
                except TimeoutError:
                    break
                pids = [struct.unpack("3i",v)[0] for level,kind,v in anc if
                        level==socket.SOL_SOCKET and kind==socket.SCM_CREDENTIALS]
                if flags & (socket.MSG_TRUNC|socket.MSG_CTRUNC) or pids!=[proc.pid]:
                    raise RuntimeError("unexpected syslog producer or truncated datagram")
                at = raw.find(b"{")
                if at < 0:
                    continue
                kind, sid = events.project(raw[at:].rstrip(b"\0").decode())
                if kind in ("malformed","unreadable"):
                    raise RuntimeError("invalid native EVE syslog message")
                if kind=="alert":
                    result.append(sid)
            return result
        try:
            for _ in range(60):
                if proc.poll() is not None:
                    lines = (fixture/"reload.log").read_text(errors="replace").splitlines()
                    raise RuntimeError("isolated engine failed to start: "+str(lines[-5:]))
                if (fixture/"command.sock").exists() and ctl("ruleset-stats",False) is not None:
                    break
                time.sleep(.2)
            else:
                raise RuntimeError("isolated command socket not ready")
            loaded(0)
            send(b"owl-red-canary",53001)
            if receipts(1.2):
                raise RuntimeError("unexpected empty-engine alert")
            swap(vendor,40)
            vendor_hash = hashlib.sha256(active.read_bytes()).digest()
            try:
                swap(b"deliberately invalid fixture rule\n",40)
            except ValueError:
                pass
            else:
                raise RuntimeError("invalid candidate passed preflight")
            loaded(40)
            if hashlib.sha256(active.read_bytes()).digest()!=vendor_hash:
                raise RuntimeError("failed preflight changed the active file")
            swap(vendor+b"\n"+canary,41)
            send(b"owl-red-normal",53002)
            if receipts(1.2):
                raise RuntimeError("negative control alerted")
            send(b"owl-red-canary",53003)
            if receipts(2.0)!=[9000001]:
                raise RuntimeError("expected exactly one native syslog SID for the marker")
            swap(vendor,40)
            if hashlib.sha256(active.read_bytes()).digest()!=vendor_hash:
                raise RuntimeError("inverse did not restore the vendor bytes")
            send(b"owl-red-canary",53004)
            if receipts(1.2):
                raise RuntimeError("removed signature still emitted an alert")
            swap(baseline,0)
            if proc.poll() is not None:
                raise RuntimeError("reload replaced or stopped the engine")
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
        if proc.returncode:
            raise RuntimeError(f"unclean isolated engine stop ({proc.returncode})")
    print("PASS: one engine, loader 0/40/41/40/0; invalid candidate refused; one kernel-attributed syslog alert, none after inverse")


if __name__=="__main__":
    main(Path(sys.argv[1]))
