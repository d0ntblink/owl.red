# Decision 024: Single-SSID IoT With MAC-Bound PPSK VLANs

## Status

Accepted on 2026-11-17. The observed mixed-VLAN DHCP failure was resolved after
upgrading the GWN7660E to 1.0.27.20. Representative bidirectional VLAN 40
cross-band isolation passed after correcting the stored isolation mode.
Merkury's offline application functionality remains unverified.

## Context

Local-only and internet-dependent IoT devices previously used separate SSIDs.
The selected interface is one SSID with explicit per-device VLAN assignment,
wireless peer isolation and a short shared passphrase for manual entry.

## Decision

- Use `owl-red-iot`, PPSK without RADIUS, WPA2/AES and both radio bands.
- Keep VLAN 40 local-only and VLAN 50 internet-enabled. Bind every PPSK account
  to its device MAC, one-client limit and explicit VLAN. Ecobee and Typhur use
  VLAN 50. Merkury used temporary VLAN 50 onboarding and then returned to 40.
- Use one shared two-word passphrase separated by one space, stored in both
  Bitwarden products as `owl-red-wifi-iot`. MAC binding is not strong identity;
  sharing a phrase loses independent per-device credential rotation.
- Version the complete import CSV with Ansible Vault encryption and a separate
  random key in Bitwarden. Never commit the usable plaintext import.
- Keep PPSK accounts UI-owned. The API runner skips ordinary reconciliation
  of the IoT profile; bounded operator changes verify exact readback.
- Retire `owl.red-iot-local` and `owl.red-iot-cloud`. Keep `owl.red` and
  `silence of the lans`, retaining their names, VLANs, credentials and portal
  ownership. The two obsolete profiles were removed with private restore
  preimages retained.
- Preserve Technitium DHCP/DNS ownership, VyOS routing/firewall policy and
  native management access. Do not enable AP DHCP or a second enforcement lane.

## Acceptance And Recovery

Both cameras moved to the new SSID while retaining `10.0.40.12` and `.13`.
They passed gateway access, same-band peer HTTP/ICMP denial and WAN HTTP denial.
The user subsequently moved the remaining devices.

On firmware 1.0.25.34, the AP failed fresh DHCP on the non-common PPSK VLAN.
With common VLAN 40, VLAN 50 clients transmit correctly tagged Discover packets
and Technitium sends matching Offers, without subsequent Request/ACK. With
common VLAN 50, ecobee gets a fresh lease and an established public-service
session, but fresh DHCP then fails for a VLAN 40 camera. This discriminates
the AP's mixed-VLAN forwarding behaviour from a WAN firewall or DNS problem.

The common VLAN remains 40. Pre-upgrade trials of tagging disabled, broadcast/Proxy
ARP, multicast-to-unicast, named isolation mode and equivalent WPA-key
representation did not resolve fresh DHCP and were reverted. No DHCP workaround
remains active. The later supported isolation-mode correction is qualified
below. DNS and Traefik targets are unchanged and verified.

After establishing Ethernet management, the AP was upgraded through GWN
Manager to the model's stable 1.0.27.20 release using the versioned vendor HTTPS
image. Its vendor-published MD5 matched and SHA-256 is recorded in the
[AP manifest](../../ansible/vars/gwn-manager.json). Native AP Status verified
the running version; a Manager schedule's Successful label alone is insufficient.
The security-version update means firmware downgrade is not assumed to be a
safe rollback. Configuration preimages remain private.

Post-upgrade acceptance observed fresh VLAN 40 leases for Canon/Bambu and a
fresh VLAN 50 lease plus an established public-service session for ecobee, with
common VLAN 40 and unchanged PPSK bindings. Both cameras retained gateway
access, peer HTTP/ICMP denial and WAN HTTP denial. Typhur and Merkury were absent
from the native current-client list, so their post-upgrade connectivity is not
claimed from that inspection. Typhur was subsequently verified online at
`10.0.50.100` with bidirectional public-service traffic. No router, switch,
DHCP authority, DNS or Traefik change was required.

A later cross-band test found that stored isolation mode `0` allowed a 5 GHz
VLAN 40 test client to reach both 2.4 GHz cameras on HTTP and RTSP. The installed
controller accepts named values, including `radio`, not `0`. Changing only
IoT's isolation mode to `radio` passed a representative bidirectional test:
test-client-to-foyer HTTP and foyer-to-test-client RDP were denied, while DNS,
camera-local HTTP and gateway-to-test-client RDP controls passed. Actual
BSSIDs/bands were verified around the probes. The temporary MAC-bound account
and client profile were removed; all seven appliance accounts were unchanged.

Guest's matching invalid mode was also corrected to `radio`, preserving every
other guest, private and IoT configuration field. The API reconciler now writes
the supported value and includes isolation mode in drift/readback checks.
Final checks retained camera peer/WAN denial and observed bidirectional ecobee
and Typhur public-service packets. This does not claim broader VLAN 50/guest
cross-band coverage, controller-outage recovery or application integration.

Temporary internet revocation requires actual reassociation/address verification
and removal of the device's retained old-IP connection state where present.
Merkury's return to VLAN 40 was packet-verified: new cloud attempts had no WAN
egress, and only its old VLAN 50 connection state was removed. Mobile-data tests
must distinguish actual cloud control from cached status or local Bluetooth.

## References

- [IoT operation and encrypted CSV](../guides/iot-wifi-ui.md)
- [Wi-Fi architecture](../guides/wifi-architecture.md)
- [Camera configuration](../guides/thingino-cameras.md)
- [Network policy](../../ansible/vars/wifi-networks.yml)