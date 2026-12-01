import importlib.util
import json
import re
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("volume", Path(__file__).with_name("journal-volume.py"))
volume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(volume)


class VolumeTests(unittest.TestCase):
    def test_only_bounded_counts_leave_host(self):
        rows = volume.tally(({"__REALTIME_TIMESTAMP": str(s*1_000_000), "MESSAGE": msg}
                             for s, msg in [(-1, "ignored"), (0, "é"), (2, [0, 255]), (3, None),
                                            (86400, "private fixture"), (7*86400, "ignored")]), 0)
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[0], {"day": "1970-01-01", "events": 3, "message_bytes": 4, "unknown_sizes": 1})
        self.assertEqual(rows[1]["message_bytes"], 15)
        self.assertNotIn("private fixture", json.dumps(rows))
        self.assertEqual(sum(r["events"] for r in rows), 4)

    def test_invalid_source_and_timestamp_refused(self):
        with self.assertRaises(ValueError):
            volume.main("all")
        with self.assertRaises(KeyError):
            volume.tally([{"MESSAGE":"private"}], 0)

    def test_selects_only_native_firewall_prefix(self):
        self.assertRegex("[ipv4-FWD-filter-6130-D]IN=eth3", volume.FIREWALL_PREFIX)
        self.assertRegex("[ipv6-INP-filter-default-R] IN=eth1", volume.FIREWALL_PREFIX)
        for line in ("unrelated", "logged example [ipv4-INP-filter-default-D]",
                     "[ipv4-INP-filter-default-X]", "[ipv4-INP-filter-secret-D]"):
            self.assertIsNone(re.match(volume.FIREWALL_PREFIX, line))


if __name__ == "__main__":
    unittest.main()
