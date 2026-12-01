"""Exercise per-target CA overlap with a real Prometheus and disposable HTTPS source."""
import hashlib
import http.server
import json
import os
from pathlib import Path
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


PIN = "c81a4e334b968d405222b69100c75798cb905973f912cf2b5fc0858e67ec160d"
API = "http://127.0.0.1:19090"
local = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api(path):
    with local.open(API + path, timeout=2) as response:
        return json.load(response)["data"]


class Metrics(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics/resource":
            self.send_error(404)
            return
        data = f"fixture_node_marker {self.server.marker}\n".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        pass


def make_keys(work):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=work, check=True, capture_output=True, timeout=10)

    for ca in ("old", "new"):
        openssl("req", "-new", "-x509", "-nodes", "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:prime256v1", "-days", "1",
                "-subj", "/CN=fixture-" + ca, "-addext", "basicConstraints=critical,CA:TRUE",
                "-keyout", ca + ".key", "-out", ca + ".crt")
    for leaf, ca, dns in (("first", "old", "node.test"), ("second", "new", "node.test"),
                          ("other", "new", "other.test")):
        openssl("req", "-new", "-nodes", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-subj", "/CN=" + dns, "-out", leaf + ".csr", "-keyout", leaf + ".key")
        (work / "extensions").write_text(f"subjectAltName=DNS:{dns}\nextendedKeyUsage=serverAuth\n")
        openssl("x509", "-req", "-in", leaf + ".csr", "-days", "1", "-CA", ca + ".crt",
                "-CAkey", ca + ".key", "-CAcreateserial", "-extfile", "extensions", "-out", leaf + ".crt")
    (work / "overlap.crt").write_bytes((work / "old.crt").read_bytes() + (work / "new.crt").read_bytes())


def config(work, roots):
    config_file = work / "prometheus.yml"
    pending = config_file.with_suffix(".pending")
    pending.write_text(f"""global:
  scrape_interval: 1s
  scrape_timeout: 800ms
scrape_configs:
  - job_name: node-fixture
    scheme: https
    metrics_path: /metrics/resource
    tls_config:
      server_name: node.test
      ca_file: {work / (roots + ".crt")}
    static_configs:
    - targets: ["127.0.0.1:19443"]
""")
    pending.replace(config_file)
    return config_file


def await_scrape(process, baseline, marker=None, error=None):
    for _ in range(70):
        if process.poll() is not None:
            raise RuntimeError(f"scraper exited ({process.returncode})")
        try:
            targets = api("/api/v1/targets?state=active")["activeTargets"]
            if len(targets) == 1 and targets[0]["lastScrape"] != baseline:
                target = targets[0]
                metric = "up" if error else "fixture_node_marker"
                query = urllib.parse.urlencode({"query":metric+'{job="node-fixture"}'})
                values = api("/api/v1/query?" + query)["result"]
                expected = 0 if error else marker
                if (len(values) == 1 and float(values[0]["value"][1]) == expected
                        and target["health"] == ("down" if error else "up")
                        and (error in target["lastError"] if error else not target["lastError"])):
                    return target["lastScrape"]
        except (urllib.error.URLError, ConnectionError):
            pass  # The initial API or the target may not yet be ready.
        time.sleep(0.2)
    raise RuntimeError(f"no fresh verified scrape: marker={marker}, required error={error}")


def trial(binary, work):
    make_keys(work)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    def present(leaf, marker):
        ctx.load_cert_chain(work / (leaf + ".crt"), work / (leaf + ".key"))
        httpd.marker = marker

    with http.server.ThreadingHTTPServer(("127.0.0.1", 19443), Metrics) as httpd:
        present("first", 1)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        thread = threading.Thread(target=httpd.serve_forever)
        thread.start()
        try:
            process = subprocess.Popen([binary, f"--config.file={config(work, 'old')}",
                                        f"--storage.tsdb.path={work / 'data'}",
                                        "--web.listen-address=127.0.0.1:19090"],
                                       cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                last = await_scrape(process, "", 1)
                present("second", 2)
                last = await_scrape(process, last, error="unknown authority")
                present("first", 3)
                last = await_scrape(process, last, 3)
                config(work, "overlap")
                process.send_signal(signal.SIGHUP)
                present("second", 4)
                last = await_scrape(process, last, 4)
                present("first", 5)
                last = await_scrape(process, last, 5)
                present("second", 6)
                last = await_scrape(process, last, 6)
                config(work, "new")
                process.send_signal(signal.SIGHUP)
                present("first", 7)
                last = await_scrape(process, last, error="unknown authority")
                present("other", 8)
                last = await_scrape(process, last, error="not node.test")
                present("second", 9)
                await_scrape(process, last, 9)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                        raise
        finally:
            httpd.shutdown()
            thread.join()
    if process.returncode != 0:
        raise RuntimeError(f"unclean scraper shutdown ({process.returncode})")
    print("9 verified scrape states; overlap, rollback, CA withdrawal, SAN rejection and recovery passed")


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve()
    outer_uid = Path("/proc/self/uid_map").read_text().split()[1]
    interfaces = json.loads(subprocess.check_output(["ip", "-j", "link", "show"]))
    if os.getuid() != 0 or outer_uid == "0" or {r["ifname"] for r in interfaces} != {"lo"}:
        sys.exit("requires an unprivileged user namespace with loopback only")
    with binary.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != PIN:
            sys.exit("unexpected Prometheus binary")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="owl-scrape-ca-") as tmp:
        trial(binary, Path(tmp))
