# VLAN Client Migration And Physical Checks

The network-owned VLAN milestone is accepted. These onsite tasks remain pending
by owner choice; they are not claimed by the wired, DHCP or dual-stack tests.
Management stays native/untagged. The laptop shares CSS326 port 22 with the AP
path; it is not an independent recovery port. GWN Manager serves three
SSIDs on both bands. Use [the current Wi-Fi policy](wifi-architecture.md)
and [IoT PPSK account mapping](iot-wifi-ui.md), not the retired AP profiles.

## Accepted Baseline

| Network | Gateway | DHCP/DNS | IPv6 |
|---------|---------|----------|------|
| Native management | `10.0.10.1` | Technitium `10.0.10.30` | Existing WAN/native IPv6 retained |
| Private, VLAN 20 | `10.0.20.1` | Technitium `10.0.20.30` | Delegated global `/64`, ULA `fde4:cabf:d798:20::/64` |
| Guest, VLAN 30 | `10.0.30.1` on portal VM | Technitium `10.0.30.30`; DHCP on | IPv6 deliberately denied at the portal gateway |
| Local IoT, VLAN 40 | `10.0.40.1` | Technitium `10.0.40.30` | Delegated global `/64`, ULA `fde4:cabf:d798:40::/64`; no internet |
| Cloud IoT, VLAN 50 | `10.0.50.1` | Technitium `10.0.50.30` | Delegated global `/64`, ULA `fde4:cabf:d798:50::/64` |

Active IPv4 pools are `.100-.199`, mask `/24`, lease 24 hours except guest's four-hour lease. Confirmed
reservations remain outside those pools. Expiring migration holds preserve old
addresses for 48 hours; they do not make dynamic-only devices permanently fixed.
The router's `.1` DNS endpoint remains a compatibility proxy through Technitium.

## Move Devices Individually

Use the existing Bitwarden `owl-red-wifi-*` credentials. No password
change is required. Do not repeat the accepted key tests or reset
Windows adapters, metrics or DNS overrides as a migration shortcut.

| Device | Target SSID / VLAN | Target address / status |
|--------|--------------------|-------------------------|
| `w1ngz.owl.red` | `owl.red`, 20 | `10.0.20.10`; private wireless acceptance already passed |
| LG phone / `paranoid-android.owl.red` | `owl.red`, 20 | `10.0.20.11`; verify per-SSID MAC when moving |
| Bedside tablet | `owl.red`, 20 | Planned `10.0.20.12`; confirm target-SSID MAC before reservation |
| Work laptop `KAM1WL102916` | `owl.red`, 20 | Dynamic only, no permanent fixed lease |
| Ecobee | `owl-red-iot`, 50 | Fresh DHCP and vendor connectivity verified; HA pairing separate |
| Shield | `owl.red`, 20 | `10.0.20.100`; owner moved Wi-Fi and private lease verified; playback is an onsite check |
| Canon printer | `owl-red-iot`, 40 | Fresh DHCP verified; verify printing locally |
| Bambu printer | `owl-red-iot`, 40 | Fresh DHCP verified; qualify LAN-only operation |
| WUUK foyer camera | `owl-red-iot`, 40 | `10.0.40.12`; verify stream/integration when powered |
| WUUK office camera | `owl-red-iot`, 40 | `10.0.40.13`; verify stream/integration when powered |

For each move, record the actual SSID MAC, address/mask, gateway, VLAN-local DNS,
IPv6 addresses and required application result. Change only that device's Wi-Fi
profile; do not release another device's lease. Reconcile the
[canonical registry](../../gitops/technitium/dhcp-reservations.json) through the
same Git owner after verifying identity. Remove a legacy reservation only in
the reviewed device batch, not before the new attachment works.

Private has NAS SMB/Plex, shared ingress HTTPS and narrow local-IoT TCP service
access. Cloud IoT has internet plus NAS Plex TCP 32400, not appliance admin.
Local IoT cannot initiate routed internet/inter-VLAN traffic. Cross-VLAN mDNS
or broadcast discovery is not enabled; use explicit names/addresses or review
an application-specific discovery requirement. New direct client DNS/DoT/DoQ
on ports 53/853 is denied in both families; arbitrary DoH over 443 is not blocked.

## Home Assistant Device Batch

Keep addressing on DHCP. The account selects the VLAN, not the radio band
or a separate local/cloud SSID. Confirm the application action separately:
print a page, verify a Bambu LAN-only operation, pair the thermostat, or
view the intended camera stream. Do not re-onboard working devices to test
them, publish pairing codes, or equate an association with a working integration.

Camera Wi-Fi is managed through the [Thingino Ansible lane](thingino-cameras.md).

For VLAN 40, expect mask `255.255.255.0`, gateway `10.0.40.1` and DNS
`10.0.40.30`. For VLAN 50, expect the same mask, gateway `10.0.50.1` and
DNS `10.0.50.30`. If a device gets a different address, report its Wi-Fi MAC
and lease before changing reservations; a camera's recorded network identity
may differ from its Wi-Fi interface.

Do not factory-reset devices or remove working legacy reservations before the
new connection is verified. If a camera requires cloud access or lacks a
usable local protocol, record that limitation rather than opening internet
access or assuming RTSP/ONVIF support. There is no blanket cross-VLAN discovery
or HA firewall exception: verify moves first, then add only the integration's
required unicast/discovery paths. Do not use the private or internet-only guest
SSID as an IoT workaround.

## Apartment RF Walk

- [ ] Measure the weakest normal-use locations and each camera/printer position.
- [ ] Record exterior spill from an accessible location outside the apartment.
- [ ] Record the Grandstream's actual power, channel, band and BSSID with each measurement; do not transfer the retired AP's power limits.
- [ ] Record additional client types; one successful client is not a coverage survey.

The 900-sq-ft area and power caps do not guarantee an RF boundary at the walls.

## Future Physical Network Changes

The November 30 authenticated SwOS 2.18 readback had **no VLAN 1 table row**.
VLANs 20/30/40/50 had exactly ports 22/24/25; the legacy tagged VLAN 10 row
was only on disabled port 5. All enabled ports had native PVID 1 and Optional
filtering. Ports 14/16 received only untagged traffic; the rest received Any.
Windows selected wired Ethernet for the switch, but that path is downstream
of shared port 22, not a second way into the switch.

| Port(s) | Classification for the next physical check |
|---|---|
| 2/4/6/8 | Native compute candidates. No host VLAN interfaces, Proxmox guest NIC tag/trunk settings or Talos VLAN links observed. Preserve until physical and guest requirements are confirmed. |
| 10/12 | Storage-host management bond members. No host VLAN links observed; preserve the pair and test failover separately. |
| 14/16 | Dedicated IPMI/PDU; retain the existing untagged receive policy and management reachability. |
| 22/24/25 | Hybrid native + client trunks. The edge host actually has VLAN interfaces for all four client networks. Do not convert these to access ports. |
| 23/26 | WAN-labelled port with no active link / live NAS uplink. Do not include either on a guessed native membership list. |

This classifies dependencies, not an apply-ready membership table. Keep the
disabled ports disabled. First identify and test an **independent** native
recovery path and save the switch preimage. Only then review a single port's
membership and inverse; keep the management path unchanged throughout.

- [ ] Test a spare wired recovery client/port before switch filtering or management tagging. CSS326 has no serial console; reset is last resort.
- [ ] Verify actual patching and any remaining BMC/PDU/static-appliance masks before moving their paths.
- [ ] Assign wired access-port PVIDs only in a reviewed, physically verified batch; never infer them from a port label.
- [ ] Preserve hybrid trunks 22/24/25. Verify a separate wired client on a physically identified CSS326 port can log into the switch without going via port 22 or Wi-Fi. A link light, a port label or the retired AP's LAN4 does not prove recovery.
- [ ] Plan tagged management VLAN 10 independently; native management is the accepted current design, not a failed migration.
- [x] Activate guest DHCP/SSID with the separate off-AP gateway after genuine DHCP, HTTPS consent/native Authmon, established revocation and private/IPv6 denial acceptance. The guest profile is now enabled on both bands; reconnect consent and cross-band isolation are separate tests.

No physical task above is automatically completed by the infrastructure evidence.