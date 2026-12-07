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
| MOVA robot vacuum | `owl-red-iot`, 50 | MAC-bound account ready; last observed at `10.0.20.105` on VLAN 20. Verify a fresh VLAN 50 lease and WAN connectivity after changing the vacuum's saved Wi-Fi. |
| Shield | `owl.red`, 20 | `10.0.20.100`; owner moved Wi-Fi and private lease verified; playback is an onsite check |
| Canon printer | `owl-red-iot`, 40 | Fresh DHCP and private-client IPP job validation verified; physical printing still unconfirmed |
| Bambu printer | `owl-red-iot`, 40 | Fresh DHCP verified; qualify LAN-only operation |
| WUUK foyer camera | `owl-red-iot`, 40 | `10.0.40.12`; verify stream/integration when powered |
| WUUK office camera | `owl-red-iot`, 40 | `10.0.40.13`; verify stream/integration when powered |

For each move, record the actual SSID MAC, address/mask, gateway, VLAN-local DNS,
IPv6 addresses and required application result. Change only that device's Wi-Fi
profile; do not release another device's lease. Reconcile the
[canonical registry](../../gitops/technitium/dhcp-reservations.json) through the
same Git owner after verifying identity. Remove a legacy reservation only in
the reviewed device batch, not before the new attachment works.

On Dec 1 the Windows client on `owl.red` (5 GHz) used source `10.0.20.10`
to query the Canon's `/ipp/print` endpoint at `10.0.40.10:631`.
`Get-Printer-Attributes` returned accepting-jobs and support for
`Validate-Job`; validation of the advertised `application/pdf` format
returned IPP success. No job was created or document sent. This verifies
the private Wi-Fi printing path through job validation, not printed output.

At 09:19 UTC on Dec 1 a one-page print preflight reached the Canon from
that same Wi-Fi client. The printer reported idle, accepting jobs and zero
queued jobs, **but `printer-state-reasons` contained `toner-empty-error`**.
No document was submitted or queued. The router's VLAN 40 neighbor matched
the declared printer MAC; the active DHCP lease list did not contain the
address or MAC at that moment. Do not infer a new address from the missing
lease. Clear the consumable fault at the printer before testing paper output.

The tablet's pinned historical SSH endpoint returned `No route to host`.
Neither the old management address nor the planned private address appeared
in the active leases. This does not identify a target-SSID MAC. Keep the
private reservation pending until the tablet is observed on that SSID.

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
filtering. Ports 14/16 initially received only untagged traffic; 4/6/2 have
since passed the [compute access-port rollout](wifi-architecture.md#vlan-audit-and-port-cleanup).
Windows selected wired Ethernet for the switch, but that path is downstream
of shared port 22, not a second way into the switch.

| Port(s) | Classification for the next physical check |
|---|---|
| 4/6/2 | CP2/CP3/worker1: qualified native-only hosts and guests; Only Untagged receive policy applied and read back individually. |
| 8 | CP1: preserve native Optional/Any on this independent recovery path. |
| 10/12 | Storage-host management bond members. On Dec 1 both members had carrier, `obnic0` was active, and `bond0`/`vmbr0` reported only untagged PVID 1. No failover was induced. |
| 14/16 | Dedicated IPMI/PDU; retain the existing untagged receive policy and management reachability. |
| 22/24/25 | Hybrid native + client trunks. The edge host actually has VLAN interfaces for all four client networks. Do not convert these to access ports. |
| 23 | WAN-labelled port with no active link at last switch inspection; excluded from the native LAN proposal. |
| 26 | MAC-verified live NAS and independent native recovery uplink; included in the read-only proposal and protected from access-port writes. |

The [switch source](../../ansible/switch_configs/css326.yml) now declares a
**read-only** VLAN 1 candidate covering the twelve enabled LAN ports, including
the storage bond pair and recovery/hybrid links; it excludes disabled ports and
the WAN-labelled SW23. `native-plan` passed against live state with zero
changes. This does not qualify hardware forwarding after adding a global row.
Keep the disabled ports disabled and do not enable Strict or add this candidate
to the general-purpose switch apply as a shortcut.

- [x] Qualify existing native switch access independent of SW22; no spare cable
  is needed. CSS326 has no serial console; a reset is not the rollback plan.
- [ ] Verify actual patching and any remaining BMC/PDU/static-appliance masks before moving their paths.
  On Dec 1, storage had a native IPMI device but no installed LAN reader.
  Its `noexec` policy stopped the temporary reader at `203/EXEC` **before**
  it queried the BMC. No mask, gateway or BMC VLAN setting was obtained;
  no mount option or device setting was changed. Credential-free HTTPS checks
  did not establish a trusted alternative: OpenSSL rejected the PDU's legacy
  renegotiation and did not trust the BMC's self-signed certificate. Neither
  request reached authenticated appliance configuration. Obtain the BMC trust
  anchor independently or use an approved local management path. Do not
  weaken TLS or enable legacy protocols to read a subnet mask.
- [ ] Assign wired access-port PVIDs only in a reviewed, physically verified batch; never infer them from a port label.
- [ ] Preserve hybrid trunks 22/24/25 and native recovery on 8/26. Do not put
  the recovery ports or a global management-access restriction in the batch
  the recovery paths are meant to protect.
- [ ] Plan tagged management VLAN 10 independently; native management is the accepted current design, not a failed migration.
- [x] Activate guest DHCP/SSID with the separate off-AP gateway after genuine DHCP, HTTPS consent/native Authmon, established revocation and private/IPv6 denial acceptance. The guest profile is now enabled on both bands; reconnect consent and cross-band isolation are separate tests.

No physical task above is automatically completed by the infrastructure evidence.

### Switch recovery with existing cabling

| Existing path | Evidence from November 30 | How to use it |
|---|---|---|
| NAS `10.0.10.5` → `eth0` → SFP+2 (SW26) → switch `10.0.10.2` | Direct route, switch neighbor MAC, Digest-authenticated serial/MAC/SwOS 2.18 and native backup. The switch learned the NAS MAC on SW26, VID 1, on two source-bound checks. | Use the NAS's existing local keyboard/display if the operator loses SW22. Remote SSH through SW22 is **not** the fallback. |
| CP1 `10.0.10.11` → `vmbr0`/`nic0` → SW08 → switch | The switch learned CP1's MAC on SW08, VID 1. A one-shot local service fetched the identical authenticated backup **8 seconds after** the SSH launch session closed. The service and credential FIFO were removed. | For a future change that might disconnect the laptop, pre-arm and verify its **specific** timed inverse here before changing the switch. No rollback job is currently armed. |

Two directed checks per host placed **worker1 on SW02, CP2 on SW04, CP3 on
SW06, CP1 on SW08, active storage management on SW10, and NAS on SW26**.
The aliases for 2 and 8 are reversed. Those observations identify the switch
ingress ports, not a passive patch-panel segment. Do not add a temporary
tagged VLAN to port 2 based on the `cp1.pve` alias.

The verified full backup and normalized readback are in the controller's
private `~/.local/state/owl-red/wifi-switch-recovery-hx8nrp_p/`. A root-only,
byte-identical copy is also on the NAS at `/run/owl-swos-recovery-w1kuwmk8/`
so it is accessible without the laptop. NAS `/run` is RAM-backed: refresh
this copy after a reboot and capture a **fresh** baseline for each new change.
No switch login was saved there.

From the NAS local console, the following verifies the saved copy and
authenticates to **the switch** without changing it. `curl` prompts for the
`switch.owl.red` Bitwarden login password; do not put it on the command line.

```bash
(cd /run/owl-swos-recovery-w1kuwmk8 && sha256sum --check SHA256SUMS)
curl --disable --noproxy '*' --digest --user admin --interface 10.0.10.5 \
  --fail --silent --show-error --max-time 6 --output /dev/null \
  --write-out 'switch HTTP %{http_code}, local %{local_ip}\n' http://10.0.10.2/sys.b
```

Expect HTTP 200 from local `10.0.10.5`; an unauthenticated 401 only verifies
reachability. Prefer the reviewed field-level inverse. A whole `.swb` restore
reboots the switch; it was **not** performed as a test. Neither route is
out-of-band for switch-wide failure, loss of power, or a change that blocks
native management on both recovery ports.