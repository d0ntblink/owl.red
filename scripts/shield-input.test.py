import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("shield", Path(__file__).resolve().parents[1]/"ansible/files/guest-casting/shield-input.py")
shield = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shield)


class ShieldInput(unittest.TestCase):
    def test_exact_bootstrap_and_native_restart_inverse(self):
        terminal = {"handle":9,"expr":[{"counter":{}},{"reject":{"type":"icmp","expr":"port-unreachable"}}]}
        self.assertIn("position 9",shield.plan([terminal], True)[0])
        for rows in ([{"handle":10,"expr":shield.BOOTSTRAP,"comment":shield.MARK}],
                     [{"handle":10+i,"expr":e} for i,e in enumerate(shield.GENERATED)]):
            self.assertEqual(shield.plan([*rows,terminal], True)[0], "")
            self.assertEqual(shield.plan([*rows,terminal], False)[0].count("delete rule"), len(rows))
        with self.assertRaises(ValueError):
            shield.plan([{"handle":10,"expr":[shield.PORT,*shield.ALLOW]}, terminal], True)
        with self.assertRaises(ValueError):
            shield.plan([{"handle":10,"expr":shield.GENERATED[0]},terminal], False)

    def test_lease_guard_required(self):
        rules = [{"comment":"owl-shield-discovery","expr":copy.deepcopy(shield.LEASE)},
                 {"expr":[shield.IIF,{"drop":None}]}]
        shield.guard(rules)
        rules[0]["expr"].pop(1)
        with self.assertRaises(ValueError):
            shield.guard(rules)


if __name__=="__main__":
    unittest.main()
