import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("review", Path(__file__).with_name("inventory-advisories.py"))
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


class AdvisoryTests(unittest.TestCase):
    def test_dedup_without_confirming_cpes_or_exposing_asset_metadata(self):
        v = {"id":"fixture","namespace":"debian:12","severity":"High","fix":{"state":"fixed","versions":["2"]}}
        a = {"purl":"pkg:deb/debian/example@1","version":"1","locations":["private"]}
        strong = {"artifact":a,"vulnerability":v,"matchDetails":[{"type":"exact-direct-match"}]}
        weak = {**strong,"matchDetails":[{"type":"cpe-match"}]}
        result = review.project({"matches":[weak,strong,strong]})
        self.assertEqual(result["unverified_match_rows"], 1)
        self.assertEqual(len(result["candidates"]), 1)
        k,r = next(iter(result["candidates"].items()))
        self.assertNotIn("private",str(r))
        self.assertEqual(r["state"],"needs-review")
        previous = {k:{**r,"digests":["one"]}}
        self.assertEqual(review.compare(previous,previous)["added_or_changed"],0)
        current = {k:{**r,"digests":["one","two"]}}
        self.assertEqual(review.compare(current,previous)["added_or_changed"],1)
        self.assertEqual(review.compare({},current)["no_longer_observed_or_changed"],2)
        self.assertEqual(review.compare({k:{**r,"digests":["one"],"fix_versions":["3"]}},previous)["added_or_changed"],1)


if __name__=="__main__":
    unittest.main()
