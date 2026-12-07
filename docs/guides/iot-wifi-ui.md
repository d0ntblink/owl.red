# IoT Wi-Fi UI Setup And Maintenance

Manage IoT Wi-Fi at **https://gwn.owl.red** using the **GWN Manager** login.
`owl-red-iot` is enabled on the existing AP with eight MAC-bound PPSK accounts.
The original seven devices were moved according to the user; the MOVA
vacuum's account is provisioned, but its move is not yet verified. The obsolete
`owl.red-iot-local` and `owl.red-iot-cloud` profiles are deleted; private and
guest names, VLANs and credentials are retained. The mixed-VLAN DHCP fault was
resolved by the AP firmware update; see **Firmware And Acceptance** below and
[Decision 024](../decisions/024-single-ssid-iot-ppsk.md).

## Settings

| Setting | Value |
|---------|-------|
| SSID / PPSK group | `owl-red-iot` |
| Client IP assignment | Bridge |
| Default VLAN | 40, local-only |
| Bands | 2.4 GHz and 5 GHz |
| Security | PPSK without RADIUS; WPA2/AES |
| Client isolation | Enabled, Radio mode (`radio`); no Custom MAC exemptions |
| Captive portal / MAC-Based RADIUS / Multi-VLAN | Off |
| Access point | Existing GWN7660E |

All accounts use the same **two-word passphrase with one space**, stored as
`owl-red-wifi-iot` in both Bitwarden Password Manager and Secrets Manager.
Each account has a one-client limit, its device MAC binding and an explicit
VLAN. Shared passwords lose independent per-device credential rotation;
MAC addresses can be spoofed and are not strong device identity.

## Device Accounts

| PPSK account | Device MAC | VLAN | Migration / policy |
|--------------|------------|------|--------------------|
| `canon-printer` | `20:0b:74:a5:15:05` | 40 | Moved; local printing |
| `bambu-a1` | `80:65:99:a1:5f:9c` | 40 | Moved; LAN-only operation |
| `camera-foyer` | `02:7f:f6:05:40:fc` | 40 | Migrated; `10.0.40.12` |
| `camera-office` | `02:2d:1f:56:ee:b8` | 40 | Migrated; `10.0.40.13` |
| `merkury-outdoor-plug` | `a0:92:08:50:a5:e4` | 40 | Returned local-only after online onboarding; cloud attempts blocked; LocalTuya unverified |
| `ecobee` | `44:61:32:08:d6:2c` | 50 | Fresh DHCP and public-service session verified |
| `typhur-air-fryer` | `90:70:69:8e:a1:70` | 50 | Online at `10.0.50.100`; bidirectional public-service traffic verified |
| `mova-robot-vacuum` | `00:ae:f7:13:92:5a` | 50 | Account verified; last DHCP/neighbor readback placed it at `10.0.20.105` on private VLAN 20, not yet on IoT |

The Merkury plug is SKU `1DZ64X306MHR`; offline vendor-app and LocalTuya
operation remain unverified.

For future device setup, select `owl-red-iot` and enter
the phrase from `owl-red-wifi-iot`. GWN cannot push saved Wi-Fi credentials to
those devices. Do not factory-reset appliances just to change Wi-Fi. If app
onboarding needs internet or local phone access, qualify a temporary path
instead of disabling isolation globally.

For the [MOVA vacuum](../device-inventory.md#vacuum-mova), change its saved
network in the owner's app to `owl-red-iot`. Keep it on dynamic DHCP. Confirm
a fresh VLAN 50 lease for the same MAC and a bidirectional public connection
from the resulting address before marking the migration complete. No router,
switch, default VLAN or private-SSID change is required. To revoke this
provisioning, remove only `mova-robot-vacuum` from the group and the encrypted
import; do not delete the group or rotate the shared phrase.

## Tracked Import CSV

The complete CSV is versioned as
[iot-wifi.csv.vault](../../ansible/vars/iot-wifi.csv.vault), encrypted with
Ansible Vault AES-256. Its separate random encryption key is the hidden
`import_csv_vault_password` field on the Bitwarden Password Manager item
`owl-red-wifi-iot`. The two-word Wi-Fi phrase is not the encryption key.

Requirements: Node.js 24, Python 3, the repository's `.venv/bin/ansible-vault`,
the existing Bitwarden CLI 2026.7.0/profile, and `BW_SECRET` in ignored
`env.secret`. See [controller setup](controller-setup.md).

From the repository root:

```bash
node scripts/iot-wifi-csv.mjs export
```

This writes the usable CSV to the ignored
`ansible/artifacts/iot-wifi/owl-red-iot-import.csv`. Upload it through
**Add PPSK > Import** for new accounts. For existing accounts, edit them in
the UI rather than reimporting duplicates. The exact column order is:

```csv
Account Name,Wi-Fi Password,Max Num of Access Clients,MAC,VLAN,Upload Limit (Kbps),Download Limit (Kbps),Email
```

Do not add a Bandwidth Control column. After editing the local CSV, update both
vault stores if the phrase changed, then regenerate the encrypted file:

```bash
node scripts/iot-wifi-csv.mjs seal
```

Only the encrypted file belongs in Git. Neither command changes GWN settings
or automatically synchronizes Password Manager with Secrets Manager.

## Ownership And Checks

The [Wi-Fi policy](../../ansible/vars/wifi-networks.yml) retains separate routed
VLAN 40/50 policies but marks their shared SSID `gwn-manager-ui` owned. The GWN
API reconciler skips them, preventing shared-PSK overwrites or recreation of
the old IoT SSIDs. Private and guest remain API-reconciled; the runner checks
isolation mode as well as enablement. DHCP/DNS remain Technitium-owned;
firewall policy remains VyOS-owned.

After device onboarding or a VLAN change, verify MAC/SSID/VLAN in Manager,
`10.0.40.x` or `10.0.50.x` DHCP addressing, local functions and the intended WAN
policy. Test peer blocking on the same band and across bands; a checkbox is
not packet proof. The two migrated cameras passed gateway reachability, local
HTTP positive controls, bidirectional same-band peer HTTP/ICMP denial and WAN
HTTP denial. Fresh DHCP was observed on both VLANs after the firmware update;
representative bidirectional VLAN 40 cross-band isolation subsequently passed.
The stored isolation value `0` allowed a 5 GHz client to reach the 2.4 GHz
cameras. Setting the supported `radio` value blocked the qualified peer probes
while DNS, camera-local HTTP and gateway-to-test-client controls passed.
Actual BSSIDs/bands were checked around the probes; temporary test access was
removed. Guest isolation also uses `radio`, but broader VLAN 50/guest cross-band
coverage remains separate qualification.
GWN client history can retain the previous SSID; camera-native association
readback is the stronger evidence for those moves. Do not globally disable
isolation or change private/guest networking as an onboarding workaround.

## Firmware And Acceptance

Use the approved GWN7660E firmware reference in the
[AP manifest](../../ansible/vars/gwn-manager.json), currently 1.0.27.20. Version
1.0.25.34 failed fresh DHCP on a non-common PPSK VLAN. Changing the common VLAN
only moved the failure; changing DHCP/firewall policy was not the solution.

The upgrade restored fresh leases on both VLANs while common VLAN 40,
passwords, explicit account VLANs and isolation stayed unchanged. Ecobee's
VLAN 50 public-service connection and both cameras' local-only policy passed.
Typhur subsequently verified online at `10.0.50.100` with bidirectional
public-service traffic. Merkury returned to VLAN 40 at
`10.0.40.100`; its new cloud TCP attempts were observed on VLAN 40 without WAN
egress. Its retained onboarding session from `10.0.50.102` was cleared. Do not
infer current addresses from retained leases or stale controller client history.

For firmware work, retain wired management, private configuration preimages
and a verified model-specific image. Use the versioned HTTPS image path and
check the AP's actual running version afterward; a successful schedule alone
does not prove an upgrade. Firmware security-version changes may prevent a
simple downgrade. No failed forwarding experiment is retained in production.

## Later Maintenance

| Task | UI action and follow-through |
|------|------------------------------|
| Add a device | Add an account with the shared phrase, one-client limit, verified MAC binding and VLAN 40 by default. Update the inventory, local CSV and encrypted copy. |
| Allow internet | Change only that device's PPSK VLAN to 50 after reviewing the need. Reconnect it so VLAN/DHCP state updates; align any reservation/DNS changes through Technitium IaC, not Manager DHCP. |
| Remove internet | Record the device's old IP/MAC, change its PPSK VLAN to 40 and reconnect. Confirm its actual VLAN 40 address, then clear only its verified old-IP connection-tracking state if present. Verify new WAN attempts are denied; never flush the router's whole connection table. |
| Rotate shared phrase | Update both Bitwarden stores, all PPSK accounts and the private CSV, then reconnect all affected devices. Verify the old phrase no longer authenticates; a shared phrase loses independent per-device password rotation. |
| Replace a device | Revoke the old account and add the replacement's verified MAC. Update inventory, allocation source and both CSV forms. |
| Remove a device | Remove/revoke its PPSK and disconnect any existing session using the available client control. Check it cannot rejoin; retire its DHCP/DNS allocation through the owning IaC lane. |
| Firmware/controller update | Take a private backup, review model/version support and qualify PPSK VLANs and isolation afterward. Do not combine upgrades with bulk VLAN changes. |
| Backup/recovery | Use the controller's supported backup/export UI. Treat PPSK exports as secrets; store protected copies outside Git. Restore testing is a separate maintenance operation. |

Guest session length and consent remain openNDS-owned, separate from this guide.

A phone on mobile data can still show cached cloud status or use a local
Bluetooth path on supported devices. For a cloud-only check, disable Wi-Fi and
Bluetooth and refresh the app. A cached online badge is not proof of working
remote control; do not toggle a connected load unless safe.