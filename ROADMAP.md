# Roadmap

Unfinished work only. Remove completed items; keep implementation details in
the relevant guides and configuration sources.

## Execution Order

1. Inventory application storage and active writers; qualify permissions and
  database placement without changing existing data.
2. Complete Home Assistant onboarding/integrations and migrate applications in
  small, reversible batches.

<a id="stabilization-gates"></a>

## Deferred Power And Recovery

- [ ] Confirm battery-backed power paths and qualify shutdown ordering/restart
  recovery for the NAS, hypervisors and essential network services without
  unsafe power-loss testing. Keep automatic power actions disabled until qualified.
- [ ] Implement future cloud offsite backups with rclone: select a provider,
  configure encryption and retention, capture application-consistent data and
  verify restores before relying on the copy. Do not treat a destructive sync
  as a versioned backup.
- [ ] Define a PBS datastore and guest recovery path before deploying PBS or
  scheduling protected guest backups.

Reference: [power monitoring and recovery requirements](docs/guides/power-and-recovery.md).

## Shared Storage

- [ ] Inventory and clean shared appdata: identify application directories,
  active writers, obsolete content and retention requirements before changes.
- [ ] Validate each application's permissions, locking and database storage;
  shared SMB storage does not make every database or multi-writer layout safe.
- [ ] Resolve the production-media export constraint before enabling the
  separate Proxmox NFS path. Keep media data, paths and access unchanged.
- [ ] Configure restricted Proxmox shared storage and prove the intended guest
  migration/failover behavior before moving guest disks.
- [ ] Review/import existing root-level ISO files into the Proxmox-visible
  `nas-isos` directories without moving or deleting the originals implicitly.
- [ ] Add backup and scanner service accounts when their consumers and exact
  share permissions are defined; choose a dedicated scanner inbox.

Reference: [storage design and procedures](docs/guides/shared-storage.md).

## Home Assistant And Applications

- [ ] Complete owner onboarding at `https://ha.owl.red` and review the intended
  client access policy before expanding beyond administration sources.
- [ ] Add only the device-specific IoT discovery/service paths needed by Home
  Assistant; keep broad inter-VLAN access and host networking disabled by default.
- [ ] Integrate the thermostat, printers and other selected smart-home devices.
- [ ] Evaluate and set up LocalTuya for compatible devices, confirming local
  control requirements and only the narrowly scoped VLAN access those devices need.
- [ ] When the cameras are powered on, verify each camera's current Grandstream
  2.4 GHz BSSID and update the Thingino association guard. Then verify Wi-Fi,
  DHCP, ONVIF and Frigate streams; do not reuse the retired AP's BSSID or reset
  the cameras to bypass the guard. Camera work is deferred while they are off.
- [ ] Verify Frigate retention cleanup and native UI exports for footage kept
  longer without changing production media or adding a custom camera-SD pipeline.
- [ ] Activate the Open WebUI Fleet bundle and internal DNS, complete owner/API
  onboarding, and verify a WebUI request releases GPU memory without restarting
  persistent Ollama. Review native model presets and the shared-GPU behavior
  alongside Frigate/Plex before accepting broader use.
- [ ] Qualify the deferred Arr/Bazarr SQLite-to-PostgreSQL conversion separately;
  their existing schemas now run on Longhorn by the approved batch exception.
- [ ] Represent Plex in Fleet with a selectorless Service and EndpointSlice,
  private ingress if needed, and health monitoring; keep its container, GPU and
  data on Unraid and preserve direct NAS access. Document that this is an external
  backend, not a Kubernetes-managed pod: container lifecycle and secret delivery
  remain outside Kubernetes. Defer GPU reassignment or runtime migration to a
  separately reviewed change.
- [ ] Choose a consistent certificate issuance/distribution method for
  off-cluster services and automate renewal through their configuration lanes.

<a id="15-subnet-migration-16--24-per-vlan"></a>

## Network Follow-Ups

Reference: [Wi-Fi architecture, intended SSIDs, rules and AP acceptance](docs/guides/wifi-architecture.md).

- [ ] Qualify the declared native VLAN 1 candidate before any global table
  write or Strict filtering; preserve hybrid trunks 22/24/25 and the
  [verified native recovery paths on 8/26](docs/guides/vlan-client-migration.md#switch-recovery-with-existing-cabling).
  Classify remaining access ports and packet-test rejection of injected tags.
  The unmanaged MokerLink cannot enforce per-endpoint VLAN permissions.
- [ ] Move the Shield, laptop and wall jacks to untagged VLAN 20 once the
  [cabinet branch has separate wired and AP ports](docs/guides/wifi-architecture.md#cabinet-wired-vlan-20).
  Keep the AP on native infrastructure and verify wired DHCP and Wi-Fi VLANs
  before retiring the shared untagged path.
- [ ] Qualify Merkury's offline/local control after onboarding.
  [Decision 024](docs/decisions/024-single-ssid-iot-ppsk.md) records the firmware
  and isolation corrections with bounded network acceptance.
- [ ] Evaluate the independent [AP soak](docs/guides/wifi-architecture.md#current-access-point)
  after Dec 8 05:50 UTC; test wireless continuity through controller outage,
  broader VLAN 50/guest cross-band isolation and IoT integrations. The
  installed Extend-mode download path has been measured, not its line rate.
- [ ] Complete the [device migration and physical checks](docs/guides/vlan-client-migration.md):
  target-SSID tablet identity, remaining client placement, RF coverage,
  static-appliance addressing and protected recovery/access ports.
- [ ] Add narrowly scoped device-specific and multicast policies where required;
  verify handset casting/playback and printing without broad management access.
  The [Shield-only discovery repair](docs/guides/guest-wifi-troubleshooting.md#firewall-ordering-and-persistence)
  passed a lease-bound guest test. The [single-record publication guard](gitops/technitium/README.md#single-record-publication)
  is live on CT200; the corrected A record is still local. Coordinate
  publication and verify serving readback separately from handset playback.
  Canon IPP validation passed from private Wi-Fi, but the printer reports
  `toner-empty-error`; no test page was queued.
- [ ] Complete an RF/coverage walk and broader handset captive-browser checks.
  The owner-confirmed browser login and automated guest acceptance already passed;
  these do not establish coverage, roaming or universal handset compatibility.
- [ ] Keep DHCP option 114 absent. The native status qualification coincided
  with an [openNDS abort and automatic restart](terraform/proxmox/guest-portal/README.md#december-1-guest-gateway-incident-and-recovery).
  Qualify a vendor-supported fix, trustworthy client attribution and an HTTPS
  endpoint on an isolated target before any further production trial.
- [ ] Review and increase the openNDS guest session duration from the current
  120 minutes. Align the gateway session and idle timeouts with the FAS Authmon
  session length, then qualify whether a supported AP-disassociation signal can
  revoke an active session so every Wi-Fi reconnect requires consent. A timeout
  alone is insufficient; retain current settings until the end-to-end behavior
  is proven.
- [ ] Qualify GWN Manager backup/restore and backend certificate renewal; rotate
  temporary bootstrap credentials through the established secret store.
- [ ] Confirm cancellation/refund of the earlier GWN7665 order.
- [ ] Extend the existing Tailscale setup with reviewed management routing,
  access rules and split DNS; verify access from outside the home network.
  The Windows workstation reported `NoState`, offline, with no tailnet IP;
  the NAS was online but reported no other online peer and no primary route.
- [ ] Qualify the guest gateway's **upstream** NTP path without widening guest
  access. [All five advertised downstream servers now answer](terraform/proxmox/guest-portal/README.md#guest-facing-ntp-acceptance);
  verify remaining appliance/DHCP clients actually select their advertised
  authority. [Proxmox](docs/guides/proxmox-node-upgrades.md#change-only-the-proxmox-clock-source),
  [Talos](docs/guides/proxmox-terraform.md#talos-time-source) and Unraid have
  been verified separately; DHCP option 42 is not evidence of client use.

## Identity And Observability

- [ ] Qualify the [authentik pilot](gitops/traefik/README.md#internal-sso-evaluation-not-deployed):
  complete actual authentik federation, human MFA/passkey and recovery drills
  before gating any service. A fresh Grafana local login and native API access
  passed an isolated IdP-unavailable trial. Keep Cloudflare Access separate.
- [ ] Validate the [Prometheus/Alertmanager/Grafana plan](docs/guides/observability.md):
  qualify kubelet CA rotation, peak resource/retention budgets and delivery of
  the tested missing/stalled/failing Gatus alerts to the approved operator
  receiver. Isolated webhook routing, repeat suppression, silence expiry and
  resolved receipts passed; no production notification was sent.
  The named-node scrape passed from both the controller and a restricted pod.
  Native Prometheus passed an isolated two-CA rollover and rollback; live
  provisioning of the authentic next node CA has not been demonstrated.
  The [live CP2 budget pilot](docs/guides/observability.md#seven-day-gatus-budget-measurement-active)
  measures two real Gatus client paths until Dec 8 08:55 UTC; first-scrape
  results do not establish peak costs or on-call receipt.
- [ ] Measure source versus accepted log volumes through seven representative
  days, including rotation, gaps and busy-period costs for the
  [preferred Loki design versus ELK](docs/guides/observability.md#general-logs-loki-or-elk).
  Selected sources in all four platform classes have bounded retained-count
  measurements. Physical expiry of a settled old chunk, retained-data
  controls, range queries, cold restore and a 20,000-line count/byte
  reconciliation under 1 CPU / 512 MiB passed on the isolated pin;
  that is not a production-scale retention or ingest-loss guarantee.
  Budget Wazuh's indexer separately; do not deploy parallel general-log stacks.

## Threat Protection

- [ ] Replace the WSL-dependent software-inventory timer with an always-on,
  Fleet-managed Kubernetes CronJob: compare observed deployed identities every
  15 minutes, reuse digest-keyed SBOMs and scan only new/changed identities.
  The [suspended identity CronJob](gitops/software-inventory/observer.yaml) passed
  two live checkpoint runs. Integrate dedicated restricted NAS/Proxmox collection
  and a protected SBOM cache, not an administrator kubeconfig or general SSH key. Add
  deployment-triggered refreshes where useful, retaining periodic reconciliation,
  freshness/failure alerts and a verified handoff before disabling the WSL timer.

- [ ] Extend the [private vendor-aware Atom feed](docs/guides/software-inventory.md#private-personal-vulnerability-feed)
  beyond qualified Alpine 3.23 main and Debian 12/13 stable matches; review CPE-only evidence and
  verify deduplicated notification and recovery at the approved receiver.
  Endpoint/firmware coverage is separate. Daily Grype intelligence refresh and
  offline digest/DB-keyed matching now run independently of deployments.
- [ ] Qualify Suricata rule updates on the pin: the [live loader check](vyos/README.md#passive-ids-check-the-running-rule-engine)
  found **zero rules loaded**. The [pinned engine passed an offline alert/control test](vyos/README.md#offline-alert-acceptance).
  The native updater and 40 passive vendor rules passed isolated load and
  a 20,000-packet benign DNS replay. One isolated engine passed hot reload,
  invalid-candidate refusal, syslog canary delivery and rollback. The live
  [read-only EVE view](monitoring/suricata-events.py) returned anomaly records,
  not signature alerts. Qualify
  production resource limits and retention; prove a
  controlled alert reaches a useful read-only diagnostics view on the pinned
  VyOS build. Start with passive IDS; native service availability does not prove
  working rules or inline IPS. Any blocking path needs separate support,
  throughput/latency, false-positive, failure-mode and rollback qualification.
- [ ] Evaluate Wazuh for endpoint security monitoring, file-integrity monitoring,
  configuration assessment and vulnerability visibility on supported hosts.
  Qualify agent/resource impact, retention and its server/indexer/dashboard;
  use supported remote log collection for appliances such as VyOS rather than
  installing unsupported agents there. Correlate with the inventory/news feed
  without creating duplicate alerts or treating SIEM as network enforcement.
- [ ] Qualify CrowdSec acquisition and actual parsers for a supported source.
  The private LAPI fixture passed administrative exclusion, expiry, revocation
  and outage tests. Native file acquisition and SSH parsing passed source-IP
  attribution and accepted-key controls on synthetic records; CP2's actual
  journal producer was verified separately. Validate journal ingestion,
  real mirror-cache expiry and routed source attribution
  before enabling a single supported enforcement path.
- [ ] Assess remaining Zenarmor-like application/category visibility and control
  gaps after native firewall, Suricata, DNS/reputation filtering and logging are
  qualified. These layers are not equivalent to application-aware inline DPI.
  Prefer supported solutions; do not install an unsupported packet engine on
  VyOS or silently introduce TLS interception or another inline gateway.

Reference: [qualified connection diagnostics, selected feeds and sensor decisions](vyos/README.md#layered-security-requirements).

## Public DNS And External Access

- [ ] Complete [Cloudflare IaC](https://github.com/d0ntblink/cloudflare-iac)
  discovery for Web Analytics and legacy Page Rules with compatible read access;
  retain the separate scoped DNS automation token.
- [ ] Review wildcard/DDNS consumers and remove obsolete public-origin exposure
  without breaking services that still depend on it.
- [ ] Select services for external publication, then configure Cloudflare Tunnel,
  Access policies and scoped connector egress. Keep local administration independent.
- [ ] Evaluate external-dns only if dynamic record management is needed; avoid
  competing writers for records already managed by Terraform.

## Mail

- [ ] Configure per-application Mailgun credentials, sender/reply-to identities
  and notifications when the corresponding applications are deployed.
- [ ] Define bounce/complaint handling, sending limits, retries and credential
  rotation; review DMARC reporting and enforcement separately.
- [ ] Select replacement inbox hosting for `d0ntb.link` and `khodayari.info`,
  preserve required Proton mail and verify aliases, receiving and authenticated
  sending before changing MX records or retiring the existing provider.

Reference: [Mailgun configuration](terraform/mailgun/README.md).

<a id="06-stage-and-accept-the-vyos-replacement"></a>

## Virtualization And IaC

- [ ] Complete protected import/no-op reconciliation for existing NAS/PDM
  workloads where required; do not recreate guests or alter passthrough to adopt them.
- [ ] Replace the attached Talos 1.7.5 recovery ISOs with verified 1.8.1 media
  through a reviewed media-only plan. Preserve disk-first boot and existing PKI;
  machine-configuration generation and future ISO preparation use 1.8.1.
- [ ] Reconcile the Talos Terraform plan with the live machine configurations
  before any apply: resolve HostDNS forwarding, legacy Longhorn/load-balancer
  labels and the worker's cluster-name difference. Document bootstrap, upgrades
  and health checks without regenerating PKI or treating valid source as convergence.
- [ ] Complete reusable VyOS deployment, drift/removal and recovery procedures;
  keep Terraform as VM-lifecycle control and Ansible/native configuration as the router lane.
- [ ] Resolve the guest gateway provider's boot-flag discrepancy without a blind
  apply: native VM 104 reports `onboot=1`. Preserve the running router and gateway;
  see [lifecycle caveats](terraform/proxmox/guest-portal/README.md#recovery-and-lifecycle-caveats).
- [ ] Finish focused operating guides for Fleet, VLAN changes, storage,
  certificates and remote access; document new tool requirements with each feature.

## Cabinet And Physical Documentation

- [ ] Complete and label the patch-panel map, trace remaining cable runs and
  verify switch-to-device paths against the [device inventory](docs/device-inventory.md).
- [ ] Create logical/physical network and rack diagrams, a floor plan and
  labelled front/rear photographs; tidy cable management.

## File Migration

- [ ] Inventory OneDrive usage and select the Google Drive account/storage plan.
- [ ] Migrate and verify file counts/checksums, update integrations, retain a
  read-only transition copy and retire the previous service after acceptance.

## Optional Evaluations

- [ ] Compare Harbor with a lightweight image cache after storage is qualified;
  justify operational cost, limit cache growth and preserve upstream/bootstrap access.
- [ ] Revisit replicated block storage if NAS-independent application availability
  becomes a requirement; assess node capacity before selecting Longhorn or another backend.
- [ ] Evaluate a Raspberry Pi GNSS/PPS time source if independent precision
  timing is useful; it is not a prerequisite for ordinary LAN NTP.
- [ ] Evaluate Anubis only for deliberately public browser endpoints where
  existing access/bot controls leave a demonstrated gap.