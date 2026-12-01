# Software Inventory For Vulnerability Monitoring

The initial workflow collects observed running Kubernetes/NAS containers,
Kubernetes/Talos node versions, Unraid/Docker versions and native Proxmox package
versions. It generates cached image SBOMs and a private input document for a
private vendor-aware review feed. No dashboard publication, automatic patching,
external notifications or IoT/network probing is enabled by this workflow.

## Collection And Automation

[The collector](../../scripts/software-inventory.mjs) uses existing authenticated
read-only commands. It selects fields rather than exporting pod specifications,
runtime container environments, mounts or Kubernetes Secrets. A native `flock`
prevents overlapping manual and scheduled runs. Reports are written atomically
outside Git under `~/.local/state/owl-red/software-inventory/`, with owner-only
permissions:

- `inventory.json`: observed platforms, running containers and unique immutable
  image identities, with deployment associations and collection time.
- `feed-input.json`: component names, versions, ecosystems, PURLs, unverified CPE
  candidates, cataloger provenance and SBOM timestamps linked to current assets.
- `last-attempt.json`: outcome of the latest recorded collection attempt, not a
  transaction over all three files. `collect` can succeed without updating the
  feed. During `refresh`, a failure after writing the inventory can leave it
  newer than the retained feed.
- `sboms/<Syft version>/`: native Syft and CycloneDX reports cached by image digest.
  Native reports can contain image-build metadata and package paths; keep them
  private and do not send whole reports to an AI or publish them.

Run with the controller's existing tools:

```bash
node scripts/software-inventory.mjs collect
node scripts/software-inventory.mjs refresh
```

`collect` reads metadata only. `refresh` additionally scans up to eight uncached
images, sequentially, through their registries. It never mounts a live filesystem
or shares the NAS Docker socket with the controller. Each scan has a three-minute
timeout, two cataloger workers, a 512 MiB maximum layer size and a 1 GiB Go soft
memory target. It stops before another scan if less than 10 GiB is available.
These are workload limits, not a hard aggregate disk/memory sandbox.

Successful immutable-image SBOMs are reused. Failed images retain a private error
log and have a 24-hour retry cooldown; they do not starve other images. Pending
and failed images stay explicit in the feed input. Runtime-installed packages,
bind-mounted apps, unidentified binaries and firmware are not implied coverage.
Container names and mutable tags are never converted into guessed CPEs.

## Check Report Freshness And Coverage

From the checkout, run:

```bash
node scripts/software-inventory-status.mjs
```

This [read-only check](../../scripts/software-inventory-status.mjs) needs only
Node and read access to the three JSON reports. It does not collect, scan, take
the writer lock or open SBOMs, logs or credentials. It parses the reports
locally and prints one JSON line with counts or a fixed reason, never component
names or asset identities.

| `status` | Exit | Meaning / operator action |
|---|---:|---|
| `fresh` | 0 | Latest attempt is complete, timestamps agree, observation is at most two hours old, and every observed container resolves to a digest with a nonempty catalog. |
| `partial` | 1 | Fresh, coherent observation but unresolved containers, pending/failed images, empty catalogs, no images or a missing platform source. Use `coverage` to distinguish the gaps. A zero-component SBOM is not necessarily a scanner error. |
| `stale` | 1 | Observation is **older** than two hours. Check the user timer and whether WSL was running. A newly written feed for an old observation is still stale. |
| `unavailable` | 1 | Missing/unreadable/invalid report, failed attempt, mixed generations, or invalid timestamps, identities or catalog state. Do not serve the retained feed as current. If a refresh was in progress, retry after completion. |

Age is measured from `inventory.observedAt`, not a file mtime or the age of a
cached immutable SBOM. The feed and completion marker must refer to that exact
observation. Digest and asset associations must agree with the deployments;
pending and failed counts are **images**, unresolved counts are **containers**.
`missingPlatformSources` counts absent Kubernetes node, Proxmox and NAS source
types, not missing individual hosts. Counts are for **observed** assets only;
this is not an independent census, cache integrity check, vulnerability verdict
or an alert delivery service. See the [dated acceptance evidence](../issues/008-live-state-vs-repository.md#follow-up-software-inventory-and-threat-protection).

## Controller Requirements

- Node.js 18.15+; tested with the installed system Node 18.19.1 and Node 24.
- Existing `kubectl` access, strict-host-key OpenSSH and the existing controller
  SSH identity. The NAS read uses its existing PHP/cURL Docker API support;
  Proxmox reads use `pveversion --verbose`. No new remote agent is installed.
- The repository `.venv/bin/python` with PyYAML for projecting Proxmox targets
  from the existing Ansible inventory. PVE also needs `/usr/bin/setpriv`
  (util-linux) and `nobody:nogroup`: the remote `pveversion --verbose`
  process drops supplementary groups and cannot gain new privileges. This
  produced identical package/version projections to the privileged baseline
  on all six hosts (386 package rows). **The SSH transport is still privileged**;
  this does not authorize mounting that key into Kubernetes.
  The collector does not read `env.secret`
  or fetch Bitwarden values; kubectl and SSH use their existing authentication.
- Native `flock`, sufficient temporary disk space and registry connectivity.
- Syft **1.56.0**, installed at
  `~/.local/share/owl-red/tools/syft/1.56.0/syft`.
  [Upstream Linux amd64 release](https://github.com/anchore/syft/releases/tag/v1.56.0),
  archive SHA-256:
  `1c2493cfcf52d3367d6cb25780d9190c111c2219c34c820574c43e8bae15c528`.
  Verify the archive against the official checksum list before extracting only
  the binary; keep the verification record beside it. Do not pipe an installer
  into a privileged shell or automatically follow newer releases.

[The Syft configuration](../../ansible/vars/software-inventory-syft.yml) disables
update checks, external enrichment and unpinned Python-version guessing; registry
TLS verification remains enabled. Registry access is anonymous initially. Do not
copy broad Docker/Bitwarden credentials into a scanner to bypass a failed image.

## Hourly Controller Timer

The source [service](../../scripts/software-inventory.service) and
[timer](../../scripts/software-inventory.timer) are installed as user units named
`owl-software-inventory.service` and `owl-software-inventory.timer`. The timer
runs hourly with up to five minutes of jitter and missed-run catch-up. It uses
`/usr/bin/node`, `~/owl.red` and `~/.kube/config`; review those paths when moving
the checkout. It runs under the existing controller account and its credentials,
not an isolated or dedicated least-privilege scanner identity.

After preparing the prerequisites, install the user units from `~/owl.red`:

```bash
mkdir -p "$HOME/.config/systemd/user"
ln -s "$PWD/scripts/software-inventory.service" "$HOME/.config/systemd/user/owl-software-inventory.service"
ln -s "$PWD/scripts/software-inventory.timer" "$HOME/.config/systemd/user/owl-software-inventory.timer"
systemctl --user daemon-reload
systemctl --user enable --now owl-software-inventory.timer
```

If either link already exists, inspect its ownership and target; do not force
an overwrite. Starting the service below runs one bounded refresh immediately.

```bash
systemctl --user status owl-software-inventory.timer
systemctl --user start owl-software-inventory.service
journalctl --user -u owl-software-inventory.service -n 20
systemctl --user disable --now owl-software-inventory.timer
```

This is WSL/controller automation, not an always-on Kubernetes service. It cannot
collect while Windows/WSL is stopped; catch-up occurs when the user manager runs
again. Disabling the timer leaves an active refresh running. No host lingering,
boot, firewall, service-account or cluster permission changes are made implicitly.

## Private personal vulnerability feed

[Grype reconciliation](../../scripts/inventory-advisories.py) uses pinned
Grype 0.122.1 and the existing Syft 1.56.0 cache. Install the upstream Linux
amd64 binary at `~/.local/share/owl-red/tools/grype/0.122.1/grype` only after
checking the official release archive SHA-256
`f1ba7e2917ee1395618de20a98da0aa7c0fb1788927797651047c50502a37538`.
Use Python 3.11+, util-linux user/network namespaces and `prlimit`. Ordinary
`db update` downloads advisory intelligence; individual SBOMs are matched
inside network-isolated processes. No SBOM, asset list or credentials go to
a vendor. Match cache identity includes the scanner, database generation,
image digest and actual SBOM bytes. A new inventory or database generation
mid-scan prevents publication; a retry reuses completed cache entries.

The [daily service](../../scripts/owl-inventory-advisories.service) and
[timer](../../scripts/owl-inventory-advisories.timer) are installed as WSL user
units `owl-inventory-advisories.service/.timer`. The timer is daily at 06:20
UTC with jitter and missed-run catch-up, independent of Git or workload
changes. The original hourly inventory timer remains enabled. Inspect
`systemctl --user status owl-inventory-advisories.service` and the private
`~/.local/state/owl-red/grype/review-status.json` before relying on output.
A failed/partial/running refresh or a stale inventory is **not current**.
The controller must be awake. Require 10 GiB free before starting and review
the cache growth; the qualified DB was 3.5 GiB, with about 9 MiB of projected
results in this generation. Do not delete the live DB during a refresh.

The first full run used the Nov 30 schema `v6.1.10` DB with 59 deployed
image SBOMs. **17,071** distinct namespace/advisory/PURL entries went into
private review; **4,275 match rows** lacked the required exact match/PURL
and did not enter the feed. These are **not counts of exploitable hosts or
confirmed vulnerabilities**. Repeating against the same snapshot used zero
new scans and produced zero changes. The private 0600 `review.json` retains
versions, fix state and affected digests; CPE candidates remain unverified.

The [Atom generator](../../scripts/inventory-vendor-feed.py) fetches two
**whole public indexes**, never package-specific URLs: Alpine 3.23 `main`
(16 MiB limit) and the [Debian security tracker](https://security-tracker.debian.org/tracker/data/json)
(128 MiB limit). It matches local High/Critical fixed candidates. For Debian
12/bookworm and 13/trixie it requires the matching distro qualifier, CVE,
source package and `resolved` release record. The tracker fix must agree
with Grype, and `dpkg --compare-versions` must place the installed source
version strictly before that fix. The PURL source name/version agreed with
the native package metadata on all 4,246 Debian artifacts checked. Unknown
source versions for binary rebuilds, `~bpo` backports, zero fixes and
other suites do not enter the feed. A stable-suite `+deb12uN` security
revision is not the same as a package built for the backports suite.

The Dec 1 natural timer run at 06:20 UTC qualified **58 Alpine** entries.
Two later manual starts of that **same service** tested the expanded feed:
3,133 bookworm and 696 trixie entries were added; no Alpine entry changed.
The repeat reported **3,887 entries, zero changed, zero removed**. The private
0600 Atom file, deduplication state and completion status are under
`~/.local/state/owl-red/grype/`. No natural timer run with the Debian change
was observed in this test. The complete public Debian index measured about
95 MB; the private projection plus tracker parse peaked at 422,660 KiB
in a standalone measurement. The installed service remains limited to 2 GiB.
They still require operator applicability/exposure review. A disappearing
match is not automatically a fix. No HTTP endpoint or mail/push destination
was opened. Other distribution feeds, endpoint firmware and independently
confirmed alert receipt are not covered. The journal for the service contains
only counts/status. To undo scheduling, disable only this timer, let an
active oneshot finish, and retain or privately dispose of its separate cache.
Do not disable the hourly inventory job.
Before consuming Atom, run `python3 scripts/inventory-vendor-feed.py --status`.
This read-only check contacts no vendor. It requires a fresh, complete source
inventory, matching inventory and advisory generations, and the SHA-256 of
the actual Atom bytes. It returns nonzero on stale, incomplete or changed
inputs. A saved `complete` marker alone is **not** a heartbeat: on Dec 1
the natural hourly refresh advanced the inventory while leaving the older
Atom intact. The reader returned `stale` (exit 1). Rerunning the installed
advisory service rebuilt against the 07:04 UTC observation; the reader then
returned `fresh` for 3,887 entries. Neither result is evidence of delivery
to a human recipient.

**Keep the daily and inventory triggers separate.** The daily unit updates
the Grype DB and downloads the two whole vendor indexes. The [observation
unit](../../scripts/owl-inventory-observed.service) uses only the DB and
SHA-256-verified local index bytes, with no external network interface.
It refuses missing, changed, future-dated or older-than-26-hour cache receipts
and limits each observation to eight new image scans. Both units hold the
same lock over the **entire** scan-to-Atom transaction. A failed or partial
inventory is never promoted to a current feed, even if systemd considers
the collector's bounded-work exit successful.

On Dec 1 the installed daily job refreshed its intelligence and seeded
95,530,670 bytes of vendor indexes. A fresh inventory at 07:42:59 UTC
triggered the offline unit through `OnSuccess`; **both units succeeded**.
The checked feed matched that observation: 58 Alpine and 3,831 Debian
entries (3,889 total), with zero added, changed or removed by the cached
repeat. This was an actual service-to-service handoff, not a notification
receipt or proof the controller can collect while WSL is asleep.
The next **natural hourly** trigger at 08:01 UTC also completed the offline
unit successfully and returned a fresh feed with 3,889 entries for its own
observation.

For a controller with the daily job already installed, seed the cache with
a successful daily run. Install the observation unit under its source name
and the [optional drop-in](../../scripts/software-inventory-advisories.conf)
as `~/.config/systemd/user/owl-software-inventory.service.d/80-advisories.conf`.
Review existing paths first; do not overwrite differently owned configuration.
Reload the user manager and verify `OnSuccess` on `owl-software-inventory.service`.
After an inventory refresh, verify *both* service results, `vendor_inputs:
cached` and `--status` for that observation. No third timer is needed.
To revert the trigger, remove only that drop-in and reload; leave both
original timers enabled. The offline unit and caches require no inbound listener.

## Cluster handoff still required

The [staged Kubernetes reader](../../gitops/software-inventory/reader.yaml) has
only `list` on core Pods and Nodes. A November 30 live authorization trial
bound those exact rules to an unissued collector identity: it listed 132 Pods
and 4 Nodes. Secret get/list, Pod watch/create/exec/log, node proxy, token
issuance and RBAC writes were all denied. Both temporary RBAC objects were
removed and both list permissions were denied again. No token, workload or
namespace was created. Kubernetes cannot restrict Pod list to specific fields:
keep whole Pod responses inside the collector and publish only its projection.

The staged reader is not in the active Fleet paths. Do not mount the WSL
kubeconfig, a general SSH key or the Docker socket into a CronJob. This trial
qualifies Kubernetes authorization only, not host collection, immutable-image
analysis, report persistence or stale-alert delivery. Keep the existing timer
until those paths pass an end-to-end handoff.

The [staged 15-minute CronJob](../../gitops/software-inventory/observer.yaml)
now uses the same [Kubernetes identity projection](../../gitops/software-inventory/kube-projection.mjs)
as the controller. It lists Pods/Nodes in bounded pages, uses a projected
10-minute API token, and can `get`/`patch` **one** checkpoint ConfigMap in its
namespace. A resource-version condition guards the update. The checkpoint
contains digests, counts, time and a fingerprint, not Pod specs, credentials
or raw workload names. Failed/expired list pages cannot advance the checkpoint;
unresolved images produce a non-success Job even if an observation was recorded.
A freshness monitor must verify both Job success **and** the age of the persisted
observation. Fleet owns resource existence, not the observer's `.data`.

Two actual Jobs from the rendered CronJob in a restricted disposable namespace
reported 145/144 running containers, 4 nodes, 56/55 image digests, 0 unresolved.
The second read the first checkpoint and reported **one removed digest**.
The initial qualification caught a false success: Node resolved a projected
ConfigMap symlink, so a plain path-equality entrypoint check skipped the program
and exited zero. The [regression test](../../scripts/inventory-checkpoint.test.mjs)
now exercises symlinked execution. Secret get/list, exec, node proxy and
unrelated ConfigMap writes were denied. Both Jobs and temporary cluster grants
were removed. `suspend: true` and omission from the active GitRepo are
intentional: this is **Kubernetes identity discovery**, not the NAS/PVE
collector, SBOM cache or a replacement for the two active WSL timers.

**Proxmox API qualification (Dec 1).** On all six declared hosts, the native
`GET /nodes/{node}/apt/versions` returned the same 386 installed package/version
rows as `pveversion --verbose`, including one repeated row per host. For
installed packages use **`OldVersion` when `CurrentState == "Installed"`**.
`Version` was different on 48 rows on **each** host: reporting it would have
misidentified the installed software. The controller now deduplicates equal
package/version pairs per host (380 in this observation); residual configuration
and incorrectly installed packages do not become fictitious version strings.
Conflicting versions or unrecognized native statuses fail the collection.
The installed endpoint requires `Sys.Audit` on `/nodes/{node}`; that is broader
than reading one package list. This host-local API comparison **did not issue
a token** or qualify that broader permission for a pod.

CPE candidates are tool-produced naming hypotheses, not reviewed NVD dictionary
matches or proof of vulnerability. PURLs and exact distro/package versions remain
first-class identities. Preserve unresolved products rather than force a CPE.

The later feed should apply the same checks to the generation it actually
consumes (not run the CLI and assume a subsequent file read is identical).
Join only current deployed components to vulnerability sources. Refresh advisories independently
of deployments: a cached, unchanged image can acquire a new advisory. Evaluate
maintained SBOM analysis (Grype/Trivy or Dependency-Track) before writing a
matcher. Correlate candidate CPEs carefully; use distro/vendor advisories for
backports and keep reviewed mappings/exceptions separately. Deduplicate alerts,
track fixes and retirement, and prioritize exploitation/exposure rather than
report every scanner match as an incident. Add firmware/endpoint collection and
the actual news-delivery channel as separately scoped follow-ups.

## Focused Checks

```bash
node --test scripts/software-inventory.test.mjs scripts/software-inventory-status.test.mjs
```

Tests cover immutable identities, privacy projections, image deduplication,
native version parsing, explicit unverified CPE candidates, failed/mixed/stale
reports, mismatched digest/asset links and partial catalog coverage. Native image
contents still require an actual successful Syft run; a metadata-only inventory
does not establish SBOM or vulnerability coverage.