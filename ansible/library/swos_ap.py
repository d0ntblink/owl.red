#!/usr/bin/python3
"""Reconcile bounded AP trunks and dedicated native endpoint ingress."""

import copy
import json
import os
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
import requests
import swos.platform as swos_platform
from swos import get_vlans, set_vlans
from swos.platform import PlatformType


RETIRED_MEMBERS = {20: [2, 22, 24, 25], 30: [22, 24, 25], 40: [22, 24, 25], 50: [22, 24, 25]}
NATIVE_CP1_MEMBERS = {**RETIRED_MEMBERS, 20: [22, 24, 25]}
# The SW02 alias is stale. Use the learned worker NIC, not the label, for identity.
COMPUTE_ENDPOINTS = {2: ("cp1.pve", "0023246bdcf9"), 4: ("cp2.pve", "00232470efb0"), 6: ("cp3.pve", "0023246fc24b")}


def ingress_target(snapshot, declared):
    identities = {14: "ipmi.storage", 16: "pdu.owl.red"}
    return endpoint_target(snapshot, declared, identities)


def endpoint_target(snapshot, declared, identities):
    if len(declared) != len(identities) or {item["port_number"] for item in declared} != set(identities):
        raise ValueError("Unqualified endpoint selection")
    if len(snapshot["ports"]) != 26 or len(snapshot["port_vlans"]) != 26:
        raise ValueError("Incomplete native endpoint snapshot")
    result = copy.deepcopy(snapshot)
    for item in declared:
        number = item["port_number"]
        port = snapshot["ports"][number - 1]
        current = snapshot["port_vlans"][number - 1]
        wanted = {
            "port_number": number, "vlan_mode": "Optional",
            "vlan_receive": "Only Untagged", "default_vlan_id": 1,
            "force_vlan_id": False,
        }
        if item != wanted or port["port_number"] != number or port["port_name"] != identities[number] or not port["enabled"]:
            raise ValueError("Unqualified endpoint policy or identity")
        if current not in (wanted, {**wanted, "vlan_receive": "Any"}):
            raise ValueError("Unexpected endpoint VLAN settings")
        result["port_vlans"][number - 1] = wanted
    return result


def compute_target(snapshot, policies, number):
    if number not in COMPUTE_ENDPOINTS or sorted(p["port_number"] for p in policies) != sorted(COMPUTE_ENDPOINTS):
        raise ValueError("Select exactly one qualified compute port")
    if any(number in row["member_ports"] and row["vlan_id"] != 1 for row in snapshot["vlans"]):
        raise ValueError("Compute access port has a tagged membership")
    return endpoint_target(snapshot, [p for p in policies if p["port_number"] == number],
                           {number: COMPUTE_ENDPOINTS[number][0]})


def check_compute_identity(rows, number):
    if number not in COMPUTE_ENDPOINTS or not isinstance(rows, list):
        raise ValueError("Invalid compute identity check")
    locations = [(row.get("vid"), row.get("prt")) for row in rows
                 if row.get("adr", "").lower() == COMPUTE_ENDPOINTS[number][1]]
    if locations != [(1, number - 1)]:
        raise ValueError("Missing or ambiguous native compute MAC on selected port")


def check_native_candidate(snapshot, candidate):
    members = [2, 4, 6, 8, 10, 12, 14, 16, 22, 24, 25, 26]
    if candidate != {"vlan_id": 1, "member_ports": members}:
        raise ValueError("Unreviewed native VLAN membership candidate")
    ports = snapshot["ports"]
    if [p["port_number"] for p in ports] != list(range(1, 27)) or {p["port_number"] for p in ports if p["enabled"]} != {*members, 23}:
        raise ValueError("Unexpected enabled ports; review native membership")
    if [p["port_number"] for p in snapshot["port_vlans"]] != list(range(1, 27)) or any(
        p["default_vlan_id"] != 1 or p["force_vlan_id"] or p["vlan_mode"] != "Optional"
        for p in snapshot["port_vlans"] if p["port_number"] in members
    ):
        raise ValueError("Native port state no longer matches the proposal")
    rows = {r["vlan_id"]: sorted(r["member_ports"]) for r in snapshot["vlans"]}
    if len(rows) != len(snapshot["vlans"]) or rows != {10: [5], **NATIVE_CP1_MEMBERS}:
        raise ValueError("Existing native/client memberships must be reviewed again")


def ingress_state_allowed(before, current, desired):
    if set(current) != set(before) or set(desired) != set(before):
        return False
    if any(current[key] != before[key] for key in before if key != "port_vlans"):
        return False
    if len(current["port_vlans"]) != len(before["port_vlans"]):
        return False
    return all(
        actual in (original, target)
        for original, actual, target in zip(before["port_vlans"], current["port_vlans"], desired["port_vlans"])
    )


def retired_ports(snapshot):
    result = copy.deepcopy(snapshot)
    for number in (18, 20):
        port = result["ports"][number - 1]
        legacy_name = "ap.owl.red" if number == 18 else "pvt-drop-20"
        if port["port_number"] != number or port["port_name"] not in (legacy_name, f"unpatched-{number}"):
            raise ValueError("Unexpected retired port identity")
        port["enabled"] = False
        port["port_name"] = f"unpatched-{number}"
    return result


def desired_table(table, declared):
    base = {20: [2, 18, 25], 40: [18, 25], 50: [18, 25]}
    attached = {20: [2, 18, 24, 25], 40: [18, 25], 50: [18, 25]}
    local_iot = {**attached, 40: [18, 24, 25]}
    active_iot = {**local_iot, 50: [18, 24, 25]}
    guest = {**active_iot, 30: [18, 24, 25]}
    rack = {20: [2, 18, 22, 24, 25], 30: [18, 22, 24, 25], 40: [18, 22, 24, 25], 50: [18, 22, 24, 25]}
    allowed = {int(key): value for key, value in declared.items()}
    if allowed not in (base, attached, local_iot, active_iot, guest, rack, RETIRED_MEMBERS, NATIVE_CP1_MEMBERS):
        raise ValueError("Only the reviewed AP, DNS trunk and CP1 membership states are allowed")
    result = copy.deepcopy(table)
    for vlan, members in allowed.items():
        matches = [row for row in result if row["vlan_id"] == vlan]
        if len(matches) != 1:
            raise ValueError("Missing or duplicate target switch VLAN")
        if vlan == 20:
            prior = ([2, 25], base[20], attached[20], rack[20], RETIRED_MEMBERS[20], NATIVE_CP1_MEMBERS[20])
        elif vlan == 30:
            prior = ([5], guest[30], rack[30], RETIRED_MEMBERS[30])
        else:
            prior = ([5], base[vlan], active_iot[vlan], rack[vlan], RETIRED_MEMBERS[vlan])
        if sorted(matches[0]["member_ports"]) not in prior:
            raise ValueError("Unexpected AP VLAN membership; refusing overwrite")
        matches[0]["member_ports"] = members
        matches[0]["learning"] = True
    return result


def test_table(table, declared):
    result = desired_table(table, declared)
    for row in result:
        if row["vlan_id"] in [40, 50] or (row["vlan_id"] == 30 and any(int(key) == 30 for key in declared)):
            row["member_ports"] = sorted(set(row["member_ports"]) | {2})
    return result


def guard_native_memberships(current, target):
    # SW02 is worker1, not the historical CP1 probe. SW08 and SW26 are recovery paths.
    for port in (2, 8, 26):
        before = {row["vlan_id"] for row in current if port in row["member_ports"]}
        after = {row["vlan_id"] for row in target if port in row["member_ports"]}
        if before != after:
            raise ValueError(f"AP workflow cannot change protected port {port} memberships")


def main():
    module = AnsibleModule(argument_spec={
        "password": {"type": "str", "required": True, "no_log": True},
        "phase": {"type": "str", "choices": ["prepare", "test", "apply", "rollback", "ingress-plan", "ingress-apply", "ingress-rollback", "native-plan"], "default": "prepare"},
        "declared": {"type": "dict", "required": True},
        "ingress_access_ports": {"type": "list", "elements": "dict", "default": []},
        "compute_access_ports": {"type": "list", "elements": "dict", "default": []},
        "compute_port": {"type": "int", "choices": [0, *COMPUTE_ENDPOINTS], "default": 0},
        "native_candidate": {"type": "dict", "default": {}},
        "recovery_directory": {"type": "path", "required": True},
    }, supports_check_mode=True)
    params = module.params
    directory = Path(params["recovery_directory"]).resolve()
    if directory.parent != Path.home() / ".local/state/owl-red" or not directory.name.startswith(("wifi-switch-", "technitium-vlan-")) or not directory.is_dir():
        module.fail_json(msg="An existing private Wi-Fi switch recovery directory is required")
    if not params["password"]:
        module.fail_json(msg="The existing Bitwarden switch login is required")
    swos_platform.detect_platform = lambda *args: PlatformType.SWOS
    from swos import get_system_info, get_links, get_port_vlans, set_port_vlan
    from swos.core import build_post_data, encode_hex_string, parse_js_object
    from swos.platform import PlatformAdapter

    retiring = {int(key): value for key, value in params["declared"].items()} in (RETIRED_MEMBERS, NATIVE_CP1_MEMBERS)

    def snapshot():
        args = ("http://10.0.10.2", "admin", params["password"])
        system = get_system_info(*args)
        if system["serial_number"] != "CAC90C5B5282" or system["version"] != "2.18":
            raise ValueError("Switch identity mismatch")
        ports, native = get_links(*args), get_port_vlans(*args)
        if len(ports) != 26 or len(native) != 26:
            raise ValueError("Incomplete switch response")
        if retiring and any(ports[number - 1]["link_up"] for number in (18, 20)):
            raise ValueError("A retired port has a live link; refusing changes")
        for number, name in [(2, "cp1.pve"), (22, "cab-trunk"), (24, "edge.pve-mgmt"), (25, "sfp1-vyos")]:
            port, vlan = ports[number - 1], native[number - 1]
            if port["port_name"] != name or not port["enabled"] or not port["link_up"]:
                raise ValueError("A required AP/native management port is not ready")
            allowed_receive = ("Any", "Only Untagged") if number == 2 else ("Any",)
            if vlan["default_vlan_id"] != 1 or vlan["vlan_mode"] != "Optional" or vlan["force_vlan_id"] or vlan["vlan_receive"] not in allowed_receive:
                raise ValueError("Native management VLAN settings changed")
        return {
            "ports": [{key: port[key] for key in ["port_number", "port_name", "enabled", "auto_negotiation"]} for port in ports],
            "port_vlans": native,
            "vlans": get_vlans(*args),
        }

    try:
        filename = directory / "ap-switch-before.json"
        current = snapshot()
        if params["phase"] == "native-plan":
            check_native_candidate(current, params["native_candidate"])
            links = get_links("http://10.0.10.2", "admin", params["password"])
            if len(links) != 26 or links[22]["port_number"] != 23 or links[22]["link_up"]:
                raise ValueError("WAN-labelled port state changed")
            module.exit_json(changed=False, verified=True, applied=False)
        if params["phase"].startswith("ingress-"):
            number = params["compute_port"]
            if number:
                scope = (number,)
                filename = directory / f"ingress-compute-{number}-before.json"
                if params["phase"] != "ingress-rollback":
                    response = requests.get("http://10.0.10.2/!dhost.b", allow_redirects=False,
                                            auth=requests.auth.HTTPDigestAuth("admin", params["password"]), timeout=5)
                    response.raise_for_status()
                    check_compute_identity(parse_js_object(response.text), number)
                def target_for(state):
                    return compute_target(state, params["compute_access_ports"], number)
            else:
                scope = (14, 16)
                filename = directory / "ingress-switch-before.json"
                def target_for(state):
                    return ingress_target(state, params["ingress_access_ports"])
            if params["phase"] == "ingress-plan":
                target_for(current)
                if filename.exists() and json.loads(filename.read_text()) != current:
                    raise ValueError("Existing ingress recovery preimage differs")
                if not filename.exists() and not module.check_mode:
                    descriptor = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(descriptor, "w") as output:
                        json.dump(current, output, indent=2)
                module.exit_json(changed=False, verified=True, planned_ports=list(scope), planned_field="vlan_receive")
            before = json.loads(filename.read_text())
            desired = target_for(before)
            if not ingress_state_allowed(before, current, desired):
                raise ValueError("Unrelated ingress drift; refusing apply/rollback")
            target = before if params["phase"] == "ingress-rollback" else desired
            changed = current != target
            if module.check_mode:
                module.exit_json(changed=changed, verified=not changed)
            for number in scope:
                desired_port = target["port_vlans"][number - 1]
                if current["port_vlans"][number - 1] == desired_port:
                    continue
                expected = copy.deepcopy(current)
                expected["port_vlans"][number - 1] = copy.deepcopy(desired_port)
                try:
                    set_port_vlan("http://10.0.10.2", "admin", params["password"], number, vlan_receive=desired_port["vlan_receive"])
                except requests.RequestException:
                    pass
                current = snapshot()
                if current != expected:
                    raise ValueError("Endpoint ingress outcome differs; inspect preimage before retrying")
            if current != target:
                raise ValueError("Endpoint ingress verification failed")
            module.exit_json(changed=changed, verified=True, protected_trunks_unchanged=True)
        if params["phase"] == "prepare":
            guard_native_memberships(current["vlans"], desired_table(current["vlans"], params["declared"]))
            if retiring:
                retired_ports(current)
            if filename.exists() and json.loads(filename.read_text()) != current:
                raise ValueError("Existing recovery preimage differs")
            if not filename.exists() and not module.check_mode:
                descriptor = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "w") as output:
                    json.dump(current, output, indent=2)
            module.exit_json(changed=False, verified=True)
        before = json.loads(filename.read_text())
        expected = copy.deepcopy(before)
        expected["vlans"] = desired_table(before["vlans"], params["declared"])
        staged = copy.deepcopy(expected)
        if retiring:
            if params["phase"] == "test":
                raise ValueError("Retired ports do not support temporary test memberships")
            expected = retired_ports(expected)
        testing = copy.deepcopy(before)
        testing["vlans"] = test_table(before["vlans"], params["declared"])
        if current not in (before, staged, expected, testing):
            raise ValueError("Unrelated switch drift; refusing apply/rollback")
        target = testing if params["phase"] == "test" else expected if params["phase"] == "apply" else before
        guard_native_memberships(current["vlans"], target["vlans"])
        if current == target or module.check_mode:
            module.exit_json(changed=current != target, verified=current == target)
        if current["vlans"] != target["vlans"]:
            try:
                set_vlans("http://10.0.10.2", "admin", params["password"], target["vlans"])
            except requests.RequestException:
                pass
        if current["ports"] != target["ports"]:
            if not retiring:
                raise ValueError("Port changes require the reviewed retirement scope")
            adapter = PlatformAdapter("http://10.0.10.2", "admin", params["password"], platform_type=PlatformType.SWOS)
            fields = adapter.field_map
            data = adapter.get("link")
            for number in (18, 20):
                port = target["ports"][number - 1]
                bit = 1 << (number - 1)
                data[fields.port_enabled] = (data[fields.port_enabled] | bit) if port["enabled"] else (data[fields.port_enabled] & ~bit)
                data[fields.port_names][number - 1] = encode_hex_string(port["port_name"])
            writable = {field: data[field] for field in (
                fields.port_enabled, fields.port_names, fields.port_auto_neg,
                fields.port_speed, fields.port_duplex_config, fields.port_flow_tx, fields.port_flow_rx,
            )}
            try:
                adapter.post("link", build_post_data(writable))
            except requests.RequestException:
                pass
            applied = adapter.get("link")
            if any(applied[field] != value for field, value in writable.items()):
                raise ValueError("Link configuration readback differs; inspect private preimage")
        if snapshot() != target:
            raise ValueError("Switch apply/rollback outcome is not verified")
        module.exit_json(changed=True, verified=True, operator_port_22_native_unchanged=True)
    except (ValueError, KeyError, OSError, requests.RequestException):
        module.fail_json(msg="Scoped AP switch operation failed; values suppressed, inspect private preimage")


if __name__ == "__main__":
    main()