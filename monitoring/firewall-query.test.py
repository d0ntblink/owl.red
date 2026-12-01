import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("fw", Path(__file__).with_name("firewall-query.py"))
fw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fw)


class EventTests(unittest.TestCase):
    def setUp(self):
        self.msg = "[ipv4-FWD-filter-6130-D] IN=eth3 OUT=eth0 SRC=192.0.2.3 DST=198.51.100.1 PROTO=TCP SPT=999 DPT=443 MAC=private-not-exported"

    def event(self, msg):
        return fw.event({"MESSAGE":msg, "_TRANSPORT":"kernel", "__REALTIME_TIMESTAMP":"1000000"})

    def test_select_known_fields_only(self):
        row = self.event(self.msg)
        self.assertEqual(self.event(self.msg.replace("] IN=", "]IN=")), row)
        self.assertTrue(fw.matches(row, {"verdict":"drop", "interface":"eth0", "protocol":"TCP",
                             "chain":"FWD", "sport":999, "dport":443, "rule":"6130", "src":"192.0.2.3", "dst":"198.51.100.1"}))
        self.assertFalse(fw.matches(row, {"interface":"eth1"}))
        self.assertFalse(fw.matches(row, {"verdict":"accept"}))
        self.assertNotIn("private-not-exported", json.dumps(row))
        self.assertEqual(row["utc"], "1970-01-01T00:00:01+00:00")

    def test_unknown_or_malformed_not_a_verdict(self):
        self.assertIsNone(fw.event({"MESSAGE":self.msg,"_TRANSPORT":"stdout","__REALTIME_TIMESTAMP":"1000000"}))
        for msg in ("arbitrary", self.msg.replace("-D]", "-X]"), self.msg.replace("ipv4-", "ipv6-"),
                    self.msg.replace("443", "99999"), self.msg.replace("SRC=", "OTHER=")):
            self.assertIsNone(self.event(msg))

    def test_ipv6_without_ports(self):
        row = self.event("[ipv6-INP-filter-default-R] IN=eth1 OUT= SRC=2001:db8::1 DST=2001:db8::2 PROTO=ICMPv6")
        self.assertEqual((row["verdict"], row["rule"], row["dport"]), ("reject", "default", None))


if __name__ == "__main__":
    unittest.main()
