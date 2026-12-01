"""Isolated decision lifecycle and optional SSH file-parser qualification; no enforcement."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import time


def install_parser_fixture(work, inputs):
    archive = inputs/"release.tgz"
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != "6e0b2add0ff3231dca3db7146834d7fea028215b915e2da39ebe30fc9f11436f":
            raise ValueError("unexpected CrowdSec release")
    (work/"patterns").mkdir()
    with tarfile.open(archive, "r:gz") as release:
        for item in release:
            name = re.fullmatch(r"crowdsec-v1\.8\.2/config/patterns/([a-z0-9_-]+)", item.name)
            if name and item.isfile() and item.size <= 1024**2:
                with release.extractfile(item) as src:
                    (work/"patterns"/name[1]).write_bytes(src.read())
    for stage, name, pin in (
        ("s00-raw", "syslog-logs", "6b4d9420455e79da328a9bec07ee8ee663f49b91a996e8991411db41a7294ed0"),
        ("s01-parse", "sshd-logs", "85d39fd91a63ade7d37249b53fc9ba14bb354e6437ef30de6b8769f954ee75ca"),
    ):
        data = (inputs/(name+".yaml")).read_bytes()
        if hashlib.sha256(data).hexdigest() != pin:
            raise ValueError("unexpected SSH parser revision")
        dest = work/"parsers"/stage
        dest.mkdir(parents=True)
        (dest/(name+".yaml")).write_bytes(data)
    (work/"scenarios").mkdir()


def verify_parser(bindir, work, cfg, env):
    for event, expected in (
        ("Disconnected from 192.0.2.23 port 48000 [preauth]", ["192.0.2.23"]),
        ("Accepted publickey for fixture from 192.0.2.24 port 48001 ssh2: ED25519 SHA256:fixture", []),
    ):
        sample = work/"fixture.syslog"
        sample.write_text("Dec  1 04:00:01 fixture sshd-session[321]: "+event+"\n")
        proc = subprocess.run([bindir/"cscli", "-c", cfg, "--color", "no", "explain", "-v",
                               "--crowdsec", bindir/"crowdsec", "--type", "syslog", "--file", sample],
                              cwd=work, env={**env, "TMPDIR":str(work)}, text=True, capture_output=True, timeout=30)
        addresses = re.findall(r"create evt\.Meta\.source_ip : (\S+)", proc.stdout)
        outcome = "parser success" if expected else "parser failure"
        if proc.returncode or outcome not in proc.stdout or "crowdsecurity/sshd-logs" not in proc.stdout or addresses != expected:
            raise RuntimeError("native SSH parser attribution/control mismatch")
    print("PASS: file acquisition and SSH parser; expected source attribution, accepted-key negative control")


def main(bindir, inputs=None):
    if {r["ifname"] for r in json.loads(subprocess.check_output(["ip","-j","link","show"]))}!={"lo"} or Path("/proc/self/uid_map").read_text().split()[1]=="0":
        raise RuntimeError("require an unprivileged loopback-only namespace")
    for name,want in {"cscli":"90218cfe2a445b2bf6ea93add789cd36555b7a8cd48a69b6f57c1259ddc18798",
                      "crowdsec":"1ae56d0d2272a1693211a6b746dc562fc4b8e981709db67a54cfc403c7a18788"}.items():
        with (bindir/name).open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=want:
                raise ValueError("unexpected binary")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="owl-lapi-fixture-") as tmp:
        work=Path(tmp)
        for directory in ("data","hub","notifications","plugins","acquis.d"):
            (work/directory).mkdir()
        if inputs is not None:
            install_parser_fixture(work, inputs)
        (work/"profiles.yaml").write_text("name: fixture\nfilters: ['Alert.Remediation == true']\ndecisions:\n  - type: ban\n    duration: 8s\non_success: break\n")
        (work/"simulation.yaml").write_text("simulation: false\n")
        (work/"hub/index.json").write_text("{}")
        (work/"local.yaml").write_text("url: http://127.0.0.1:18080/\nlogin: initial\npassword: unused\n")
        conf={"common":{"daemonize":False,"log_media":"stdout","log_level":"warning","working_dir":tmp},
              "config_paths":{"config_dir":tmp,"data_dir":str(work/"data"),"simulation_path":str(work/"simulation.yaml"),
                              "hub_dir":str(work/"hub"),"index_path":str(work/"hub/index.json"),
                              "notification_dir":str(work/"notifications"),"plugin_dir":str(work/"plugins")},
              "crowdsec_service":{"acquisition_dir":str(work/"acquis.d")},"cscli":{"color":"no"},
              "db_config":{"type":"sqlite","db_path":str(work/"data/crowdsec.db")},
              "api":{"client":{"credentials_path":str(work/"local.yaml")},
                     "server":{"listen_uri":"127.0.0.1:18080","profiles_path":str(work/"profiles.yaml"),"trusted_ips":["127.0.0.1"]}},
              "prometheus":{"enabled":False}}
        cfg=work/"config.yaml"
        cfg.write_text(json.dumps(conf))
        env={"PATH":"/usr/bin:/bin","HOME":tmp,"LC_ALL":"C","GOMAXPROCS":"2","GOMEMLIMIT":"384MiB"}

        def cli(*args,check=True):
            p=subprocess.run([bindir/"cscli","-c",cfg,*args],capture_output=True,env=env,cwd=work,timeout=12)
            if check and p.returncode:
                raise RuntimeError(f"fixture cscli {args[0]} failed: "+p.stderr.decode(errors="replace")[-240:])
            return p
        url="http://127.0.0.1:18080/"
        cli("machines","add","fixture","--auto","--url",url,"--file",str(work/"local.yaml"),"--force")
        key=cli("bouncers","add","fixture-reader","-o","raw").stdout.decode().strip()
        if not key or any(c.isspace() for c in key):
            raise RuntimeError("unexpected synthetic bouncer credential")

        def get(address, auth=True):
            c=http.client.HTTPConnection("127.0.0.1",18080,timeout=2)
            try:
                c.request("GET","/v1/decisions?ip="+address,headers=({"X-Api-Key":key} if auth else {}))
                r=c.getresponse()
                b=r.read(65536)
                return r.status, (json.loads(b) or []) if r.status==200 else []
            finally:
                c.close()
        with (work/"fixture.log").open("wb") as log:
            p=subprocess.Popen([bindir/"crowdsec","-c",cfg,"-no-cs","-no-capi"],env=env,cwd=work,stdout=log,stderr=log)
            try:
                for _ in range(50):
                    if p.poll() is not None:
                        raise RuntimeError("loopback LAPI failed to start: "+(work/"fixture.log").read_text()[-250:])
                    try:
                        if get("192.0.2.1")[0]==200:break
                    except OSError:
                        pass
                    time.sleep(.2)
                else:
                    raise RuntimeError("local API not ready")
                assert get("192.0.2.1",False)[0] in (401,403)
                if inputs is not None:
                    verify_parser(bindir, work, cfg, env)
                    if any(get(address) != (200, []) for address in ("192.0.2.23", "192.0.2.24")):
                        raise RuntimeError("parser qualification unexpectedly produced a decision")
                cli("allowlists","create","fixture-admin","-d","fixture management exclusion")
                cli("allowlists","add","fixture-admin","192.0.2.8")
                cli("decisions","add","--ip","192.0.2.8","--duration","8s","--reason","fixture",check=False)
                assert get("192.0.2.8")== (200,[])
                cli("decisions","add","--ip","192.0.2.7","--duration","8s","--reason","fixture")
                status,rows=get("192.0.2.7")
                assert status==200 and len(rows)==1 and rows[0]["type"]=="ban" and rows[0]["value"]=="192.0.2.7"
                for _ in range(18):
                    if get("192.0.2.7")==(200,[]):break
                    time.sleep(1)
                else:
                    raise RuntimeError("expired decision still visible")
                cli("decisions","add","--ip","192.0.2.7","--duration","5m","--reason","fixture")
                assert len(get("192.0.2.7")[1])==1
                cli("decisions","delete","--ip","192.0.2.7")
                assert get("192.0.2.7")==(200,[])
            finally:
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM)
                    try:p.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
        try:
            get("192.0.2.7")
        except OSError:
            print("PASS: authenticated decision, admin exclusion, TTL expiry, revocation; stopped LAPI unreachable (not an empty feed)")
        else:
            raise RuntimeError("unexpected listener after fixture stop")


if __name__=="__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit("usage: crowdsec-lapi.test.py BINARY_DIRECTORY [PINNED_SSH_PARSER_INPUT_DIRECTORY]")
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else None)
