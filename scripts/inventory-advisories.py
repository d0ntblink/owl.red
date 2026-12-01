"""Build a private review queue from observed immutable-image SBOMs; never patch or notify."""
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HOME = Path.home()
ROOT = HOME / ".local/state/owl-red"
INV = ROOT / "software-inventory"
STATE = ROOT / "grype"
REPO = Path(__file__).resolve().parents[1]
BINARY = HOME / ".local/share/owl-red/tools/grype/0.122.1/grype"
BINARY_SHA = "322a7839c1c9f6c1b6ac0aa6b61a7d94139b7f24780b82a05b63caab56d4286b"
UTC = dt.timezone.utc


def atomic(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        try:
            json.dump(value, f, separators=(",", ":"), sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            Path(f.name).unlink(missing_ok=True)
            raise
    os.replace(f.name, path)


def identity(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def project(report):
    candidates = {}
    weak = 0
    for m in report["matches"]:
        a, v = m["artifact"], m["vulnerability"]
        kinds = {d["type"] for d in m["matchDetails"]}
        if not kinds.intersection({"exact-direct-match", "exact-indirect-match"}) or not a.get("purl"):
            weak += 1
            continue
        key = identity(v["namespace"], v["id"], a["purl"])
        row = {"namespace":v["namespace"], "advisory":v["id"], "purl":a["purl"], "installed":a["version"],
               "severity":v["severity"], "fix_state":v["fix"]["state"], "fix_versions":sorted(v["fix"]["versions"] or []),
               "state":"needs-review"}
        if key in candidates and candidates[key] != row:
            raise ValueError("ambiguous scanner candidate; review locally")
        candidates[key] = row
    return {"candidates": candidates, "unverified_match_rows": weak}


def compare(current, previous):
    # A new affected digest is significant even if another image already matched.
    def keys(rows):
        return {identity(k, d, row["fix_state"], row["fix_versions"], row["severity"])
                for k, row in rows.items() for d in row["digests"]}
    new, old = keys(current), keys(previous)
    return {"added_or_changed": len(new-old), "no_longer_observed_or_changed": len(old-new)}


def run(cmd, env=None, timeout=60):
    p = subprocess.run(cmd, capture_output=True, timeout=timeout, env=env)
    if p.returncode:
        raise RuntimeError(f"{Path(cmd[0]).name} failed ({p.returncode}); output withheld")
    return p.stdout


def inventory():
    health = json.loads(run(["/usr/bin/node", str(REPO/"scripts/software-inventory-status.mjs")]))
    if health["status"] != "fresh":
        raise ValueError("inventory not fresh/complete")
    snapshot = json.loads((INV/"inventory.json").read_text())
    if health["observedAt"] != snapshot["observedAt"]:
        raise ValueError("inventory changed after health check")
    return snapshot


def reconcile(maximum, refresh=False):
    with BINARY.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != BINARY_SHA:
            raise ValueError("scanner binary mismatch")
    env = {"HOME":str(STATE/"home"), "PATH":"/usr/bin:/bin", "GOMAXPROCS":"2", "GOMEMLIMIT":"512MiB",
           "GRYPE_CHECK_FOR_APP_UPDATE":"false", "GRYPE_DB_CACHE_DIR":str(STATE/"db"),
           "GRYPE_DB_AUTO_UPDATE":"false", "GRYPE_DB_VALIDATE_BY_HASH_ON_START":"true"}
    if shutil.disk_usage(STATE).free < 10 * 1024**3:
        raise ValueError("insufficient free space")
    if refresh:
        # This is the only connected Grype operation. Never pass an asset or SBOM to it.
        run([str(BINARY), "db", "update"], env=env, timeout=360)
    db_cmd = [str(BINARY),"db","status","-o","json"]
    db = json.loads(run(db_cmd, env))
    age = dt.datetime.now(UTC) - dt.datetime.fromisoformat(db["built"].replace("Z","+00:00"))
    if db["valid"] is not True or not dt.timedelta(hours=-1) <= age <= dt.timedelta(days=5):
        raise ValueError("advisory DB is invalid or stale")
    generation = identity(BINARY_SHA, db["built"], db["schemaVersion"], db["from"])
    baseline = inventory()
    cache = STATE/"projected"/generation
    cache.mkdir(parents=True, exist_ok=True)
    scanned = skipped = weak = 0
    current = {}
    for image in baseline["images"]:
        digest = image["digest"]
        if not digest.startswith("sha256:") or len(digest)!=71 or any(c not in "0123456789abcdef" for c in digest[7:]):
            raise ValueError("invalid inventory digest")
        sbom = INV/"sboms/1.56.0"/(digest[7:]+".syft.json")
        with sbom.open("rb") as f:
            key = identity(digest, hashlib.file_digest(f, "sha256").hexdigest())
        entry = cache/(key+".json")
        if not entry.exists():
            if scanned >= maximum:
                skipped += 1
                continue
            with tempfile.TemporaryDirectory(dir=STATE) as tmp:
                raw = Path(tmp)/"matches.json"
                run(["unshare","-Urn","prlimit","--fsize=268435456","--cpu=90","--",str(BINARY),"--quiet",
                     "sbom:"+str(sbom),"-o","json","--file",str(raw)], env=env, timeout=120)
                result = json.loads(raw.read_bytes())
                projected = project(result)
            atomic(entry, projected)
            scanned += 1
        else:
            projected = json.loads(entry.read_bytes())
        weak += projected["unverified_match_rows"]
        for k,r in projected["candidates"].items():
            row = current.setdefault(k, {**r,"digests":[]})
            row["digests"].append(digest)
    if json.loads(run(db_cmd, env)) != db or inventory()["observedAt"] != baseline["observedAt"]:
        raise ValueError("inventory or DB changed during reconciliation; rerun")
    info = {"db_built":db["built"], "observed_at":baseline["observedAt"], "db_generation":generation,
            "images":len(baseline["images"]), "scanned":scanned, "pending":skipped}
    if skipped:
        return {**info, "status":"partial"}
    outfile = STATE/"review.json"
    previous = json.loads(outfile.read_text())["candidates"] if outfile.exists() else {}
    stats = {**info, "status":"complete", "unique_review_candidates":len(current),
             "unverified_match_rows":weak, **compare(current, previous)}
    atomic(outfile, {**stats, "candidates":current})
    return stats


def main():
    os.umask(0o077)
    if len(sys.argv) not in (2,3) or sys.argv[2:] not in ([],["--refresh-db"]) or not sys.argv[1].isdigit() or not 1<=int(sys.argv[1])<=64:
        sys.exit("usage: inventory-advisories.py MAX_NEW_SCANS (1..64) [--refresh-db]")
    STATE.mkdir(parents=True,exist_ok=True)
    with (STATE/"review.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("advisory review already running")
        atomic(STATE/"review-status.json", {"status":"running"})
        try:
            result = reconcile(int(sys.argv[1]), bool(sys.argv[2:]))
        except (OSError, KeyError, ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
            atomic(STATE/"review-status.json", {"status":"failed", "error":type(e).__name__})
            sys.exit(f"advisory review failed: {type(e).__name__}; previous results are not current")
        atomic(STATE/"review-status.json", result)
        print(json.dumps(result))
        return 0 if result["status"]=="complete" else 1


if __name__=="__main__":
    sys.exit(main())
