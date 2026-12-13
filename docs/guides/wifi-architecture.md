# Wi-Fi Architecture And Operations

<a id="replacement-ap-target-not-yet-deployed"></a>

## Current Access Point

The Grandstream GWN7660E is managed by production GWN Manager, device MAC
`ec:74:d7:b3:3e:ba`. Native AP Status verified firmware `1.0.27.20` after the
IoT DHCP correction. The three accepted SSIDs are configured on both 2.4 and
5 GHz. Keep names and VLAN/security policy consistent across bands; measured
coverage and throughput remain separate qualifications. Representative VLAN 40
cross-band isolation passed as recorded in
[Decision 024](../decisions/024-single-ssid-iot-ppsk.md).

The owner confirms the installed path: **CSS326 port 22 -> unmanaged switch**,
branching to the **laptop** and the **cabinet MokerLink POE-G083GS uplink 10**.
The MokerLink serves the wall Ethernet jacks, not just IoT devices and the AP.
The AP path continues **MokerLink PoE port 4 -> GWN7660E NET/POE**. The MokerLink
supplies power directly; no separate injector is used. Port 22 is a shared
hybrid uplink, not a dedicated laptop access or recovery port.

The owner confirmed the MokerLink DIP is in **Extend**
on 2026-10-27; leave it unchanged pending a specific need and controlled test.
CSS326 port 22 now retains native management and carries tagged VLANs
20/30/40/50; existing VLAN members and per-port native settings were preserved
and read back. Private and guest service through the installed path are
phone-confirmed.

<a id="cabinet-wired-vlan-20"></a>

**Cabinet wired VLAN 20 (requested, not deployed):** use untagged VLAN 20
for the Shield, laptop and wall jacks. Plugging into an enabled VLAN 20 jack
would grant private LAN access without per-MAC approval. Leave CSS326 port 22
as a hybrid uplink: native infrastructure/PVID 1 and tagged VLANs 20/30/40/50.
At the managed switch, give the AP its own PoE trunk port with the same VLANs
and give wired devices VLAN 20 access ports that reject tagged ingress. An
unmanaged switch can fan out a VLAN 20 access port for wired devices only;
do not put it between the AP trunk and general-purpose jacks. If replacing
only the first unmanaged switch, the AP still needs a separate trunk from
that switch before the MokerLink can serve only untagged VLAN 20.

Verify the AP is still managed at `10.0.10.107`, the wireless VLANs still work,
and the Shield's Ethernet MAC receives a fresh `10.0.20.x` DHCP lease and has
wired internet. Until those paths can be separated, keep port 22's current
PVID: changing it alone would also move the AP's untagged management traffic.

**Installed-path measurement, December 1 UTC:** the already-associated Windows
client (`owl.red`, 5 GHz, channel 36) downloaded two 8 MiB responses from the
internal LibreSpeed backend at **220.54 and 254.44 Mbps**. Two Ethernet
controls on the branch that bypasses the AP measured **503.93 and 207.10 Mbps**.
All four were single HTTPS requests, bound to the appropriate source address
(`10.0.20.10` or `10.0.10.104`); the peer was `10.0.10.201`, TLS verified and
the corresponding physical NIC's received-byte counter rose by at least the
payload size. No route, radio, DIP or client profile was changed. This measures
short-download throughput **with Extend enabled**, not the MokerLink port's
negotiated line rate, the cost versus Extend disabled, sustained throughput,
upload performance or coverage across rooms.

**AP soak in progress:** a [finite monitor](../../ansible/playbooks/ap-soak.yml)
on CP2 is scheduled for five-minute slots from **2026-12-01 05:50** to
**2026-12-08 05:50 UTC**. The first slot recorded switch and AP ICMP replies
and a TLS-verified GWN application readiness response. This is native wired
management-path observation independent of WSL, not wireless client continuity
through a controller outage. A missing slot is unknown, not healthy.
Read the retained counts locally on CP2 with
`python3 /usr/local/lib/owl-ap-soak/sample.py summary`. After the deadline,
read the saved result with `python3 /usr/local/lib/owl-ap-soak/sample.py final`.
The persistent timer includes the original deadline. Its first invocation
at or after that time records one final result without probing or backfilling
slots. If CP2 was offline, closing can happen later. The result reports
coverage and failed checks separately: all 2,016 slots observed does not mean
all checks passed. Before the deadline the final read exits nonzero; an
absent result after the deadline is not a pass. The sampler update preserved
the start marker and verified the installed code hash and timer settings.
The service uses a
dynamic user, no credentials or capabilities, and only the fixed switch, AP
and controller ingress destinations. The date-limited timer and sampler do
not extend an existing campaign on reinstall. To stop it without deleting
evidence, run the same owning playbook with `--limit cp2_pve -e soak_phase=stop
-e soak_allowed=true`. Qualify controller-outage recovery, VLAN 50/guest
cross-band behavior, integrations and real client continuity separately.

### VLAN Audit And Port Cleanup

Manager readback confirms three tagged SSIDs on both bands: private VLAN `20`,
guest VLAN `30` and IoT common VLAN `40` with per-account VLAN `40`/`50`.
The AP bridges clients without NAT; untrusted SSIDs retain client isolation.
Manager's portal is disabled because openNDS owns guest enforcement. The enabled, untagged wizard
SSID `GWN Manager` was archived privately and deleted; only the three intended
tagged profiles remain.

The infrastructure subnet `10.0.10.0/24` currently travels **untagged with
PVID 1**, not as tagged VLAN 10. CSS326 ports `22` (rack/AP), `24` (edge/DNS/guest
gateway) and `25` (VyOS) carry the required client tags plus native management.
Guest routing uses openNDS over its dedicated VyOS transit, not a second direct
VyOS guest gateway; Technitium remains the DHCP authority.

Unused port `18` is removed from VLANs 20/30/40/50 and disabled. Port `20` was
the temporary Telus router, now removed by the owner; it is also disabled. Both
are named `unpatched-<port>`. The bounded switch reconciler saved a private
preimage, verified unchanged active-port/native settings and all writable link
fields, and passed an idempotent repeat. Recovery is under controller-local
`~/.local/state/owl-red/wifi-switch-retire-uLXarQ/`; use the same directory and
`wifi_switch_phase=rollback` through the approved switch playbook to restore
that exact preimage, after reviewing the intended effect of re-enabling ports.

Dedicated native endpoint ports **14 (`ipmi.storage`)** and **16 (`pdu.owl.red`)**
use **Only Untagged / Optional / PVID 1**, with Force VLAN ID off. The bounded
change altered only their receive filters. Full configuration readback and
source-bound wired access to switch, IPMI and PDU management passed; injected-tag
packet tests on the actual endpoint ports remain unperformed. No power action,
global VLAN-table change or trunk change was made.

Compute access ports **4 (CP2)**, **6 (CP3)** and **2 (worker1)** now have the same **Only
Untagged / Optional / PVID 1** policy. Each host and its Talos guest had
native-only networking, and the switch learned the expected host MAC on VID 1
on the selected port before the write. CP2 passed a live apply, rollback to
Any, reapply and no-change repeat; CP3 then passed apply and no-change repeat.
Worker1 followed only after matching its native MAC rather than its stale
port alias; its Talos API, guest portal HTTPS and no-change repeat passed.
Independent readback across the transactions differed only in those three receive
fields. The VLAN table, link configuration, recovery and hybrid trunks stayed
unchanged. PVE quorum and all four Ready nodes with unchanged boot IDs passed
after the writes. No over-the-wire tag-denial claim.

The [bounded switch playbook](../../ansible/playbooks/swos-ap.yml) supports
`ingress-plan`, `ingress-apply` and `ingress-rollback` using the same private
recovery directory and runtime Bitwarden credential. Without `wifi_compute_port`
they reconcile only IPMI/PDU. Set `wifi_compute_port` to `2`, `4` or `6` to reconcile
one compute port; a mismatched native MAC or tagged membership refuses the
forward change. Each transaction has its own recovery directory, with full
native backup and selected-port preimage. This batch used
`~/.local/state/owl-red/wifi-switch-compute-4-60onhbin/`,
`~/.local/state/owl-red/wifi-switch-compute-6-fnuwsrhc/` and
`~/.local/state/owl-red/wifi-switch-compute-2-6w3a9ouj/`.
Restore **2, then 6, then 4** if undoing this batch; use `ingress-rollback` with
the same port and directory. Its
credential must remain in the child environment. The phases reject unrelated
drift and verify each write before proceeding. Rollback restores the exact preimage,
including a partially applied two-port operation. Undo later switch transactions
before using an older preimage; never force a stale restore. These phases do not
enable Strict. The separate `native-plan` phase only compares the candidate
native VLAN 1 membership to current switch state; it has no apply operation.

Port **2**, historically labelled CP1, no longer belongs to VLAN 20. Removing
only that membership retained native host/guest reachability and private Wi-Fi
DNS/gateway access. A subsequent [source-MAC and recovery check](vlan-client-migration.md#switch-recovery-with-existing-cabling)
found **worker1 on 2 and CP1 on 8**. Never reuse that old port-2 CP1 pilot.
Client VLANs 20/30/40/50 now
have members **22/24/25**. Port 2 now also rejects tagged ingress by configured
receive policy; neither this nor removal of an egress membership is Strict mode.

**Functional trunks are not complete ingress isolation.** Other enabled ports
still use Optional/Any/PVID 1. Optional mode does not reject unknown VLANs,
and lacks Strict mode's ingress membership checks. Before enabling Strict, declare
native VLAN 1 membership and recovery access, retain hybrid native/tagged trunks,
and classify remaining access ports to reject client-supplied tags. Do not
blanket-change PVIDs to 10 or enable Strict
without the native membership plan. The unmanaged MokerLink cannot enforce
per-endpoint tag permissions on its shared uplink.

### Bootstrap Discovery And Access

- Management: `ap.owl.red` / `10.0.10.107`, reserved for the verified device MAC
    in Technitium. `gwn-direct.owl.red` identifies the controller's static
    `10.0.10.32`; normal browser access is `https://gwn.owl.red` through ingress.
- SSH login: `admin`; the supplied temporary password remains only in the ignored
    controller secret input under variable `grandstream`. Its file permissions
    were verified as `0600`. Rotate and move it to the established secret store
    during an explicitly scoped credential change; no rotation was performed here.
- Discovery used the existing trusted edge host `10.0.10.3` as the SSH jump.
    The edge neighbor entry matched the MAC above. The AP host key was discovered
    through that host and pinned at controller-local
    `~/.local/state/owl-red/grandstream-discovery/known_hosts`; subsequent login
    enforced strict host-key checking. This is first-use discovery, not independent
    manufacturer identity attestation.
- The native SSH menu's `1` / Status screen supplied the identity above.
    General shell commands are not applicable to this menu.
- A native factory reset switched the AP from embedded Master to Slave.
    The supported SSH menu `11` / Manager Settings was used to set and save
    `10.0.10.32:10014`. The AP then paired with Manager. This is bootstrap only;
    steady-state WLAN configuration is owned by Manager's documented local API.

This guide describes the deployed AP layout and the retained routing and portal
infrastructure. Passwords, API tokens, private keys and recovery snapshots stay
outside Git.

## Local Manager API Qualification

On 2026-10-27, the existing WSL GWN Manager at `https://localhost:8443` was
qualified as a temporary controller-side test environment. It is not the
production endpoint and must not be used as the future Homepage link.

The production hostname and URL are **`gwn.owl.red`** and
**`https://gwn.owl.red`**. The unprivileged NixOS LXC is deployed on edge as CT
`201`, with static native-management address `10.0.10.32/24`, 2 CPU cores,
4 GiB memory and a 24 GiB local root disk. The URL has trusted frontend TLS,
verified backend CA/IP identity and management/owner access restrictions, and
is linked from Homepage. The contact email is `admin@owl.red`.
The initial 6 GiB allocation was reduced live without a service restart. The
vendor stack used roughly 3 GiB; 4 GiB retains working headroom and 512 MiB swap.
No OOM event was observed after the reduction. A 2 GiB limit is not qualified.
The [controller manifest](../../ansible/vars/gwn-manager.json) references the
existing Bitwarden Password Manager entry **GWN Manager**. Reuse that login
username/password when initializing production; do not generate or log a new
login implicitly. API app credentials are separate, instance-specific secrets.

### Proven Controller Behaviour

- The saved vault account successfully logs into the local `/user/app/login`
    account service, then establishes the `/app/login` Manager session. Sending
    credentials directly to the second route fails; that is not proof of a bad
    vault password.
- API Developer Mode was enabled on the temporary WSL instance. Local OAuth
    client-credentials tokens and signed official API requests work without cloud
    authentication.
- An isolated network with a counted zero-AP inventory passed SSID
    create/list/read/update/delete. The disabled, unbound fixture verified VLANs
    20/30/40/50, `2,5` versus `2` band selection, client isolation, WPA2-Personal
    and exact PSK equality. The owned test SSID and network were deleted.
- Security requires **`ssidSecurityType: 1`** as well as
    `ssidEncryption: 3` and `ssidWpaEncryption: 0`. Omitting the security-type
    discriminator defaulted to Open during the disabled test. Always verify
    actual security mode after writes; API success alone is insufficient.
- The official AP-list endpoint returned an empty string for an empty fixture,
    rather than a counted list. The qualification probe independently verified
    native `/app/ap/configure/list` inventory as `total=0` and `result=[]` before
    writes or network cleanup. Do not equate an unrecognized response with zero
    devices.
- Production account login, local API tokens, signed requests, adopted-AP
    configuration and repeated no-change SSID reconciliation passed. Trusted
    `https://gwn.owl.red` returns HTTP 200 through the real ingress. Backend TLS
    uses the controller's generated public CA, not an insecure transport override.

The [local probe](../../scripts/gwn-manager-run.mjs) uses the supported Node 24
runtime, the established private Bitwarden CLI/profile, and built-in HTTPS and
crypto modules. Its self-signed TLS exception is restricted to fixed loopback
`https://localhost:8443`; do not copy it into production. Credentials, cookies,
tokens and PSKs stay out of output. Private API material and sanitized test
records live under `~/.local/state/owl-red/gwn-manager/`, outside Git.

```bash
node scripts/gwn-manager-run.mjs inspect-local
node scripts/gwn-manager-run.mjs api-local
GWN_MANAGER_QUALIFY_ALLOWED=true node scripts/gwn-manager-run.mjs enable-api-local
GWN_MANAGER_QUALIFY_ALLOWED=true node scripts/gwn-manager-run.mjs qualify-local
```

The last two commands mutate only the fixed local test controller. Production
operations use explicit `-production` phases and a separate API credential.
Production backend TLS is verified; the loopback self-signed exception is not
used there. AP-reset permission does not imply unrelated infrastructure changes.

### Production Operations

```bash
node scripts/gwn-lxc-run.mjs plan
node scripts/gwn-lxc-run.mjs inspect
node scripts/gwn-manager-run.mjs inspect-production
node scripts/gwn-manager-run.mjs ap-plan-production
GWN_MANAGER_APPLY_ALLOWED=true node scripts/gwn-manager-run.mjs apply-production
```

The shared policy and vault references are in
[wifi-networks.yml](../../ansible/vars/wifi-networks.yml). Apply compares the
owned SSID fields, stores private preimages, writes only drifted profiles and
verifies WPA2-Personal/AES, PSK, bands, VLAN, enablement and isolation. Repeats
have reported no changes. The AP's native portal stays off: openNDS is the sole
guest-session enforcer. Radio channel/power optimisation remains site work, not
a claim made by SSID read-back.

The [controller root](../../terraform/proxmox/gwn-manager/README.md) documents
the pinned NixOS package, lifecycle and recovery boundaries. Private controller
preimages are not independent backups. Restore testing, backend certificate
renewal, controller-outage behaviour, broader isolation coverage and measured
RF/link performance remain explicit follow-ups. No unrelated guest lifecycle, router
policy, workstation routes or DNS settings were changed for this deployment.

### Captive Portal Decision

Keep the existing Debian/openNDS gateway and the existing portal application for
this cutover. Production DHCP, HTTPS consent, native Authmon, established-session
revocation and private/IPv6 denial passed again before guest activation, and a
phone guest login was confirmed. This is a demonstrated enforcement path.
Grandstream's native portal may simplify the architecture later, but it does
not speak the existing FAS/Authmon protocol. Replacing it requires a separate
review of custom-page integration, IPv6 bypass, expiry/revocation and controller
failure behaviour; do not enable two captive-session enforcers at once.

<a id="intended-ssids"></a>

## Configured SSIDs

The IoT SSID is enabled with a MAC-bound PPSK group. The original seven
devices were moved; the eighth account is for the MOVA vacuum, pending
client-side reassociation. The old `owl.red-iot-local` and
`owl.red-iot-cloud` profiles are removed. The mixed-VLAN DHCP failure was
resolved after the AP firmware update, with bounded acceptance recorded in
[Decision 024](../decisions/024-single-ssid-iot-ppsk.md).
The [shared network profile](../../ansible/vars/wifi-networks.yml)
defines the routed policies; the IoT PPSK profile is UI-owned.

| SSID | Intended bands | VLAN | Gateway | Policy |
|------|----------------|------|---------|--------|
| `owl.red` | 2.4 / 5 GHz | 20 | VyOS `10.0.20.1` | Private clients; canonical VyOS rules |
| `silence of the lans` | 2.4 / 5 GHz | 30 | openNDS `10.0.30.1` | Portal consent and isolated guest internet |
| `owl-red-iot` | 2.4 / 5 GHz | 40 default; 50 per MAC-bound account | VyOS `10.0.40.1` / `10.0.50.1` | Local-only by default; explicit internet devices |

Retain the private and guest Bitwarden credentials. IoT uses `owl-red-wifi-iot`
in both vault stores. Client isolation on guest and IoT does not replace VLAN
boundaries or firewall policy.
Qualify radio channels, widths and power for this hardware and the site.

## IoT Wi-Fi

See the [UI maintenance guide](iot-wifi-ui.md) for the device accounts,
their VLAN mappings, shared passphrase policy and encrypted import CSV.
The API reconciler skips the UI-owned IoT profile; it continues to manage
private and guest SSIDs. VLAN 40/50 routing, DHCP/DNS and firewall ownership
are unchanged.

Guest and IoT use the supported isolation mode `radio`; the numeric string `0`
is not a valid selection in the installed controller. Representative
bidirectional VLAN 40 cross-band isolation passed with positive controls and
actual BSSID/band checks. Router rules cannot block traffic switched within a
subnet. Custom MAC isolation exemptions are not pair-specific ACLs; keep peers blocked unless an
exception has been qualified. Controller configuration completion does not
independently prove per-device VLAN selection or same/cross-band packet isolation.

## Components And Traffic Paths

```mermaid
flowchart LR
    Internet[Internet / ISP] --- VyOS[VyOS VM 103\nPhysical WAN and LAN]
    VyOS --- Switch[CSS326 switch\nNative management + tagged client VLANs]
    Switch ---|Port 22| Fanout[Unmanaged switch]
    Fanout --- Laptop[Wired controller]
    Fanout ---|Uplink 10| PoE[MokerLink POE-G083GS\nExtend mode]
    PoE ---|PoE port 4| AP[GWN7660E\nap.owl.red / 10.0.10.107]
    AP --- Private[owl.red\n2.4 and 5 GHz / VLAN 20]
    AP --- Guest[silence of the lans\n2.4 and 5 GHz / VLAN 30]
    AP --- IoT[owl-red-iot\n2.4 and 5 GHz / PPSK VLAN 40 or 50]
    Switch --- DNS[Technitium LXC 200\nDHCP + DNS on every VLAN]
    Switch --- PVE[Proxmox vmbr0v30]
    PVE --- Gateway[Debian openNDS VM 104\nGuest 10.0.30.1]
    Gateway --- Transit[Private portless vmbr31\n172.31.30.2 to 172.31.30.1]
    Transit --- VyOS
    Gateway -- HTTPS control --> Ingress[Traefik 10.0.10.201\nguest.owl.red and dns.owl.red]
    Guest -- Pre-auth HTTPS exception --> Ingress
    Ingress -- Backend mutual TLS --> Portal[Astro + TypeScript FAS\nKubernetes guest-portal namespace]
```

Guest internet traverses the gateway VM, then private transit, then VyOS WAN NAT.
The gateway performs no guest SNAT. VyOS's former direct guest gateway on
`eth1.30` is disabled and its static `10.0.30.0/24` route uses `172.31.30.2`.
The physical WAN/LAN passthrough remains on VyOS; no physical NIC is passed to
the portal gateway. QEMU bootstrap networking is recovery-only and never a guest
forwarding path.

## AP Layer 2

The AP must bridge each SSID to its declared VLAN across the native-management
and tagged-client uplink. It must not replace the existing DHCP, DNS, routing,
NAT or captive-session owners. Verify the entire CSS326/MokerLink/AP path before
client cutover; native management reachability alone does not qualify VLANs.

## Address And Service Ownership

Technitium is the sole DHCP/DNS authority, with VLAN-local endpoints
`10.0.10.30`, `10.0.20.30`, `10.0.30.30`, `10.0.40.30`, `10.0.50.30`.
IPv4 pools are `.100-.199` with `/24` masks, normally 24-hour leases and four-hour
guest leases. Reservations are not Wi-Fi profiles: moving a device between SSIDs
must happen on the device before its reservation is migrated.

VyOS owns native/private/IoT routing and their canonical IPv4/IPv6 policy. The
guest gateway owns VLAN 30 forwarding, DNS-only dnsmasq and guest NTP. Its native
time service synchronizes upstream and allows only the guest subnet as clients.

## Guest Authentication And Rules

```mermaid
sequenceDiagram
    participant Client as Guest device
    participant DHCP as Technitium
    participant NDS as openNDS gateway
    participant FAS as guest.owl.red HTTPS FAS
    Client->>DHCP: Genuine DHCP lease / DNS
    NDS->>DHCP: HTTPS DHCP-view-only API read
    Client->>NDS: HTTP captive detection
    NDS-->>Client: HTTPS FAS handoff, hashed client ID
    Client->>FAS: Load notice and signed browser-bound offer
    Client->>FAS: Same-origin form POST accepting terms
    NDS->>FAS: Restricted Authmon poll
    FAS-->>NDS: Short-lived consent record
    NDS->>NDS: Native authorization and firewall mark
    NDS->>FAS: Native acknowledgment
    FAS-->>Client: Access granted
    Client->>NDS: Authorized routed internet traffic
```

| Boundary | Enforcement |
|----------|-------------|
| Unauthenticated guest | Internet denied; only required local DNS/NTP/discovery and portal HTTPS are available |
| Portal exception | `10.0.10.201:443` only; VLAN 30 requests for other shared-ingress administration hosts are denied |
| Authenticated internet | Native openNDS authorization mark plus fresh DHCP facts; routed only through `portal-transit` |
| Private destinations | Guest RFC1918/non-public destinations denied, except the exact portal service exception |
| DNS bypass | Guest routed port 53 denied; use the VLAN-local Technitium resolver |
| IPv6 | Guest forwarding denied until equivalent enforcement is separately qualified |
| Lease facts | Dedicated DHCP-view-only token; refresh every 10 seconds; kernel facts expire within 30 seconds |
| Flow offload | Freshness checks run before offload in both guest/transit directions |
| Revocation | Native BinAuth extension removes only the matching guest's preemptive queue and conntrack entries |
| Daemon failure | Independent forward chain defaults to drop; native stop hook closes forwarding |
| Portal control | Source-restricted Authmon ingress, overwritten proxy header and backend mTLS; no direct pod bypass |

VyOS transit rules `6100-6140` permit only scoped portal control, guest portal
access and accepted WAN egress, with private-range denial. NAT `6130` is guest
WAN masquerade; `6140` is the gateway's own WAN egress. Other VLANs retain their
canonical rules; no broad inter-VLAN exception is implied by an SSID name.

The portal requires a signed, short-lived browser-bound offer and same-origin
form POST. `Referrer-Policy: same-origin` preserves browser consent Origin without
leaking handoff URLs cross-site. Origin, signature and cookie checks remain on.
Native Authmon startup clearing must finish before acceptance readiness is claimed.
The current guest session policy is 120 minutes in the gateway's `sessiontimeout`
and the FAS Authmon response. The gateway leaves `authidletimeout` at its
120-minute default. A future 24-hour policy must align all three values.
`allow_preemptive_authentication=0` prevents grants before preauthentication;
it does not revoke an already-authorized session when a device disconnects from
Wi-Fi. The current gateway has no qualified AP-disassociation signal, so a
timeout change alone cannot guarantee a fresh consent prompt on every reconnect.
Prove that behavior with an actual client before claiming it. DHCP option 114 is
not advertised without a truthful, client-specific CAPPORT endpoint; normal
captive detection is used.

## Configuration Owners

### Trusted Private LAN

The owner-only `owl.red` SSID is private VLAN 20, `10.0.20.0/24`, with client
isolation disabled. Wired and wireless devices on that private VLAN have the
same trust level; application allowlists must not single out the laptop's
`10.0.20.10/32` address. The approved application policy admits native management
`10.0.10.0/24` and the whole private `10.0.20.0/24`, while retaining normal
application authentication. No extra SSID, VLAN or per-phone exception is needed.

Guest VLAN 30 and IoT VLANs 40/50 remain untrusted. Their existing isolation,
portal/lease enforcement and narrowly scoped service exceptions are unchanged.
This is not permission to bridge VLANs or allow guest/IoT administration.

Application allowlists and routed infrastructure access are separate layers.
Both are configured for this IPv4 trust model. Native VyOS rule 2810 accepts
`eth1.20` / source `10.0.20.0/24` toward `eth1` / native management
`10.0.10.0/24`, without the former ingress-host/TCP-443-only restriction.
Existing client DNS-egress restrictions and all guest/IoT rules remain in place;
this does not add general access from private devices to every other VLAN.

The exact three-field rule change was reviewed under native commit-confirm,
verified with retained management/API/service access, then confirmed and saved.
The dedicated [access playbook](../../ansible/playbooks/private-lan-access.yml)
uses guarded `plan`, `trial` and `confirm` phases and requires reload, not
reboot, rollback. It refuses an unexpected rule or candidate; it is not a
routine health check. Do not apply the full Wi-Fi gateway playbook just to
change this access policy. IPv6 rules were not broadened by this IPv4 change.

Application verification included a trusted-TLS Jellyfin request sourced from
private `10.0.20.1` returning 200 and an in-cluster source outside both trusted
subnets returning 403. That is a policy test, not a physical phone/RF test.

### Bambu LAN-Only Access

Wired native management and private Wi-Fi are separate subnets, not one
broadcast domain. Native management has broader routed IoT access; private
Wi-Fi's generic local-IoT rule allows only TCP `80,443,554,631,9100`.
That rule does not cover Bambu Studio's LAN-only protocols.

The source rule `2821` (`OWL-PRIVATE-BAMBU`) permits only `10.0.20.0/24` on
`eth1.20` to the A1 at `10.0.40.11` on `eth1.40`, TCP
`990,6000,8883,50000-50100`: implicit FTPS, A1 video, MQTT and passive FTP data.
Established replies use the existing stateful return rule; this does not allow
IoT devices to initiate connections into the private network or reach the WAN.
The rule was deployed on 2026-11-03 through an explicitly approved ten-minute
native confirmed-commit trial, then confirmed and saved after acceptance.
Wi-Fi-bound Windows probes from `10.0.20.10` to ports `8883`, `990` and `6000`
failed before the trial and passed afterward, with Ethernet left connected for
recovery. Every other forward rule remained byte-identical; router SSH and
trusted management HTTPS remained available. The owner confirmed Studio status
and camera worked. No print or authenticated file upload was performed as a
test; passive transfer ports follow the vendor's documented requirements.

A subsequent Studio 2.9.1.70 calibration job exposed a separate unresolved
symptom: switching from Device to Calibration reported a connection failure,
and calibration progress/time/layer information was unavailable. The active
Studio process had an established Ethernet connection to printer TCP `8883`;
packet-header capture showed recurring printer data and client acknowledgments.
This establishes transport activity, not correct MQTT payload processing or
calibration integration. No additional status port was established as missing;
no further firewall exception or printer restart was attempted during the job.
Calibration-tab behavior and ordinary print-progress reporting remain unverified.

Private preimages and issuance/acceptance receipts are under controller-local
`~/.local/state/owl-red/bambu-private-access-yYRQPb/`. The exact inverse is
deleting only rule `2821`, after a fresh review under native confirmed commit;
do not restore the full router snapshot over unrelated later changes. Do not
apply the full Wi-Fi gateway playbook just to change this one exception.

For a printer already in LAN-only mode, use Bambu Studio **Device > No Printer >
Bind with Access Code**, entering `10.0.40.11` and the code from the printer
directly into Studio. Never put the code in Git or troubleshooting output.
Discovery uses UDP multicast/broadcast `1990/2021`, not ordinary routed TCP;
opening these TCP services does not relay discovery. Bambu documents IP/code
binding for separate VLANs and notes that it may need repeating after Studio
restarts. No multicast relay, VLAN bridging or global firewall bypass is needed.

Verify from the actual private Wi-Fi path: both connected Ethernet and Wi-Fi
can otherwise make a successful probe use Ethernet. Require control/status,
file-transfer access and the desired camera function, not merely discovery or
a successful TCP handshake. Do not start a print solely as a network test.
See Bambu's [port list](https://wiki.bambulab.com/en/general/printer-network-ports)
and [cross-subnet binding guide](https://wiki.bambulab.com/en/knowledge-sharing/enable-lan-mode).

| Surface | Source |
|---------|--------|
| AP hardware and cabling | [Device inventory](../device-inventory.md#ap-main), [MokerLink decision](../decisions/023-mokerlink-poe-rack-switch.md) |
| Shared SSID names and network policy | [Wi-Fi network profile](../../ansible/vars/wifi-networks.yml) |
| AP configuration, firmware and recovery | GWN Manager; private/guest API reconciliation, UI-owned IoT PPSKs and operator-run verified firmware maintenance; independent restore testing remains open |
| Router policy and guarded switch VLAN operations | [VyOS playbook](../../ansible/playbooks/vyos-wifi.yml), [SwOS playbook](../../ansible/playbooks/swos-ap.yml) |
| Guest bridge, native guard/services and lease refresh | [gateway playbook](../../ansible/playbooks/guest-portal-gateway.yml) |
| Private transit and VyOS confirmed handoff | [bridge preparation](../../ansible/playbooks/guest-portal-transit.yml), [router playbook](../../ansible/playbooks/guest-portal-router.yml) |
| DHCP scopes/reservations and DNS | [Technitium](../../gitops/technitium/README.md) |
| FAS deployment, TLS and route restrictions | [Fleet bundle](../../gitops/guest-portal/portal.yaml) |
| Portal application and container build | [standalone app repository](https://github.com/d0ntblink/owl.red-guest-captive-portal) |
| VM lifecycle and caveats | [gateway root](../../terraform/proxmox/guest-portal/README.md), [VyOS root](../../terraform/proxmox/vyos-vm/main.tf) |

No staging/preparation run is a routine production health check: those commands
can stop serving when explicit maintenance is granted. The live gateway guards
refuse accidental maintenance by default. Do not run a VyOS VM lifecycle apply
for a Wi-Fi task: the pinned provider previously restarted it despite `reboot=false`.

## Acceptance And Remaining Checks

Production namespace acceptance has passed genuine Technitium DHCP, pre-auth
denial, HTTPS consent/native Authmon, established TLS revocation, private/admin
denial and IPv6 denial. The owner also confirmed a real guest-browser login after
the referrer-policy fix. This is not an RF coverage survey or universal handset
compatibility certification. Device playback, roaming, weak-spot coverage and
future hardware/radio expansion remain explicit onsite follow-ups.