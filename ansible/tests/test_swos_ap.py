import copy
import importlib.util
import unittest
from pathlib import Path

import yaml


specification = importlib.util.spec_from_file_location("swos_ap", Path(__file__).parents[1] / "library/swos_ap.py")
module = importlib.util.module_from_spec(specification)
specification.loader.exec_module(module)


class EndpointIngressTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {
            "ports": [
                {"port_number": number, "port_name": {14: "ipmi.storage", 16: "pdu.owl.red"}.get(number, str(number)), "enabled": True}
                for number in range(1, 27)
            ],
            "port_vlans": [
                {"port_number": number, "vlan_mode": "Optional", "vlan_receive": "Any", "default_vlan_id": 1, "force_vlan_id": False}
                for number in range(1, 27)
            ],
            "vlans": [{"vlan_id": 20, "member_ports": [2, 22, 24, 25]}],
        }
        configuration = Path(__file__).parents[1] / "switch_configs/css326.yml"
        self.declared = yaml.safe_load(configuration.read_text())["ingress_hardening"]["access_ports"]

    def test_only_two_receive_fields_change(self):
        before = copy.deepcopy(self.snapshot)
        target = module.ingress_target(self.snapshot, self.declared)
        expected = copy.deepcopy(before)
        for number in (14, 16):
            expected["port_vlans"][number - 1]["vlan_receive"] = "Only Untagged"
        self.assertEqual(target, expected)
        self.assertEqual(self.snapshot, before)
        self.assertEqual(module.ingress_target(target, self.declared), target)

    def test_all_partial_states_are_recoverable(self):
        target = module.ingress_target(self.snapshot, self.declared)
        for selected in ((), (14,), (16,), (14, 16)):
            current = copy.deepcopy(self.snapshot)
            for number in selected:
                current["port_vlans"][number - 1] = target["port_vlans"][number - 1]
            self.assertTrue(module.ingress_state_allowed(self.snapshot, current, target))

    def test_protected_port_and_vlan_drift_are_rejected(self):
        target = module.ingress_target(self.snapshot, self.declared)
        for number in (2, 22, 23, 24, 25, 26):
            current = copy.deepcopy(self.snapshot)
            current["port_vlans"][number - 1]["vlan_receive"] = "Only Untagged"
            self.assertFalse(module.ingress_state_allowed(self.snapshot, current, target))
        current = copy.deepcopy(self.snapshot)
        current["vlans"].append({"vlan_id": 1, "member_ports": [22]})
        self.assertFalse(module.ingress_state_allowed(self.snapshot, current, target))

    def test_unqualified_policies_are_rejected(self):
        for field, value in (("port_number", 22), ("vlan_mode", "Strict"), ("default_vlan_id", 10), ("force_vlan_id", True)):
            declared = copy.deepcopy(self.declared)
            declared[0][field] = value
            with self.assertRaises(ValueError):
                module.ingress_target(self.snapshot, declared)
        with self.assertRaises(ValueError):
            module.ingress_target(self.snapshot, [self.declared[0], self.declared[0]])

    def test_identity_and_native_changes_are_rejected(self):
        for field, value in (("port_name", "cab-trunk"), ("enabled", False)):
            current = copy.deepcopy(self.snapshot)
            current["ports"][13][field] = value
            with self.assertRaises(ValueError):
                module.ingress_target(current, self.declared)
        current = copy.deepcopy(self.snapshot)
        current["port_vlans"][13]["force_vlan_id"] = True
        with self.assertRaises(ValueError):
            module.ingress_target(current, self.declared)

    def test_cp1_pruning_changes_only_vlan20_members(self):
        before = [{"vlan_id": number, "member_ports": members, "learning": True} for number, members in module.RETIRED_MEMBERS.items()]
        original = copy.deepcopy(before)
        expected = copy.deepcopy(before)
        expected[0]["member_ports"] = [22, 24, 25]
        target = module.desired_table(before, module.NATIVE_CP1_MEMBERS)
        self.assertEqual(target, expected)
        self.assertEqual(before, original)
        self.assertEqual(module.desired_table(target, module.NATIVE_CP1_MEMBERS), target)
        self.assertEqual(module.desired_table(target, module.RETIRED_MEMBERS), before)
        before[0]["member_ports"] = [2, 14, 22, 24, 25]
        with self.assertRaises(ValueError):
            module.desired_table(before, module.NATIVE_CP1_MEMBERS)


if __name__ == "__main__":
    unittest.main()