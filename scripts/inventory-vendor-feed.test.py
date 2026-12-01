import importlib.util
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

spec = importlib.util.spec_from_file_location("atom", Path(__file__).with_name("inventory-vendor-feed.py"))
atom = importlib.util.module_from_spec(spec)
spec.loader.exec_module(atom)


class VendorFeedTests(unittest.TestCase):
    def test_cached_mode_verifies_bytes_age_and_has_no_fetch_fallback(self):
        now = atom.dt.datetime.now(atom.dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            raw = b'{"fixture":true}'
            receipt = {"status":"complete", "indexes":{name:hashlib.sha256(raw).hexdigest() for name in atom.INDEXES},
                       "fetched_at":now.isoformat()}
            with patch.object(atom, "fetch_index", side_effect=AssertionError("unexpected network operation")):
                cached = atom.check_cache(receipt, now)
                with self.assertRaises(FileNotFoundError):
                    atom.load_index(state, "alpine", cached)
                (state/"vendor-alpine.json").write_bytes(raw)
                self.assertEqual(atom.load_index(state, "alpine", cached)[0], {"fixture":True})
                (state/"vendor-alpine.json").write_bytes(b"{}")
                with self.assertRaises(ValueError):
                    atom.load_index(state, "alpine", cached)
            for delta in (atom.dt.timedelta(seconds=-1), atom.dt.timedelta(hours=27)):
                with self.assertRaises(ValueError):
                    atom.check_cache(receipt, now+delta)
            with self.assertRaises(ValueError):
                atom.check_cache({"status":"running"}, now)

    def test_consumption_rejects_stale_incomplete_or_replaced_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            body = b"<feed/>"
            (state/"vendor-review.atom").write_bytes(body)
            def put(name, data):
                (state/(name+"-status.json")).write_text(json.dumps(data))
            review = {"status":"complete", "observed_at":"generation-a", "db_generation":"db-1"}
            vendor = {**review, "qualified_entries":0, "atom_sha256":hashlib.sha256(body).hexdigest()}
            put("review", review)
            put("vendor", vendor)
            def check(observed="generation-a", status="fresh"):
                return atom.feed_health(state, lambda: {"status":status,"observedAt":observed})
            self.assertEqual(check()["status"], "fresh")
            self.assertEqual(check("generation-b")["reason"], "inventory-generation-mismatch")
            self.assertEqual(check(status="partial")["reason"], "inventory-not-fresh")
            put("review",{**review, "db_generation":"db-2"})
            self.assertEqual(check()["reason"], "advisory-generation-mismatch")
            put("review", review)
            def racing():
                put("vendor", {"status":"running"})
                return {"status":"fresh", "observedAt":"generation-a"}
            self.assertEqual(atom.feed_health(state, racing)["reason"], "refresh-in-progress")
            self.assertEqual(check()["reason"], "incomplete-refresh")
            put("vendor", vendor)
            (state/"vendor-review.atom").write_bytes(b"other")
            self.assertEqual(check()["reason"], "atom-content-mismatch")

    def test_debian_source_suite_version_and_backport_checks(self):
        def candidate(**changes):
            return {"purl":"pkg:deb/debian/library@1%3A1.2-1%2Bdeb12u1?upstream=source&distro=debian-12.15",
                    "installed":"1:1.2-1+deb12u1","severity":"High","fix_state":"fixed",
                    "namespace":"debian:distro:debian:12","advisory":"CVE-2000-1234",
                    "fix_versions":["1:1.2-1+deb12u2"],"digests":["private-image-id"],**changes}
        good=candidate()
        def tracker(state="resolved",fixed=good["fix_versions"][0],suite="bookworm"):
            return {"source":{good["advisory"]:{"releases":{suite:{"status":state,"fixed_version":fixed}}}}}
        rows,suites=atom.debian_rows({"k":good},tracker())
        self.assertEqual((rows["k"]["source_package"],suites),("source",["bookworm"]))
        for variant in (tracker(state="open"),tracker(fixed="0"),tracker(suite="trixie"),tracker(fixed=good["installed"])):
            self.assertFalse(atom.debian_rows({"k":good},variant)[0])
        for purl in (good["purl"].replace("12.15","13.7"),good["purl"].replace("=source","=other"),
                     good["purl"]+"&distro=debian-12"):
            self.assertFalse(atom.debian_rows({"k":{**good,"purl":purl}},tracker())[0])
        rebuilt=candidate(purl=good["purl"].replace("%2Bdeb12u1?", "%2Bdeb12u1%2Bb1?"),installed=good["installed"]+"+b1")
        self.assertFalse(atom.debian_rows({"k":rebuilt},tracker())[0])
        rebuilt["purl"]=rebuilt["purl"].replace("upstream=source", "upstream=source%401%3A1.2-1%2Bdeb12u1")
        self.assertIn("k",atom.debian_rows({"k":rebuilt},tracker())[0])
        backport = candidate(purl=good["purl"].replace("%2Bdeb12u1?", "~bpo12+1?"),installed="1:1.2-1~bpo12+1")
        self.assertFalse(atom.debian_rows({"k":backport},tracker())[0])
        self.assertTrue(atom.debian_older("1:1.10-1~deb12u1","1:1.10-1"))
        self.assertFalse(atom.debian_older("1:1.10-1+deb12u2","1:1.9-1+deb12u9"))
        self.assertFalse(atom.debian_older("2:1.0-1","1:9.9-3"))

    def test_exact_vendor_release_and_fix_and_stable_entry_times(self):
        r = {"purl":"pkg:apk/alpine/example@1","namespace":atom.NS,"installed":"1",
             "severity":"High","fix_state":"fixed","fix_versions":["2"],"advisory":"CVE-fixture","digests":["private-image-id"]}
        v = {"distroversion":"v3.23","reponame":"main","packages":[{"pkg":{"name":"example","secfixes":{"2":["CVE-fixture"]}}}]}
        rows = atom.verified_rows({"stable":r,"other":{**r,"fix_versions":["3"]},"weak":{**r,"namespace":"nvd:cpe"}},v)
        self.assertEqual(list(rows),["stable"])
        doc, state = atom.render(rows,{},"2026-12-01T04:00:00Z")
        self.assertNotIn(b"private-image-id",doc)
        later, repeat = atom.render(rows,state,"2026-12-01T05:00:00Z")
        self.assertEqual(state,repeat)
        a = ET.fromstring(doc).find(atom.ATOM+"entry")
        b = ET.fromstring(later).find(atom.ATOM+"entry")
        self.assertEqual(a.findtext(atom.ATOM+"updated"), b.findtext(atom.ATOM+"updated"))
        with self.assertRaises(ValueError):
            atom.verified_rows({"stable":r},{**v,"distroversion":"edge"})


if __name__=="__main__":
    unittest.main()
