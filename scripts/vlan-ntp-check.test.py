import importlib.util
import json
from pathlib import Path
import struct
import unittest


spec = importlib.util.spec_from_file_location("ntp", Path(__file__).with_name("vlan-ntp-check.py"))
ntp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ntp)


def reply(origin=1_000_000, arrival=2_000_000, departure=3_000_000, flags=0x24, stratum=4):
    return bytes([flags, stratum]) + bytes(22) + struct.pack("!QQQ", origin, arrival, departure)


class NtpChecks(unittest.TestCase):
    def test_synchronized_correlated_reply(self):
        self.assertEqual(ntp.decode(reply(), 1_000_000, 4_000_000), {"stratum": 4, "offset_ms": 0.0})

    def test_unusable_controls(self):
        for data in (b"", reply(flags=0x23), reply(flags=0xE4), reply(flags=0x14),
                     reply(stratum=0), reply(stratum=16), reply(origin=1), reply(arrival=0),
                     reply(departure=0), reply(arrival=4_000_000)):
            with self.subTest(data=data), self.assertRaises(ValueError):
                ntp.decode(data, 1_000_000, 4_000_000)

    def test_era_rollover(self):
        self.assertEqual(ntp.timestamp(0), 2_208_988_800 << 32)
        self.assertEqual(ntp.delta(2, ntp.MODULUS - 2), 4 / ntp.SECOND)

    def test_probe_targets_match_serving_scope_manifest(self):
        scopes = json.loads((Path(__file__).resolve().parents[1] / "gitops/technitium/dhcp/scopes.json").read_text())
        self.assertCountEqual([(s["dnsServers"], s["ntpServers"]) for s in scopes if s["enabled"]],
                              [(f"10.0.{v}.30", f"10.0.{v}.1") for v in ntp.VLANS])


if __name__ == "__main__":
    unittest.main()
