"""Verify webhook delivery without using an operator destination or production alerts."""
import datetime as dt
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time


def stamp(offset=0):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=offset)).isoformat()


def request(method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", 19093, timeout=3)
    try:
        conn.request(method, path, json.dumps(body) if body is not None else None,
                     {"Content-Type": "application/json"} if body is not None else {})
        reply = conn.getresponse()
        return reply.status, reply.read(32768)
    finally:
        conn.close()


def main(binary):
    if {r["ifname"] for r in json.loads(subprocess.check_output(["ip", "-j", "link", "show"]))} != {"lo"} or Path("/proc/self/uid_map").read_text().split()[1] == "0":
        raise RuntimeError("require an unprivileged loopback-only network namespace")
    with binary.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != "53d39b35150ca0e0bdb4363f7a2b2f4fd7bd15bcf1721000c4789b7b7eeb2eff":
            raise ValueError("unexpected binary")
    receipts = queue.Queue()

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length < 32768 or self.path not in ("/warning", "/critical"):
                self.send_error(400)
                return
            data = json.loads(self.rfile.read(length))
            receipts.put((self.path, data["status"], [a["labels"]["alertname"] for a in data["alerts"]]))
            self.send_response(200)
            self.end_headers()

        def log_message(self, fmt, *args):
            pass

    def sent(alert):
        if request("POST", "/api/v2/alerts", [alert])[0] != 200:
            raise RuntimeError("fixture alert submission failed")

    def received(route, state, name):
        actual = receipts.get(timeout=20)
        if actual != (route, state, [name]):
            raise ValueError(f"unexpected synthetic receipt: {actual}")

    def quiet(seconds):
        try:
            unexpected = receipts.get(timeout=seconds)
        except queue.Empty:
            return
        raise ValueError(f"unexpected duplicate/silenced receipt: {unexpected}")

    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="owl-am-fixture-") as tmp, HTTPServer(("127.0.0.1", 18443), Receiver) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            work = Path(tmp)
            cfg = work / "config.yaml"
            cfg.write_text(json.dumps({
                "route":{"receiver":"warning","group_by":["alertname","service"],"group_wait":"1s",
                         "group_interval":"1s","repeat_interval":"1h","routes":[
                             {"receiver":"critical","matchers":['severity="critical"']}]},
                "receivers":[{"name":r,"webhook_configs":[{"url":"http://127.0.0.1:18443/"+r,
                                                           "send_resolved":True}]} for r in ("warning","critical")]}))
            with (work/"fixture.log").open("wb") as log:
                proc = subprocess.Popen([binary,"--config.file="+str(cfg),"--storage.path="+str(work/"state"),
                                         "--web.listen-address=127.0.0.1:19093","--cluster.listen-address="],
                                        cwd=work, stdout=log, stderr=log,
                                        env={"PATH":"/usr/bin:/bin","HOME":tmp,"GOMAXPROCS":"2","GOMEMLIMIT":"192MiB"})
                try:
                    for _ in range(50):
                        if proc.poll() is not None:
                            raise RuntimeError("isolated Alertmanager startup failed")
                        try:
                            if request("GET","/-/ready")[0] == 200:
                                break
                        except OSError:
                            pass
                        time.sleep(.2)
                    else:
                        raise RuntimeError("readiness timeout")
                    critical = {"labels":{"alertname":"FixturePathDown","severity":"critical","service":"synthetic"},
                                "startsAt":stamp(-5),"endsAt":stamp(120)}
                    sent(critical)
                    received("/critical","firing","FixturePathDown")
                    sent(critical)
                    quiet(3)
                    sent({**critical,"endsAt":stamp(-1)})
                    received("/critical","resolved","FixturePathDown")
                    warning = {"labels":{"alertname":"FixtureStale","severity":"warning","service":"synthetic"},
                               "startsAt":stamp(-5),"endsAt":stamp(120)}
                    code, body = request("POST","/api/v2/silences",{
                        "matchers":[{"name":"alertname","value":"FixtureStale","isRegex":False,"isEqual":True}],
                        "startsAt":stamp(-1),"endsAt":stamp(6),"createdBy":"fixture","comment":"bounded expiry test"})
                    if code != 200:
                        raise RuntimeError("could not create fixture silence")
                    sid = json.loads(body)["silenceID"]
                    sent(warning)
                    quiet(3)
                    for _ in range(25):
                        status, data = request("GET","/api/v2/silence/"+sid)
                        if status == 200 and json.loads(data)["status"]["state"] == "expired":
                            break
                        time.sleep(.5)
                    else:
                        raise RuntimeError("native silence did not expire")
                    sent(warning)
                    received("/warning","firing","FixtureStale")
                    sent({**warning,"endsAt":stamp(-1)})
                    received("/warning","resolved","FixtureStale")
                    print("PASS: real isolated receivers acknowledged firing and resolution on both routes; duplicate suppressed and silence expired")
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
