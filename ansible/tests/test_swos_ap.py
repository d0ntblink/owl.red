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
        hardening = yaml.safe_load(configuration.read_text())["ingress_hardening"]
        self.declared = hardening["access_ports"]
        self.compute = hardening["compute_access_ports"]
        self.native = hardening["native_membership_candidate"]

    def test_native_candidate_is_not_a_vlan_apply(self):
        state = copy.deepcopy(self.snapshot)
        for port in state["ports"]:
            port["enabled"] = port["port_number"] in {*self.native["member_ports"], 23}
        state["vlans"] = [{"vlan_id": k, "member_ports": v} for k, v in {10:[5], **module.NATIVE_CP1_MEMBERS}.items()]
        before = copy.deepcopy(state)
        module.check_native_candidate(state, self.native)
        self.assertEqual(state, before)
        for members in (self.native["member_ports"][:-1], [*self.native["member_ports"], 23]):
            with self.assertRaises(ValueError):
                module.check_native_candidate(state, {**self.native, "member_ports": members})
        state["vlans"].append({"vlan_id": 1, "member_ports": [22]})
        with self.assertRaises(ValueError):
            module.check_native_candidate(state, self.native)

    def test_compute_single_write_and_exact_inverse(self):
        self.snapshot["vlans"][0]["member_ports"] = [22,24,25]
        for n, (alias, mac) in module.COMPUTE_ENDPOINTS.items():
            self.snapshot["ports"][n-1]["port_name"] = alias
            module.check_compute_identity([{"adr": mac, "prt": n-1, "vid": 1}], n)
            target = module.compute_target(self.snapshot, self.compute, n)
            expected = copy.deepcopy(self.snapshot)
            expected["port_vlans"][n-1]["vlan_receive"] = "Only Untagged"
            self.assertEqual(target, expected)
            self.assertTrue(module.ingress_state_allowed(self.snapshot, target, target))
            self.assertEqual(module.compute_target(target, self.compute, n), target)
            for rows in ([], [{"adr":mac,"prt":n,"vid":1}], [{"adr":mac,"prt":n-1,"vid":20}],
                         [{"adr":mac,"prt":n-1,"vid":1},{"adr":mac,"prt":21,"vid":1}]):
                with self.assertRaises(ValueError):
                    module.check_compute_identity(rows, n)

    def test_compute_refuses_protected_or_tagged_port(self):
        for n in (8, 22, 24, 25, 26):
            with self.assertRaises(ValueError):
                module.compute_target(self.snapshot, self.compute, n)
        with self.assertRaises(ValueError):
            module.check_compute_identity([{"adr":"0023247a8796","prt":1,"vid":1}], 2)
        self.snapshot["ports"][3]["port_name"] = "cp2.pve"
        self.snapshot["vlans"][0]["member_ports"].append(4)
        with self.assertRaises(ValueError):
            module.compute_target(self.snapshot, self.compute, 4)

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

    def test_old_memberships_cannot_change_worker_or_recovery_ports(self):
        live = [{"vlan_id": vid, "member_ports": ports} for vid, ports in module.NATIVE_CP1_MEMBERS.items()]
        module.guard_native_memberships(live, copy.deepcopy(live))
        for port in (2, 8, 26):
            candidate = copy.deepcopy(live)
            candidate[0]["member_ports"] = [*candidate[0]["member_ports"], port]
            with self.assertRaises(ValueError):
                module.guard_native_memberships(live, candidate)
            with self.assertRaises(ValueError):
                module.guard_native_memberships(candidate, live)
        old = module.desired_table(live, module.RETIRED_MEMBERS)
        with self.assertRaises(ValueError):
            module.guard_native_memberships(live, old)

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