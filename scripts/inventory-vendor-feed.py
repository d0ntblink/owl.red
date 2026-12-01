"""Publish a private Atom review feed; fetch a fixed public index without sending inventory."""
import datetime as dt
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

SOURCE = "https://secdb.alpinelinux.org/v3.23/main.json"
NS = "alpine:distro:alpine:3.23"
DEBIAN_SOURCE = "https://security-tracker.debian.org/tracker/data/json"
DEBIAN_RELEASES = {"debian:distro:debian:12": ("12", "bookworm"), "debian:distro:debian:13": ("13", "trixie")}
ROOT = Path.home()/".local/state/owl-red"
ATOM = "{http://www.w3.org/2005/Atom}"
ET.register_namespace("", ATOM[1:-1])


def verified_rows(candidates, vendor):
    if vendor.get("distroversion")!="v3.23" or vendor.get("reponame")!="main" or not vendor.get("packages"):
        raise ValueError("unexpected vendor index")
    fixes = {p["pkg"]["name"]:p["pkg"].get("secfixes",{}) for p in vendor["packages"]}
    result = {}
    for k,r in candidates.items():
        if r["namespace"]!=NS or r["severity"] not in ("High","Critical") or r["fix_state"]!="fixed":
            continue
        purl=r["purl"].split("?",1)[0].split("@",1)[0]
        if not purl.startswith("pkg:apk/alpine/"):
            continue
        name=urllib.parse.unquote(purl.rsplit("/",1)[1])
        versions=[v for v in r["fix_versions"] if any(r["advisory"] in s.split() for s in fixes.get(name,{}).get(v,[]))]
        if versions:
            result[k]={"package":name,"installed":r["installed"],"fix":sorted(set(versions)),"severity":r["severity"],
                       "advisory":r["advisory"],"digests":sorted(set(r["digests"]))}
    return result


@functools.lru_cache(maxsize=16384)
def debian_older(installed, fixed):
    p = subprocess.run(["/usr/bin/dpkg", "--compare-versions", installed, "lt", fixed],
                       capture_output=True, timeout=4)
    if p.returncode not in (0, 1):
        raise ValueError("unusable Debian version comparison")
    return p.returncode == 0


def debian_rows(candidates, vendor):
    if not isinstance(vendor, dict) or not vendor:
        raise ValueError("missing Debian tracker")
    result = {}
    seen_suites = set()
    for k, r in candidates.items():
        release = DEBIAN_RELEASES.get(r["namespace"])
        if not release or r["severity"] not in ("High", "Critical") or r["fix_state"] != "fixed":
            continue
        if not re.fullmatch(r"CVE-[0-9]{4}-[0-9]{4,}", r["advisory"]):
            continue
        base, sep, query = r["purl"].partition("?")
        if not sep or not base.startswith("pkg:deb/debian/") or "#" in query:
            continue
        name, sep, encoded = base[len("pkg:deb/debian/"):].partition("@")
        qualifiers = urllib.parse.parse_qs(query, keep_blank_values=True)
        name = urllib.parse.unquote(name)
        if (not sep or urllib.parse.unquote(encoded) != r["installed"] or
                any(len(v) != 1 for v in qualifiers.values()) or
                not re.fullmatch(r"debian-"+release[0]+r"(?:\.[0-9]+)*", qualifiers.get("distro", [""])[0])):
            continue
        # A binary package can have a different source package or source version.
        src, explicit, src_version = qualifiers.get("upstream", [name])[0].partition("@")
        if not explicit:
            if re.search(r"\+b[0-9]+$", r["installed"]):
                continue  # Do not infer the original version from a binary-only rebuild.
            src_version = r["installed"]
        if ("~bpo" in src_version or "~bpo" in r["installed"] or
                not all(re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", pkg) for pkg in (name, src))):
            continue
        record = vendor.get(src, {}).get(r["advisory"], {}).get("releases", {}).get(release[1])
        if not record:
            continue
        seen_suites.add(release[1])
        fix = record.get("fixed_version")
        if (record.get("status") != "resolved" or not isinstance(fix, str) or not fix or fix == "0" or "~bpo" in fix or fix not in r["fix_versions"]
                or not all(isinstance(v,str) and len(v)<=256 and re.fullmatch(r"[0-9][A-Za-z0-9.:+~-]*",v)
                           for v in (src_version, fix)) or not debian_older(src_version, fix)):
            continue
        result[k] = {"package":name,"installed":r["installed"],"fix":[fix],"severity":r["severity"],
                     "advisory":r["advisory"],"digests":sorted(set(r["digests"])),"vendor":DEBIAN_SOURCE,
                     "suite":release[1],"source_package":src,"source_version":src_version}
    return result, sorted(seen_suites)


def render(rows, previous, now):
    def text(node,tag,value):
        ET.SubElement(node, ATOM+tag).text=value
    feed=ET.Element(ATOM+"feed")
    text(feed,"id","urn:owl-red:private:alpine-vulnerability-review")
    text(feed,"title","Private vendor fix review")
    text(feed,"updated",now)
    text(ET.SubElement(feed,ATOM+"author"),"name","owl.red inventory")
    state={}
    for k,row in sorted(rows.items()):
        fingerprint=hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
        old=previous.get(k,{})
        updated=old["updated"] if old.get("fingerprint")==fingerprint else now
        state[k]={"updated":updated,"fingerprint":fingerprint}
        entry=ET.SubElement(feed,ATOM+"entry")
        text(entry,"id","urn:owl-red:vendor-review:"+k)
        text(entry,"updated",updated)
        text(entry,"title",f'{row["severity"]}: review {row["package"]} ({row["advisory"]})')
        ET.SubElement(entry,ATOM+"link",href=row.get("vendor", SOURCE))
        provenance = f'{row["suite"]} source {row["source_package"]} {row["source_version"]}; ' if "suite" in row else ""
        text(entry,"summary",f'Observed version {row["installed"]}; {provenance}vendor fix {", ".join(row["fix"])}; '
             f'{len(row["digests"])} observed image(s). Verify package applicability and exposure; no automatic action.')
    return ET.tostring(feed,encoding="utf-8",xml_declaration=True),state


def publish(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


def fetch_index(url, limit):
    if url not in (SOURCE, DEBIAN_SOURCE):
        raise ValueError("unapproved vendor source")
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise ValueError("vendor redirect refused")
    with urllib.request.build_opener(NoRedirect()).open(url,timeout=40) as response:
        if response.geturl()!=url:
            raise ValueError("vendor redirect refused")
        raw=response.read(limit+1)
    if len(raw)>limit or not raw:
        raise ValueError("invalid vendor index size")
    return raw


INDEXES = {"alpine": (SOURCE, 16 * 1024**2), "debian": (DEBIAN_SOURCE, 128 * 1024**2)}


def load_index(state, name, cached):
    url, limit = INDEXES[name]
    path = state / ("vendor-" + name + ".json")
    if cached is None:
        raw = fetch_index(url, limit)
    else:
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
    digest = hashlib.sha256(raw).hexdigest()
    if not raw or len(raw) > limit or (cached is not None and digest != cached["indexes"][name]):
        raise ValueError("invalid vendor cache")
    parsed = json.loads(raw)
    if cached is None:
        publish(path, raw)
    return parsed, digest


def check_cache(manifest, now):
    if manifest.get("status") != "complete" or set(manifest["indexes"]) != set(INDEXES):
        raise ValueError("incomplete vendor cache")
    age = now - dt.datetime.fromisoformat(manifest["fetched_at"])
    if not dt.timedelta(0) <= age <= dt.timedelta(hours=26):
        raise ValueError("expired vendor cache")
    return manifest


def inventory_status():
    cmd = ["/usr/bin/node", str(Path(__file__).with_name("software-inventory-status.mjs"))]
    query = subprocess.run(cmd, capture_output=True, timeout=30)
    if query.returncode not in (0, 1):
        raise ValueError("inventory status check failed")
    health = json.loads(query.stdout)
    if (health.get("status") == "fresh") != (query.returncode == 0):
        raise ValueError("inconsistent inventory health")
    return health


def feed_health(state, inventory_check=inventory_status):
    def manifests():
        return tuple(json.loads((state/name).read_bytes())
                     for name in ("vendor-status.json", "review-status.json"))
    vendor, review = manifests()
    if not all(isinstance(s, dict) and s.get("status") == "complete" for s in (vendor, review)):
        return {"status":"unavailable", "reason":"incomplete-refresh"}
    live = inventory_check()
    if live.get("status") != "fresh":
        return {"status":"unavailable", "reason":"inventory-not-fresh"}
    if not live.get("observedAt") or not live["observedAt"] == review.get("observed_at") == vendor.get("observed_at"):
        return {"status":"stale", "reason":"inventory-generation-mismatch"}
    generation = review.get("db_generation")
    if not generation or generation != vendor.get("db_generation"):
        return {"status":"unavailable", "reason":"advisory-generation-mismatch"}
    with (state/"vendor-review.atom").open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != vendor.get("atom_sha256"):
            return {"status":"unavailable", "reason":"atom-content-mismatch"}
    if manifests() != (vendor, review):
        return {"status":"unavailable", "reason":"refresh-in-progress"}
    return {"status":"fresh", "observed_at":live["observedAt"], "qualified_entries":vendor["qualified_entries"]}


def reconcile(*, cached_only=False):
    os.umask(0o077)
    now=dt.datetime.now(dt.timezone.utc)
    state=ROOT/"grype"
    # This file list contains only our own outputs. Do not fetch any candidate-supplied link.
    status=json.loads((state/"review-status.json").read_bytes())
    report=json.loads((state/"review.json").read_bytes())
    if status["status"]!="complete" or any(report[k]!=status[k] for k in ("observed_at","db_generation","images")):
        raise ValueError("incomplete or mixed review generation")
    live=inventory_status()
    if live["status"]!="fresh" or live["observedAt"]!=status["observed_at"]:
        raise ValueError("stale inventory")
    cache_manifest = state/"vendor-cache-status.json"
    cached = check_cache(json.loads(cache_manifest.read_bytes()), now) if cached_only else None
    if not cached_only:
        publish(cache_manifest, b'{"status":"running"}')
    alpine, alpine_sha=load_index(state, "alpine", cached)
    rows=verified_rows(report["candidates"],alpine)
    alpine_count=len(rows)
    debian,debian_sha=load_index(state, "debian", cached)
    if not isinstance(debian, dict) or len(debian) < 1000:
        raise ValueError("incomplete Debian vendor index")
    deb, suites=debian_rows(report["candidates"],debian)
    rows.update(deb)
    # The hourly inventory and the independent review can advance during a download.
    if (json.loads((state/"review-status.json").read_bytes())!=status or
            json.loads((ROOT/"software-inventory/inventory.json").read_bytes())["observedAt"]!=status["observed_at"]):
        raise ValueError("inputs changed during vendor validation")
    oldfile=state/"vendor-entries.json"
    old=json.loads(oldfile.read_bytes()) if oldfile.exists() else {}
    atom, entries=render(rows,old,now.isoformat())
    publish(state/"vendor-review.atom",atom)
    publish(oldfile,json.dumps(entries).encode())
    if not cached_only:
        publish(cache_manifest, json.dumps({"status":"complete","fetched_at":now.isoformat(),
                "indexes":{"alpine":alpine_sha,"debian":debian_sha}}).encode())
    return {"qualified_entries":len(rows),"added_or_changed":sum(old.get(k)!=v for k,v in entries.items()),
                      "vendor_inputs":"cached" if cached_only else "fetched",
                      "removed":len(set(old)-set(entries)),"vendor_sha256":alpine_sha,"debian_sha256":debian_sha,
                      "atom_sha256":hashlib.sha256(atom).hexdigest(),
                      "alpine_entries":alpine_count,"debian_entries":len(deb),"debian_suites_observed":suites,
                      "observed_at":status["observed_at"],"db_generation":status["db_generation"],"delivery":"private-file-only"}


def main():
    os.umask(0o077)
    path=ROOT/"grype/vendor-status.json"
    publish(path,b'{"status":"running"}')
    try:
        result=reconcile(cached_only=sys.argv[1:] == ["--cached-only"])
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
        publish(path,json.dumps({"status":"failed","error":type(error).__name__}).encode())
        raise SystemExit("Vendor feed unavailable; retained Atom file is not current") from None
    result["status"]="complete"
    publish(path,json.dumps(result).encode())
    print(json.dumps(result))


if __name__=="__main__":
    if sys.argv[1:] == ["--status"]:
        try:
            health = feed_health(ROOT/"grype")
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            health = {"status":"unavailable", "reason":type(error).__name__}
        print(json.dumps(health))
        sys.exit(0 if health["status"] == "fresh" else 1)
    if sys.argv[1:] not in ([], ["--cached-only"]):
        sys.exit("usage: inventory-vendor-feed.py [--status|--cached-only]")
    main()
