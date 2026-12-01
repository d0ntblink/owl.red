import datetime as dt
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("feed", Path(__file__).with_name("reputation-preview.py"))
feed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feed)
now = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)


def drop(entries, **overrides):
    meta = {"type":"metadata", "records":len(entries), "timestamp":int(now.timestamp()),
            "terms":"https://www.spamhaus.org/drop/terms/", "copyright":"fixture", **overrides}
    return "\n".join(map(json.dumps, [*({"cidr": x} for x in entries), meta])).encode()


class FeedTests(unittest.TestCase):
    def test_valid_and_separate_families(self):
        for kind, entries in [("drop-v4", ["8.8.8.0/24"]), ("drop-v6", ["2606:4700::/32"])]:
            self.assertFalse(feed.preview(kind, drop(entries), now)["enforcement"])
        with self.assertRaises(ValueError):
            feed.preview("drop-v4", drop(["2606:4700::/32"]), now)

    def test_fail_without_policy(self):
        for data in (b"", drop([]), drop(["10.0.10.0/24"]), drop(["0.0.0.0/0"]), drop(["1.1.1.0/24"]),
                     drop(["8.8.8.0/24", "8.8.8.0/25"]), drop(["8.8.8.9/24"]),
                     drop(["8.8.8.0/24"], records=2), drop(["8.8.8.0/24"], timestamp=1)):
            with self.subTest(data=data), self.assertRaises(ValueError):
                feed.preview("drop-v4", data, now)

    def test_dns_format_and_protected_names(self):
        header = b"# Last modified: 30 Nov 2026 23:03 UTC\n"
        self.assertEqual(feed.preview("dns-light", header+b"ads.example.net\n", now)["entries"], 1)
        for value in (b"", b"owl.red", b"api.owl.red", b"*.example.net", b"0.0.0.0 ads.example.net", b"127.0.0.1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                feed.preview("dns-light", header+value, now)


if __name__=="__main__":
    unittest.main()
