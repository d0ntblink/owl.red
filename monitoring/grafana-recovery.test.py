"""Verify local recovery with a configured, unreachable IdP. No production identities."""
import base64
import hashlib
import http.client
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse


def api(method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1",13000,timeout=4)
    try:
        conn.request(method,path, json.dumps(body) if body is not None else None,
                     {"Content-Type":"application/json", **(headers or {})})
        res=conn.getresponse()
        return res.status,res.getheaders(),res.read(262144)
    finally:
        conn.close()


def main(home):
    links=json.loads(subprocess.check_output(["ip","-j","link","show"]))
    if {r["ifname"] for r in links}!={"lo"} or Path("/proc/self/uid_map").read_text().split()[1]=="0":
        raise RuntimeError("run inside an unprivileged loopback-only namespace")
    binary=home/"bin/grafana"
    with binary.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!="1e85d8a369efdfccba93c6edc4ac82124b8de9b17303ff2db26a14f94c32f7ed":
            raise ValueError("unexpected Grafana binary")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="owl-grafana-fixture-") as tmp:
        work=Path(tmp)
        password=secrets.token_urlsafe(32)
        conf=work/"fixture.ini"
        conf.write_text(f"""[paths]
data = {work}/data
logs = {work}/logs
plugins = {work}/plugins
provisioning = {work}/provisioning
[server]
http_addr = 127.0.0.1
http_port = 13000
root_url = http://127.0.0.1:13000/
[security]
admin_user = fixture-admin
admin_password = {password}
secret_key = {secrets.token_hex(32)}
[analytics]
reporting_enabled = false
check_for_updates = false
check_for_plugin_updates = false
[plugins]
preinstall_disabled = true
preinstall_auto_update = false
[auth.anonymous]
enabled = false
[auth]
disable_login_form = false
[auth.basic]
enabled = true
[auth.generic_oauth]
enabled = true
allow_sign_up = false
auto_login = false
name = Unavailable test IdP
client_id = isolated-fixture
client_secret = {secrets.token_hex(24)}
auth_url = https://127.0.0.1:14443/authorize
token_url = https://127.0.0.1:14443/token
api_url = https://127.0.0.1:14443/userinfo
scopes = openid profile
""")
        for folder in ("provisioning/datasources","provisioning/dashboards","provisioning/plugins","provisioning/alerting"):
            (work/folder).mkdir(parents=True,exist_ok=True)
        with (work/"server.log").open("wb") as log:
            p=subprocess.Popen([binary,"server","--homepath",home,"--config",conf],cwd=work,stdout=log,stderr=log,
                               env={"PATH":"/usr/bin:/bin","HOME":tmp,"GOMAXPROCS":"2","GOMEMLIMIT":"512MiB"})
            try:
                for _ in range(120):
                    if p.poll() is not None:
                        raise RuntimeError("Grafana startup failed (fixture log not exported)")
                    try:
                        status,_,data=api("GET","/api/health")
                        if status==200 and json.loads(data)["database"]=="ok":
                            break
                    except OSError:
                        pass
                    time.sleep(.5)
                else:
                    raise RuntimeError("fixture readiness timeout")
                with socket.socket() as sock:
                    assert sock.connect_ex(("127.0.0.1",14443)) != 0
                status,headers,_=api("GET","/login/generic_oauth")
                assert status in (302,303,307)
                redirect=urllib.parse.urlsplit(dict((k.lower(),v) for k,v in headers)["location"])
                assert (redirect.scheme,redirect.netloc,redirect.path)==("https","127.0.0.1:14443","/authorize")
                assert api("GET","/api/user")[0]==401
                status,headers,_=api("POST","/login",{"user":"fixture-admin","password":password})
                assert status==200, f"fresh local login returned {status}"
                cookies=SimpleCookie()
                for k,v in headers:
                    if k.lower()=="set-cookie":
                        cookies.load(v)
                cookie="; ".join(f"{k}={m.value}" for k,m in cookies.items())
                status,_,body=api("GET","/api/user",headers={"Cookie":cookie})
                assert status==200 and json.loads(body)["isGrafanaAdmin"] is True
                basic=base64.b64encode(("fixture-admin:"+password).encode()).decode()
                status,_,body=api("GET","/api/user",headers={"Authorization":"Basic "+basic})
                assert status==200 and json.loads(body)["login"]=="fixture-admin"
                assert api("GET","/api/user")[0]==401
                print("PASS: configured OAuth redirects to unavailable IdP; fresh native login, local API and anonymous denial work independently")
            finally:
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM)
                    try:
                        p.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
