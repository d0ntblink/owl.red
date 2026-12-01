# Software Inventory For Vulnerability Monitoring

The initial workflow collects observed running Kubernetes/NAS containers,
Kubernetes/Talos node versions, Unraid/Docker versions and native Proxmox package
versions. It generates cached image SBOMs and a private input document for a
future personal vulnerability news feed. No news feed, CVE applicability engine,
dashboard, automatic patching or IoT/network probing is enabled by this workflow.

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
  from the existing Ansible inventory. The collector does not read `env.secret`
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

## Future Personal Vulnerability Feed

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