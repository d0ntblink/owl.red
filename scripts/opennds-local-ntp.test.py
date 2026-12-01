import copy
import importlib.util
from pathlib import Path
import unittest


path = Path(__file__).resolve().parents[1] / "ansible/files/opennds-local-ntp.py"
spec = importlib.util.spec_from_file_location("local_ntp", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class NativeInputTests(unittest.TestCase):
    def setUp(self):
        self.reject = {"handle": 37, "expr": [{"counter": {"packets": 19}}, {"reject": {"type": "icmp", "expr": "port-unreachable"}}]}
        self.ntp = {"handle": 52, "expr": copy.deepcopy(module.EXPECTED), "comment": module.MARK}

    def test_insert_before_terminal_reject_and_remove_exact_handle(self):
        self.assertIn("position 37 ip daddr 10.0.30.1 udp dport 123", module.transaction([self.reject], True))
        self.assertIsNone(module.transaction([self.reject], False))
        for rule in (self.ntp, {k:v for k,v in self.ntp.items() if k != "comment"}):
            self.assertIsNone(module.transaction([rule, self.reject], True))
            self.assertEqual(module.transaction([rule, self.reject], False), "delete rule ip nds_filter ndsRTR handle 52\n")

    def test_rejects_drift_ownership_collisions_and_unknown_terminal_policy(self):
        for rules in ([self.ntp], [self.ntp, self.ntp, self.reject],
                      [{**self.ntp, "expr": self.ntp["expr"][1:]}, self.reject],
                      [{"handle": 50, "expr": [module.match("udp", "dport", {"set": [53, 123]}), {"accept": None}]}, self.reject],
                      [{**self.ntp, "comment": "other-owner"}, self.reject],
                      [{**self.reject, "handle": "37"}]):
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                module.transaction(rules, True)

    def test_unrelated_comparison_ignores_only_counters_and_exact_ntp_rule(self):
        before = [self.reject]
        after = [self.ntp, {**self.reject, "expr": [{"counter": {"packets": 20}}, self.reject["expr"][1]]}]
        self.assertEqual(module.unrelated(before), module.unrelated(after))
        after[-1]["handle"] = 88
        self.assertNotEqual(module.unrelated(before), module.unrelated(after))


if __name__ == "__main__":
    unittest.main()
