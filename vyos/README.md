# VyOS Router

VyOS VM 103 is the accepted production router `edge.owl.red`, serving
`10.0.10.1/24` with the original WAN/LAN PCI devices.
The old router VM 100, its 64-GB virtual disk and unused
installer ISO were explicitly deleted after acceptance. Its provider/migration
tooling and host-local cutover recovery directories are retired. Future recovery
uses pinned VyOS media, a private boot-config backup and PVE console access.

The final 2026-10-17 handoff passed native IPv4/default IPv6 routing, delegated
LAN IPv6, verified external HTTPS, DNS, core service and management checks plus
both transaction-correlated `/24` DHCP observation captures. Earlier failed
attempts and recovery remain recorded in [the roadmap](../ROADMAP.md).
The active Terraform defaults now match production; a no-refresh plan against
the state just written by the accepted apply reports no changes.

## Image Qualification

[image.json](image.json) pins official rolling `2026.10.16-0024-rolling` by its
dated release URL, rolling signing key and SHA-256. Its signature/trusted comment
were verified with Minisign `0.11`, and the downloaded digest matches the
official GitHub asset digest. Image metadata reports that exact version, built
on 2026-10-16, build UUID `ae7b6104-8d03-4b05-952b-abd3c725e52b`; its embedded
Git revision is empty, so no commit identity is invented.

The owner explicitly selected rolling after the previously inspected Stream
`2026.03` lacked Suricata. The authenticated rolling filesystem contains its
binary, native CLI schema and configuration implementation, plus native remote
firewall groups. It contains no CrowdSec files. Do not confuse that absence
with CrowdSec being unsupported as an external service or claim it is bundled.

Rolling is a development release. Keep the exact pin, qualify changes before
upgrading, and retain the previous working image and private configuration.
Do not track `latest`, auto-upgrade nightly or install unreviewed router packages.

Native boot and core runtime acceptance are complete. A boot guard keeps IP
application traffic closed until both native default-deny families exist, with
only necessary DHCP/IPv6 control traffic permitted early. This is a mitigation,
not an exhaustive packet-level boot-window certification. IDS rule loading and
real alert coverage remain separate qualification work. Follow
[ADR 022](../docs/decisions/022-vyos-router-replacement.md)
and [Phase 0.6](../ROADMAP.md#06-stage-and-accept-the-vyos-replacement).

## Configuration Ownership

- [baseline.yml](baseline.yml) holds native production host mappings/generic NTP
  upstreams and the production VLAN overlay profile. Existing hostnames are retained
  without an incidental rename. DHCP lease-preservation inputs remain private;
  this is not a second owner of the final Technitium registry.
- [config.boot.j2](config.boot.j2) renders native VyOS bootstrap grammar from an
  explicit router profile, including DHCP WAN, LAN services, key-only SSH,
  default-deny logging and passive native Suricata configuration. It includes
  EVE alert/anomaly events to syslog. The production profile adds lease-preservation mappings, Plex
  reflection, DHCPv6-PD and RA. WAN `ipv6 address autoconf` is required by this
  image to accept the RA-derived default route while forwarding remains enabled.
  Offline tests use synthetic addresses; they do not supply a deployment profile.
- [The production renderer](../ansible/playbooks/vyos-production-render.yml)
  writes a private bootstrap candidate without deploying it. Never replay a
  bootstrap configuration over the running router.
- [The Terraform root](../terraform/proxmox/vyos-vm/main.tf) owns the
  production VM; Ansible owns native configuration and bootstrap
  orchestration. Completed migration-only runners are removed. Preserve one
  config owner and use native candidate/confirmed-commit/save for future work.
- [Credential references](credentials.json) identify the production
  console account in Password Manager and Secrets Manager. Passwords and rendered
  encrypted-password configurations stay outside Git. Automation uses the existing
  controller SSH key with pinned host keys; the dashboard receives no write keys.

Production bootstrap inputs live at
`~/.local/state/owl-red/vyos-production/render-input.json` (owner-only), not a
hard-coded migration-run directory. The production renderer writes a candidate,
not a live deployment. Refresh lease-preservation/WAN inputs before any future
replacement; never replay an old snapshot over the running gateway.

Preflight requires a private copy of the current saved native configuration at
`~/.local/state/owl-red/vyos-production/config.boot` (directory `0700`, file
`0600`). It contains recovery credentials and must not enter Git or chat.

## Passive IDS: check the running rule engine

On November 30 the production router was running Suricata 7.0.10, but its
**running engine reported zero loaded, failed and skipped rules**. An active
unit or an empty alert view must not be reported as signature coverage. Query
the VyOS-generated socket (not the upstream default socket) without reading
traffic, starting an update or modifying the daemon. From the repository root:

```bash
set -o pipefail
ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5 \
  -o HostKeyAlias=edge.owl.red -o UserKnownHostsFile="$HOME/.local/state/owl-red/vyos-known_hosts" \
  -i "$HOME/.ssh/id_ed25519_owl_ansible" owl-ansible@10.0.10.1 \
  'sudo -n /usr/bin/suricatasc -c ruleset-stats /run/suricata/suricata.socket' |
  jq -cse -f vyos/suricata-rule-health.jq |
  jq -e 'if .status == "loaded" then . else .,false end'
```

Nonzero exit means unavailable/invalid statistics, an empty engine or a partial
load. Even `loaded` proves only loader state: qualify feed revision, resource
use, a benign alert, read-only delivery and retention before claiming detection.
The control socket can also issue **writes**: do not mount it into a dashboard
or hand the dashboard this SSH key. No rule update, IPS or traffic injection is
part of this check.

For event counts use the [read-only EVE journal query](../monitoring/suricata-events.py).
It needs **no sudo and no control socket**. Run it on the router through the
same pinned SSH route, using `python3 - --minutes 60` with the script on stdin.
`--sid NUMBER` filters the matched alert count; anomalies stay separate. The
reader checks the journal's trusted unit, executable and transport, rejects
an unreadable producer, and marks a result truncated beyond the newest 5,000
records. Only counts and numeric signature IDs leave the host.

From Nov 30 09:10:33 to Dec 1 09:10:33 UTC, this query found **42 native
anomaly records, zero signature alerts**, no malformed records and no
truncation. This proves EVE syslog delivery for anomalies, not working
signature coverage or an incident. The shared journal used 2.7 GiB; journal
files were present in persistent storage. Neither is a per-sensor retention
guarantee.

### Offline alert acceptance

The [offline test](../scripts/suricata-offline.test.sh) runs Suricata **from
the pinned ISO** rather than a different distribution package. From the
repository root, pass the local signature-verified ISO used in Image
Qualification:

```bash
bash scripts/suricata-offline.test.sh "$ISO"
```

The fixture checks the ISO digest, extracts the engine and matching libraries,
and runs them in a temporary chroot and network namespace with only loopback
and no default route. It needs no sudo, running VyOS guest, third-party rule
feed or real capture. The 7.0.10 engine decoded both fixed TEST-NET datagrams:
the first produced no alert, and the second produced **one** EVE alert with
the expected signature, addresses, ports, protocol and `allowed` action.
Temporary events are removed on exit.

This proves the pinned engine can detect a known benign marker and write its
verdict; it does **not** prove that the production router has loaded a feed or
delivered alerts to syslog or a read-only UI. Qualify those separately. Do
not copy the fixture rule onto the router to make its rule count nonzero.

With the reviewed archive below, `bash scripts/suricata-offline.test.sh "$ISO"
"$REVIEWED_ET_ARCHIVE" --reload` also tests **hot reload and rollback**. The
[reload fixture](../scripts/suricata-reload.test.py) keeps one 7.0.10 process
running on a loopback-only interface. The socket reported **0 → 40 → 41 →
40 → 0** loaded rules, none failed or skipped. The 41st rule is the benign
fixture marker, not a vendor signature. Native preflight rejected an invalid
candidate without replacing the active file. After the marker was added,
exactly one EVE alert reached the fixture's syslog socket; its kernel-supplied
sender PID matched the test engine. The normal message produced no alert,
and the marker stopped alerting after the byte-identical vendor file was
restored. No production interface, control socket or journal was used by
this test. It does not qualify a production updater or authorize a live reload.

The same fixture accepts an optional second argument: the reviewed
[ET Open archive for Suricata 7.0.10](https://rules.emergingthreats.net/open/suricata-7.0.10/emerging.rules.tar.gz).
The [offline update test](../scripts/suricata-et-qualify.py) pins SHA-256
`8722acd9d993c586f302258ab0b4a75980b689abfdf59c7532a7aa81f3f88e0f`
(Nov 30 archive). A later revision requires review, not a bypass of the
pin. The exact original (including upstream notices) is retained privately
at `~/.local/state/owl-red/vyos-rule-qualification/et-open-8722acd9d993c586.tgz`;
downloading the latest archive later is not a reproducible substitute.
The native **1.2.7 updater** merged only the enabled `emerging-dns` and
`emerging-icmp` categories from its offline cache. All **40 enabled rules**
were alerts; the exact SID set matched the selected inputs. Native 7.0.10
`-T --init-errors-fatal` passed at **65,764 KiB peak RSS / 0.292 s** on the
controller. This tests feed processing and config load, **not** per-packet
runtime cost or production alert delivery. The live service still had zero
rules, about 94 MiB current memory and no finite unit CPU/memory cap.
On Dec 1 the loader again returned one engine with zero rules. The
[Terraform root](../terraform/proxmox/vyos-vm/main.tf) declares only VM 103,
and Proxmox reported it running with no VM 102 in the cluster. Do not
toggle `production_active` or restart 103 to obtain an isolated test router.
An independent VyOS runtime is still needed for a router-level trial.
At the Dec 1 capacity check the four non-edge compute hosts reported
2,017–3,685 MiB of unused memory each, less than the existing isolated
preparation profile's 4 GiB. Those are instantaneous readings, not a
permanent placement verdict. The workstation had neither a QEMU system
binary nor writable KVM. No VM was allocated, resized or displaced.

**Offline processing cost, Dec 1.** With the verified ISO and rule archive
above, the following repeats the canary, native rule load and a two-arm replay
inside a fresh cgroup. The replay reads a generated PCAP; it never sends
packets, opens the command socket or reads an interface.

```bash
systemd-run --user --wait --collect --pipe -p CPUQuota=100% -p MemoryMax=1G \
  --working-directory="$PWD" /usr/bin/bash scripts/suricata-offline.test.sh \
  "$ISO" "$REVIEWED_ET_ARCHIVE" --runtime-budget
```

| Same single-threaded replay, 1,920,024-byte trace | Elapsed | CPU | Engine peak RSS |
|---|---:|---:|---:|
| Zero rules | 0.43 s | 0.43 s | 63,816 KiB |
| 40 passive vendor rules | 0.61 s | 0.61 s | 77,340 KiB |

Both runs decoded all 20,000 packets, logged all 10,000 distinct DNS IDs
as both query and answer, and produced zero alerts for these ordinary
exchanges. On 7.0.10 the native `app_layer.tx.dns_udp` counter was 20,000:
it is not a count of complete query/answer pairs. EVE output was about
8.60 MB in each run, including DNS events enabled by the fixture's packaged
configuration. Do not extrapolate that figure to production alert-only logs.
These are short controller runs including startup, not router throughput,
drops, production retention or evidence that the live rules were updated.

## Accepted Wired VLAN Pilot (historical)

The original pilot recorded `eth1.20` as `10.0.20.1/24` and VLAN 20 on
ports 2/25 with learning enabled. **Do not replay that port list.** Current
[switch observations](../docs/guides/vlan-client-migration.md#switch-recovery-with-existing-cabling)
place worker1 on SW02 and CP1 on protected SW08. VLAN 20 now uses the
22/24/25 hybrid trunks. The guarded switch play rejects the historic pilot
against today's inventory. During the original trial the
temporary static client was removed after passing gateway-MAC/ping, DNS, verified
HTTPS and denials for NAS HTTPS/router SSH. All four Kubernetes nodes were Ready
and cp1 management was unchanged before confirmation. IPv6 and DHCP were not
tested or enabled for this pilot; no real clients or AP/SSID paths moved.

[vyos-vlan20.yml](../ansible/playbooks/vyos-vlan20.yml) is the production
`trial`/`confirm`/`rollback` owner. It consumes the same
[command template](../ansible/templates/vyos-vlan20-commands.j2) and
uses `commit-confirm 5 no-prompt`, with private recovery preimages. Confirmation
and boot-config save follow acceptance, never precede it.
[swos-vlan20.yml](../ansible/playbooks/swos-vlan20.yml) and its
[module](../ansible/library/swos_vlan20.py) preserve the complete preimage,
refuse unrelated drift and change only the reviewed row's membership/learning.
Both require `vlan20_pilot_allowed=true` and a fresh private
`vlan20_recovery_directory` under `~/.local/state/owl-red/vlan20-wired-*`.

The [probe](../ansible/files/vlan20-probe.sh) runs only as root on cp1, using
a temporary tagged namespace on physical `nic0`, not a new bridge. It cleans up
on exit. Earlier failed trials were rolled back; coordinated capture identified
disabled switch learning as the return-path blocker. Keep the pilot record,
not its obsolete membership; do not reset the active overlay by loading
the bootstrap candidate.
Evidence is `~/.local/state/owl-red/vlan20-wired-n8rR1M`.

This remains a pilot, not the final VLAN-20 service allowlist or full switch
segmentation. Do not apply the full switch target map or transfer Technitium
authority as part of it. Remaining DHCP/client, AP/SSID and IPv6 work has separate
acceptance gates.

## Layered Security Requirements

These are requested capabilities and qualification tasks, not deployed services:

### Connection diagnostics (available now)

Use the [read-only journal query](../monitoring/firewall-query.py) on the
pinned router. The existing journal is the source; no new search service,
packet capture, dashboard credential or public endpoint is required. From
the repository root, for example:

```bash
ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes \
  -o HostKeyAlias=edge.owl.red -o UserKnownHostsFile="$HOME/.local/state/owl-red/vyos-known_hosts" \
  -i "$HOME/.ssh/id_ed25519_owl_ansible" owl-ansible@10.0.10.1 \
  'python3 - --minutes 15 --chain INP --rule default --verdict drop' < monitoring/firewall-query.py
```

By default only counts leave the router. For authorized local investigation
use `--show --limit 10`. `--until` accepts UTC `YYYY-MM-DDTHH:MM:SSZ`;
filter by `--src`, `--dst`, `--sport`, `--dport`, `--protocol`, `--interface`,
`--chain`, `--rule` and `--verdict`. At most one day / the newest 5,000
candidate events, at most 100 displayed rows. Unknown prefixes are not
classified; missing or capped data does not establish that traffic passed.
This is logged firewall traffic, **not all flows**, DPI, an IDS alert, or a
correlation to a Git revision. Do not copy the administrator's key to a UI.

On December 1 UTC, an unprivileged query parsed 697 records in 15 minutes,
659 matching the default input drop. A second fixed-window query found an
observed event using all the requested fields without exporting its addresses.
The installed firewall had 17 logged `D` rules with actual `drop` verdicts.
The native prefix can abut `IN=` without a space. Verify `_TRANSPORT=kernel`
as well as the anchored native prefix: matching application text is not
kernel verdict evidence.

### Selected reputation feeds (not activated)

| Owner | Selected input | Pilot scope and attribution |
|---|---|---|
| Technitium | [HaGeZi Multi LIGHT](https://github.com/hagezi/dns-blocklists), `wildcard/light-onlydomains.txt`, one plain-domain source | Conservative DNS pilot for a test client/resolver first. The public file had 80,118 entries; preserve the upstream GPL-3.0 notice, source URL, date and digest. No Ultimate/TIF overlap, query logging or upstream disclosure of private names. Live `enableBlocking=true` with no list URLs was **not** proof this list was active. |
| VyOS | [Spamhaus DROP IPv4 and IPv6](https://www.spamhaus.org/blocklists/do-not-route-or-peer/), separate official `drop_v4.json` / `drop_v6.json` | Public WAN-source and LAN-to-public-WAN-destination checks only; never use for east/west management, recovery, VPN, or DNSBL/ASN routing. Upstream metadata counts in the sample were 1,727 v4 and 90 v6 entries. Keep the date, copyright, provider attribution and [terms](https://www.spamhaus.org/blocklists/drop-fair-use-policy/) with original data; no redistribution of raw lists here. |
| Neither | [FireHOL](https://iplists.firehol.org/) | Select **none** initially. Aggregates vary in overlap, secondary-source licenses, private/bogon content and aging. Reconsider one specific source only for a demonstrated coverage gap. No automatic union of lists. |

Use [the input preview](../monitoring/reputation-preview.py) on local copies
from the fixed official HTTPS origins. It checks metadata, freshness,
format/family and obvious protected names/ranges, and outputs counts and a
digest, **never a firewall or resolver update**. For promotion, compare with
the last known-good version; reject unexpected publisher, future/stale date,
empty list, private/management overlap, and count swings over 25% unless
reviewed. Check operator/resolver, certificate renewal, package registry and
critical app dependencies on an isolated pilot. Start with a daily fetch with
jitter, not on every DNS request. Keep the original and the validated prior
generation privately. Retry errors without replacing a good generation;
warn on missed daily refresh and disable **only this optional policy** if
last verified data exceeds seven days. Never turn an empty/failed feed into
an allow-everything firewall or a deny-all DNS rule. On a false positive
record the narrow exception and expiry, notify the owner and send only a
non-private indicator to the provider when appropriate. Roll back only the
added list/group through its existing owner, and recheck DNS, management,
guest isolation and client service. Enforcement remains gated on that trial.

The Dec 1 IPv6 DROP and Light DNS samples passed preview. The IPv4 DROP
sample had the expected 1,727 rows but included one exact duplicate and 33
overlaps between adjacent sorted prefixes. The stricter local preview
**rejected it**. This is not a claim that the publisher's dataset is invalid:
retaining provenance through any normalization is a separate review. No list
was silently flattened, installed or substituted.

### Endpoint and deeper sensor placement

- **Wazuh: no-go on the current worker.** Its [official quickstart](https://documentation.wazuh.com/current/quickstart.html)
  recommends 4 vCPU, 8 GiB and 50 GB for 1–25 agents and 90 days. The worker's
  **total** allocatable CPU is 3.95, before its existing workloads or a
  Loki/metrics budget. Do not “fit” it by removing workloads, under-requesting,
  treating Loki as the Wazuh indexer, or running an agent on Talos/VyOS.
  If separate capacity is funded, start with one supported noncritical host.
  Limit file-integrity monitoring to a named config directory; exclude keys,
  agent databases, containers, media and guest disks. Measure idle/busy CPU,
  RSS, scan IO, lost events and snapshot/restore; map an endpoint alert to the
  same advisory/asset identity as the review feed, not a second page.
- **CrowdSec candidate:** acquire only selected local, attributable events
  into a private engine/LAPI. Start with a supported parser for an actual
  service and test its schema locally; default-deny packets alone are not a
  login-failure scenario. Exclude native management, infrastructure probes,
  gateway/AP control and shared proxy sources. Qualify detection-only against
  synthetic events before considering one [blocklist mirror](https://docs.crowdsec.net/u/bouncers/blocklist-mirror/)
  on private authenticated transport. Check decision creation, absolute expiry,
  revocation, IPv4/IPv6, empty lists and stale snapshots during outage. No
  bouncer is granted write access to VyOS and no policy is active.
  The [1.8.2 LAPI trial](../monitoring/crowdsec-lapi.test.py) ran the actual
  server and SQLite database in a loopback-only namespace with acquisition
  and Central API disabled. A synthetic reader saw a short decision, then no
  decision after TTL expiry; explicit revocation also removed a fresh decision.
  An allowlisted TEST-NET administrative address stayed excluded. Unauthenticated
  reads failed. After stopping LAPI, the endpoint was unreachable, **not**
  an authoritative empty response. This qualifies manual decisions/API, not
  parser detection or a real router's stale mirrored list. To repeat, extract
  `cscli` and `crowdsec` from upstream `v1.8.2/crowdsec-release.tgz` (SHA-256
  `6e0b2add0ff3231dca3db7146834d7fea028215b915e2da39ebe30fc9f11436f`);
  the script checks both executable hashes:
  `unshare -Urn sh -eu -c 'ip link set lo up; exec python3 monitoring/crowdsec-lapi.test.py "$1"' fixture /path/to/binaries`.
  The optional second fixture argument is a directory containing that verified
  archive as `release.tgz` and `syslog-logs.yaml` / `sshd-logs.yaml` from
  [the pinned CrowdSec Hub revision](https://github.com/crowdsecurity/hub/tree/a5e944a6f4d4c2c59003c3bdc6756ff8a858fd45/parsers).
  The fixture verifies both parser hashes and reads the grok dictionaries
  from the release. Native file acquisition attributed a synthetic pre-auth
  disconnect to its exact TEST-NET source; an ordinary accepted-key message
  did not match the SSH parser. Neither produced a decision. A bounded CP2
  journal check found `sshd-session` in `ssh.service` (112 records, 46
  accepted-key messages); only counts left the host. This establishes the
  actual producer and isolated parser behavior, **not** production journal
  ingestion, malicious activity, or a router mirror that expires stale entries.
- **Zeek / Security Onion: do not deploy now.** The current demonstrated
  need (searching rule/verdict and connection fields) is met by the native
  query above. [Zeek](https://docs.zeek.org/en/current/about/monitoring.html)
  adds transaction metadata when placed where the relevant traffic really
  passes. No dedicated mirror/TAP path has been qualified; SW22's unmanaged
  downstream branches do not give complete same-VLAN visibility. TLS does
  not expose application payloads to a passive observer. [Security Onion](https://docs.securityonion.net/en/2.4/hardware.html)
  lists a 4-core/12 GB/200 GB/two-NIC sensor minimum and a 24 GB standalone
  minimum. No capture retention budget or unmet forensic query justifies that
  footprint. Reopen for a specific missing question, verified mirror, privacy
  policy, disk budget and measured drops, not just because encrypted traffic exists.

### Other deployment gates

- Technitium: selected DNS ad/tracker and malicious-domain lists, with source,
  allowlist, refresh and false-positive handling in Git. Final client DNS
  enforcement still waits for the approved resolver handoff; do not add early
  DNS interception or overrides. DNS filtering is not full traffic inspection
  and cannot reliably remove ads served from the same domains as content.
- VyOS: curated IP/CIDR feeds such as Spamhaus DROP and a reviewed FireHOL
  selection. Domain lists and mail DNSBLs are not interchangeable IP feeds.
  Define traffic direction, IPv4/IPv6 coverage, protected infrastructure,
  feed overlap, size, fetch validation, staleness and rollback. FireHOL feeds
  containing bogon/private ranges must not become indiscriminate LAN deny rules.
- Suricata: qualify native IDS first. In a separately approved isolated test, fetch/maintain rules
  through the supported native mechanism, validate rule variables and service
  configuration, and prove a controlled alert reaches the logs. Empty rules or
  a configured service are not coverage. The current capture block has no inline
  interface pair or NFQUEUE rule; new IPS blocking requires a separate decision.
- CrowdSec: qualify an external Security Engine/LAPI, actual log acquisition,
  parsers/scenarios and a remediation component. A candidate is a private
  [Blocklist Mirror](https://docs.crowdsec.net/u/bouncers/blocklist-mirror/)
  consumed by native VyOS remote groups: VyOS owns firewall policy, not a second
  agent rewriting nftables. Pin service versions and declare ownership before
  deployment. Test IPv4/IPv6 decisions, expiry/revocation, valid empty feeds,
  failed refresh, cache staleness and administrative exclusions. Native remote
  groups retain cached data on fetch failure, so expiry is not guaranteed by
  polling alone. Decide a bounded stale-data policy before automatic blocking.
- Tunnelled web traffic: the router sees connector/Cloudflare peers, not the
  original HTTP visitor. Use verified real-client-IP logs and a compatible
  proxy/Cloudflare remediation point, never a blanket router ban on those peers.
  Scope secrets and API access; review Cloudflare plan/quota/failure modes and
  preserve independent local access. Do not expose LAPI publicly to make this work.
- Anubis: optional future anti-bot evaluation for anonymous/public browser
  endpoints only if the chosen Cloudflare protections leave a demonstrated need.
  Access-authenticated private applications may not need it; Tunnel alone is
  transport, not anti-bot protection. Do not break APIs/webhooks/automation or
  turn another browser challenge into a router/Zero Trust migration gate.

Keep detection, visibility and enforcement distinct. None of these layers replaces
mail-service spam filtering or the base VLAN/firewall isolation policy. CrowdSec
decisions and downloaded lists are dynamic data, not a second configuration
authority; their consumption must remain within the reviewed VyOS-owned rules.

## Focused Checks

[The tests](../scripts/vyos-config.test.mjs) render the shared template offline,
run Ansible deployment-refusal checks, generate an ephemeral test SSH key and
clean their private fixture directory. They require no running test guest.
They require Node.js 20+, Python with Ansible/PyYAML, and OpenSSH `ssh-keygen`.
`ANSIBLE_PLAYBOOK` and `PYTHON` can override the default repository venv paths.

For the full native-path check, first create an extraction from the pinned,
signature-verified image. With the documented controller tools on `PATH`:

```bash
install -d -m 0700 "$HOME/.local/state/owl-red" && \
IMAGE_DIR="$(mktemp -d "$HOME/.local/state/owl-red/vyos-image-XXXXXX")" && \
ISO="$IMAGE_DIR/$(jq -r .filename vyos/image.json)" && \
curl --fail --location "$(jq -r .url vyos/image.json)" --output "$ISO" && \
curl --fail --location "$(jq -r .signature_url vyos/image.json)" --output "$ISO.minisig" && \
minisign -Vm "$ISO" -x "$ISO.minisig" -P "$(jq -r .minisign_public_key vyos/image.json)" && \
[[ "$(sha256sum "$ISO" | awk '{print $1}')" == "$(jq -r .sha256 vyos/image.json)" ]] && \
bsdtar -xf "$ISO" -C "$IMAGE_DIR" live/filesystem.squashfs && \
unsquashfs -no-progress -d "$IMAGE_DIR/native-parser" \
  "$IMAGE_DIR/live/filesystem.squashfs" \
  usr/lib/libvyosconfig.so.0 \
  usr/lib/python3/dist-packages/vyos/configtree.py \
  usr/share/vyos/version.json \
  opt/vyatta/share/vyatta-cfg/templates && \
VYOS_NATIVE_ROOT="$IMAGE_DIR/native-parser" node --test scripts/vyos-config.test.mjs
```

Stop if signature/hash verification or extraction fails; do not continue with
unverified files. The native check loads the image's real configuration parser
and `libvyosconfig.so.0` without modifying them, compares image version/revision,
parses the generated candidate, checks expected policy/Suricata paths and verifies
all generated command paths against that image's CLI schema. The library needs
the controller's compatible libc, libm and libpcre2-8 runtime libraries.

Without `VYOS_NATIVE_ROOT`, the native check reports a skip; that is not a pass
for release compatibility. Even the full check proves grammar and schema paths,
not native service validators, a successful boot/commit, packet forwarding,
DHCP offers, WAN/IPv6 operation or persistence after a real native save.

## Remaining Work

Finish the small, repeatable configuration validation and production deployment
workflow, the read-only diagnostic view, application-specific NAT/reflection
checks and native IDS rules/events. VLAN activation and the final Technitium
DNS/DHCP handoff are still separate changes. CrowdSec, reputation feeds and new
automatic blocking need their own scoped qualification/approval; do not infer
those protections from a configured service or the successful router replacement.