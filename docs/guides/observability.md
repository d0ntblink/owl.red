# Infrastructure metrics, alerts and general logs

**Decision for planning, not a rollout:** use Prometheus for numeric time
series, Alertmanager for notifications and Grafana for read-only queries.
Prefer Loki as the **one** general-log backend, subject to the measurement and
restore gates below. None of these is in the [Fleet bundle list](../../gitops/rancher/fleet/gitrepo-owl-red-fleet-local.yaml).
Keep [Glance](../../gitops/dashboards/README.md) for navigation and
[Gatus](../../gitops/gatus/README.md) for its existing bounded history; leave
Gatus notifications off. Do not equate an HTTP response, TCP listener, Ready
pod or green Fleet bundle with a successful client operation.

## What the cluster could accommodate

Read-only baseline, **2026-12-01 UTC**, context `admin@owl-k8s`. Sources were
Node Ready/allocatable fields, nonterminal pod resource requests on the one
worker, Longhorn disk status in `longhorn-system`, and two kubelet stats
summaries on each of the [four declared nodes](../../talos/patches).
Only aggregates were retained; no log lines, Secret objects, host sessions
or application requests were needed.

| Projection | Result | Interpretation |
|---|---:|---|
| Kubernetes | 4/4 Ready, kubelet v1.31.1; 9.800 allocatable CPU, 40,366,756 KiB memory | Cluster totals are not capacity on one schedulable worker. |
| Kubelet at 02:19:34 | 2.615 CPU, 19.91 GiB node working set, 100 pods, 144 containers | Instantaneous use, not a peak, reservation or failover budget. |
| Worker scheduling | 20 nonterminal pods; requests 1.789 of 3.950 CPU, 3,957,325,824 of 12,019,499,008 bytes | 2.161 CPU and 7.51 GiB **unrequested** after effective init/app requests and pod overhead. Workloads can use more than their requests. |
| Longhorn | 4/4 disks schedulable; 255.74 GiB maximum, 178.61 GiB filesystem-available, 132 GiB scheduled; smallest available 38.67 GiB | Available bytes and booked replica bytes are different measures. Neither is free logical PVC capacity. |

**First metrics budget (proposal).** Start with named targets, a 30 s
interval (60 s for slower appliances), 5 s timeout and at most 25,000 active
series in total. At the faster interval that's about 833 samples/s or 504
million samples in 7 days. At an assumed 2 bytes/sample that's **0.94 GiB
of blocks**, excluding WAL, head, index churn and compaction space. Start with
7 days **and** a 6 GiB size limit on an 8 GiB single-writer block PVC (not
SMB). The first limit reached wins; the size limit is not a filesystem quota.
That claim alone books **24 GiB** at [three replicas](../../gitops/longhorn-config/storage.yaml).
Price Alertmanager silence/notification state and Grafana state separately;
keep rules, routes and dashboards reproducible from Git, not UI-only edits.

As a trial ceiling for *combined requests*, budget 1 CPU / 2 GiB for metrics
and its in-cluster helpers, not a promised steady-state footprint. Start with
Gatus and cluster state; add one source at a time. Measure head series, samples
after relabeling, scrape duration/errors, RSS, throttling, WAL/block growth,
free space and query latency through a busy day and a compaction. Compare
peaks with actual node pressure and requests; reprice at seven days. Enforce
per-job sample/label limits, drop pod UIDs, paths, user/device labels and
unbounded histograms. Do not add log indexing to this budget. Stop expansion
if it exceeds the envelope, crowds out existing work, or an N−1 disk rebuild
doesn't fit with [Longhorn's reserves and anti-affinity](../../gitops/longhorn/fleet.yaml).
Do not grant control-plane tolerations just to make the numbers fit.

### Seven-day Gatus budget measurement (active)

The [CP2 pilot](../../ansible/playbooks/gatus-budget.yml) runs from **Dec 1
08:55 to Dec 8 08:55 UTC, 2026**. It uses native Prometheus 2.53.3 to
scrape `gatus.owl.red` every 30 seconds with normal TLS verification.
The [scrape config](../../monitoring/gatus-budget.yml) keeps only success
gauges and result counters for the Homepage and Guest Portal client paths.
It rejects redirects and limits response bytes, samples and labels. It
does not load alert rules, send notifications, or publish a dashboard.

The process runs as a dynamic user with a 384 MiB memory limit and 30%
of one CPU; egress is limited to loopback and the fixed ingress IP. The
API listens only on CP2 loopback and refused an anonymous query with 401.
The observer uses a new process-local password on each start; only its
bcrypt hash is written to the private runtime directory. No cluster or
operator credential is used. Seven days and 256 MB bound TSDB block
retention; the latter is not a hard limit on WAL or total directory size.
The observer checks allocated blocks and free disk space separately.

On CP2, `python3 /usr/local/lib/owl-gatus-budget/observe.py summary` reads
only the private five-minute receipts. Each records native head-series count,
selected sample count, scrape duration, CPU and throttling counters, cgroup
memory peak, compactions, WAL allocation and total allocated bytes. A
successful receipt is not a claim that the *client checks* passed; it means
the expected metrics were scraped. Missing observation slots remain unknown.
CPU and compaction deltas span receipts from the same process, never a
restart. No elapsed pair means unknown, not zero. After the fixed deadline
scraping stops; retained data can still be inspected locally.

First live observation: **9 head series, 0.147 s scrape, 34,271,232 bytes
cgroup peak**, no compacted block yet. These startup values are not a busy-day
or seven-day budget. Reapplying the playbook changed nothing and did not move
the deadline. The original Gatus service and its SQLite history were not
modified. For early rollback run the owner with `--limit cp2_pve
-e budget_phase=stop -e budget_allowed=true`; it stops and disables only
the pilot and preserves the evidence. This measures a narrow metrics target
on CP2, not Loki ingest, Longhorn replication or total cluster capacity.

## Scrape contract

These are source selections to qualify, **not enabled targets**. Pin exporter
and chart versions compatible with the installed software, including Talos
1.8.1 / Kubernetes 1.31.1. A successful render or an update in the
[Dependency Dashboard](https://github.com/d0ntblink/owl.red/issues/1) does not
establish support; follow the [upgrade exceptions](upgrade-exceptions.md).

| Source | Collector and first measurements | Permission boundary / fallback |
|---|---|---|
| Proxmox VE | [Community PVE exporter](https://github.com/prometheus-pve/prometheus-pve-exporter) against fixed PVE APIs: cluster quorum, host and guest state, storage utilization. Do not count cluster-wide results once per node. | Dedicated privilege-separated audit token with effective read ACLs on the monitored objects (both user and token); check collector denials and TLS. No root/PAM password, Terraform token, SSH or lifecycle rights. |
| Kubernetes / Talos | [kube-state-metrics](https://github.com/kubernetes/kube-state-metrics) for desired/ready counts, nodes and jobs; kubelet `/metrics/resource` for CPU/memory, selected cAdvisor series only if needed. Longhorn manager native metrics for volume robustness and physical disk space. | List/watch only required workload kinds in named namespaces, plus read-only Nodes if used. Authenticate to verified kubelet metrics with `get nodes/metrics` where supported; no `nodes/proxy`, Secrets, exec or logs for a scraper. If the narrow path fails, defer it. No SSH, privileged host exporter or changes to Talos images. |
| VyOS | Prefer [SNMP exporter](https://github.com/prometheus/snmp_exporter) with SNMPv3 authPriv for fixed IF-MIB interface state, octets and errors; qualify against the installed image and interface counter resets. | Read-only view and management-source restriction on both exporter and device. No write/community fallback, public listener, firewall change or router API admin key. If unavailable, keep reachability separate from interface health. |
| Unraid / NAS services | Start with existing DNS/SMB/PostgreSQL availability checks. For array state/capacity evaluate [JSON exporter](https://github.com/prometheus-community/json_exporter) with a fixed, bounded query to the supported Unraid GraphQL API; validate expected fields, units and GraphQL errors even on HTTP 200. | Require a dedicated query-only role, trusted NAS TLS and fixed target/query, not a user-supplied proxy. Prove mutations are outside the granted permissions by policy review. If field-level access or TLS can't be qualified, **defer array metrics**; never reuse the IaC admin key, mount disks or expose the Docker socket. |
| Applications / power | Use native Gatus metrics (`metrics: true` in [its values](../../gitops/gatus/fleet.yaml)); selected Traefik request/error counters if privately available. For shared [PostgreSQL 17](postgresql.md), qualify [postgres_exporter](https://github.com/prometheus-community/postgres_exporter) for connectivity, connections and saturation without query text. | One limited stats reader, no app owner/superuser or media, HA entity, chat or SQL contents. A listener test isn't a recorder write test. A future NUT reader must stay local to the [monitor-only host](power-and-recovery.md); no remote `upsd`, control user or shutdown action. |

Keep endpoints private. Allow only the scraper to reach each named target;
authorize at the endpoint or enforce source restrictions on the actual path.
Flannel here does not enforce Kubernetes NetworkPolicy. Do not publish a
multi-target exporter, give a dashboard the scraper token, add arbitrary URL
parameters, or enable remote write. Use namespace-scoped Bitwarden delivery
for any dedicated credentials. Do not copy controller bootstrap credentials.

**Live scrape qualification, November 30.** The private Gatus `/metrics`
returned 91 samples, 43 in the Gatus families, including
`gatus_results_endpoint_success` (gauge) and `gatus_results_total` (counter).
Its status API reported eight checks with a successful latest result for each.
These are health-check observations, not proof of alert delivery.

The four kubelets did **not** present the API server's CA or IP SANs. Each
presented a DNS-name leaf signed by its own node CA. A controller-side trial
obtained only the public `kubelet.crt` chain via the authenticated Talos API,
then verified that CA **and the specific node DNS name** when connecting to
each node IP on TCP 10250. Before the grant the trial token received HTTP 403.
`get` on `nodes/metrics`, restricted by `resourceNames` to the four node names,
then returned `/metrics/resource` with CPU and working-set metrics on all
four: 171/148/186/139 samples (CP1/CP2/CP3/worker). `nodes/proxy`, Secret
reads, Pod listing and exec were not granted. The short-lived account and its
grant were removed. No raw metrics, token or workload were persisted.

The same trial also succeeded **from a restricted worker pod** with a
10-minute projected token, no host networking, no admin credentials, and
trusted per-target TLS names. It read 171/148/186/144 resource samples,
including CPU and working-set series on all four nodes. The pod, public-CA
ConfigMap, account, role and binding were removed. This measures one scrape,
not peak ingestion or an installed Prometheus service.

For rollout, provision public node CA rotation and per-target TLS names and
verify the sample budget and stale-source alert through the real receiver.
Do not install a Talos admin credential in the scraper, trust a CA learned
from the scrape endpoint itself, or turn off TLS verification.

The [native trust-rollover fixture](../../monitoring/scrape-ca-rollover.test.py)
tested nine fresh scrape states using the authenticated Ubuntu
`2.45.3+ds-2ubuntu0.3` Prometheus binary. With only the old CA trusted,
an early signer change was rejected and presenting the old leaf recovered
the sample. After a SIGHUP with a **new filename** for an old+new CA bundle,
both leaf generations worked, including rollback. After narrowing to the new
CA, the old leaf and a new-CA leaf for a different DNS name both failed;
the intended new leaf recovered. Assertions used Prometheus target health,
TLS failure reason, `up` and a changing source metric. No Talos certificate,
production scrape grant or real node was rotated. The authenticated source
and owner for the **next real CA** are still required.

To repeat with the verified binary from the same package as `promtool`:

```bash
unshare -Urn sh -eu -c 'ip link set lo up; exec python3 monitoring/scrape-ca-rollover.test.py "$1"' fixture /path/to/prometheus
```

## What should wake the operator?

Proposed starting rules (qualify metric names, thresholds and ownership in a
pilot). Keep an explicit inventory of expected targets/replica counts, including
intentional zero-replica workloads. `up == 0` means a scrape was attempted and
failed; it cannot find a target that vanished from discovery. Compare the
inventory with recent samples (`absent_over_time` per expected target or a set
difference). Show **unknown/stale** with last success/age rather than filling
gaps with zero. A fresh, failed service probe is **down**, not missing.

The [first native rules](../../monitoring/gatus.rules.yml) cover the two
expected client paths with the actual Gatus `key` labels. They distinguish
a missing/failed scraper, a missing or frozen check counter (even if a
success gauge is still exported), and a sustained failing check whose failure
counter keeps increasing. A counter reset alone is not a failure. Validate
with `promtool check rules monitoring/gatus.rules.yml` and, in `monitoring/`,
`promtool test rules gatus.rules.test.yml`. The fixtures cover healthy,
failing, recovery, counter reset, missing, frozen and disappearing-scraper
cases. These files are **not loaded in production** and send no notifications;
they require one scrape target labelled `job="gatus"` and a 30 s evaluation
interval. Keep Alertmanager delivery testing separate from rule evaluation.

| Condition and hold | Route and operator action |
|---|---|
| Expected target has no fresh sample for 5 min, or repeated scrape failure | Warning: check discovery, exporter, ACL/TLS and time first. Suppress dependent resource alerts for the same missing source, not independent client-path failures. |
| Node NotReady or expected app replicas short for 5 min; quorum lost on a fresh PVE reading | Page for quorum/service impact; verify local quorum, scheduling and storage before moving any guest or restarting a pod. Separate desired zero, terminated Jobs and a documented maintenance window. |
| Fresh Longhorn reading: volume faulted, or degraded for 10 min; disk projected to hit its reserve within 24 h | Page on loss of service/redundancy; inspect volume robustness, replica placement and physical space via the storage owner. No automated detach, deletion or rebalance. |
| Three consecutive failed 60 s Gatus checks on a required client path; certificate within 7 days of expiry | Page for sustained client failure; warn for renewal. Check DNS, TLS and allowed source versus native backend. A deliberate 403 or green TCP check is not a browser login test. |
| UPS reports low battery on a fresh sample; sample absent | Notify the power operator on low battery; warn separately for a missing sensor. Verify utility power locally; never infer protected outlets or initiate shutdown. |

Grafana gets a Viewer role and a datasource restricted to **query** endpoints:
no Alertmanager silences/config, Prometheus admin/lifecycle/ingestion API,
router controls or write-capable plugins. Put expected/observed/freshness next
to each other on compact platform, storage and service dashboards. Use text as
well as [color](design-and-theming.md). Keep a local admin path independent of
[future SSO](../../gitops/traefik/README.md#internal-sso-evaluation-not-deployed).

Group Alertmanager notifications by affected service/failure domain; inhibit
secondary noise during a confirmed parent outage. Send warnings to the
operator's nonpaging route; require delivery and resolution of one synthetic
critical alert to the approved on-call receiver. No receiver configured by
this plan. [Mailgun](../../terraform/mailgun/README.md) needs its own scoped
credential and confirmed delivery, not just queue acceptance; send no log
payloads, client identifiers or secrets. An in-cluster alert cannot report
the loss of its own cluster. Until a separately approved **independent**
observer detects a missing heartbeat, record that blind spot. Prove routing,
deduplication, expiry of a silence and recovery without disrupting real targets.

The [Alertmanager receipt drill](../../monitoring/alertmanager-receipt.test.py)
passed with the official 0.35.1 binary and two loopback-only webhook routes.
The receivers acknowledged critical firing/resolution and warning
firing/resolution; an identical repeat was suppressed. A warning stayed
silent while its native silence was active and was delivered after expiry.
These are actual HTTP receipts from an isolated fixture, **not an operator's
inbox or evidence of paging**. No real alert or credential was sent outside
the fixture. Repeat with the official `alertmanager-0.35.1.linux-amd64.tar.gz`
(SHA-256 `626bb9ae4486e14044705a6d6a0394f2ad8e3bf40df918f18f15b3d3775aa069`):

```bash
unshare -Urn sh -eu -c 'ip link set lo up; exec python3 monitoring/alertmanager-receipt.test.py "$1"' fixture /path/to/alertmanager
```

## General logs: Loki or ELK?

The first question is operational: “What failed on this service or interface
during this time window?” For blocked connections, [ADR 022](../decisions/022-vyos-router-replacement.md)
also needs verdict, rule/revision, VLAN/interface, protocol, port and authorized
source/destination filters. Distinguish firewall denies, Suricata detections
and actual enforcement. No events is not evidence that traffic was allowed.

| | Loki + Grafana | Elasticsearch + Logstash + Kibana (ELK) |
|---|---|---|
| Search and parsing | Index a few stable labels (source type, service, environment); parse structured fields at ingestion or query time. Bounded time/source queries fit. Wide substring or rare-field searches may scan many chunks. | Parse/normalize in Logstash; map selected fields as keyword, numeric, IP or text. Indexed fields suit cross-source field searches, aggregations and full text. Mapping/type drift and unbounded dynamic fields cost space. |
| Cost to measure | Chunks plus TSDB index, WAL, compaction and query CPU; user IDs, addresses, rule IDs and pod UIDs must **not** become stream labels. Start single-binary on isolated pilot storage; no assumed object store or cloud upload. | Budget Logstash buffers/heap, Elasticsearch heap **and filesystem cache**, shards/replicas/merges, Kibana and snapshots. Too many small shards or two replication layers can exhaust these disks even at low ingest. |
| Retention and recovery | Qualify compactor expiry/deletion and restore matching chunks, index, schema/config and collector positions. Query across a restart and record gaps/duplicates. | Qualify rollover/deletion with index lifecycle management; restore a supported snapshot plus templates, pipelines, security/config and saved objects to a compatible version. A copied live data directory is not a snapshot. |

**Select Loki for the first general-log pilot, not both backends.** Revisit
ELK instead if a representative cross-source query cannot meet the measured
latency/cost budget with Loki. Test sequentially on an isolated local fixture
if necessary. Wazuh addresses endpoint/security events, not general log search:
its manager/server, **version-matched Wazuh indexer and dashboard**, agents,
TLS, retention and index snapshots need a separate resource and restore budget.
Do not assume arbitrary Elasticsearch, Loki or Grafana replaces those
components, and do not duplicate every general log into a security index.

### Measurement and decision gates

**Measured footprint, not an ingestion rate.** Summing only container
`logs.usedBytes` from the four named kubelet `/stats/summary` responses gave
**616,873,984 bytes at 02:19:34 UTC** and **614,633,472 bytes at 02:22:36
UTC**. All 144 container instances matched over 182 s: one grew by 262,144
bytes; three shrank by 2,502,656 bytes in total. The net change was negative
despite growth in one source. These allocated-file sizes can fall with
rotation and do not count accepted events or bytes before compression. They
exclude host journals, router events and NAS logs. No backend was queried;
there is no defensible whole-site daily rate or retention allocation yet.

1. Measure **source and accepted bytes/events** in fixed intervals for at least
   seven representative days including maintenance, rotation and a busy period.
   Count separately for Kubernetes, PVE, VyOS and Unraid/apps. Track gaps,
   drops, queue high-water marks and restarts. Kubelet `logs.usedBytes` is a
   footprint, not an ingestion counter; never infer site-wide GB/day from it.
2. Before collecting real events, allowlist sources and fields and filter at
   source. Exclude credentials, auth headers, query strings, request bodies,
   chat, HA/device/household data and media history. Keep any approved network
   identifiers as restricted fields, not labels. Restrict readers and writers
   separately, use authenticated transport, bounded local buffers and local
   retention. A blocked collector must not block services or flood the router;
   preserve local diagnosis. No third-party sink or full-cluster log reader.
3. Use a proposed **7-day** searchable window. For each candidate measure
   `accepted GiB/day × days × stored-to-input ratio` before
   storage replication. Add WAL/queues, merge/compaction peak, free-space
   reserve and independently priced backup. Multiply the PVC size by the
   storage replica count; do not silently add search replicas on top.
   For scale only: at 1 GiB/day, seven days and a measured ratio of 0.5
   would need 3.5 GiB for data plus index, or 10.5 GiB at three copies,
   **before** those extras. Neither the rate nor the ratio is a site estimate.
4. On sanitized fixtures test a known service error over 1 h, a rule/verdict
   across a configuration revision over 24 h, a rare-field search over 7 days,
   and a deliberate gap. Record p95 query time (pilot goals: <5 s for the
   first two, <30 s for the wide search), peak CPU/RSS, bytes on disk, parser
   errors, drops and ingest lag at peak. Verify retention actually expires old
   events. Restore to an empty isolated target; time recovery, compare event
   counts and known queries, record the lost/duplicated interval. No measured
   production backend benchmark or independent restore exists from that initial review.

### Measurements obtained after the initial review

   The [source-side sampler](../../monitoring/journal-volume.py) backfilled
   November 24–30 UTC inclusive. Across six Proxmox hosts, `pvestatd` and `corosync`
   had **17 retained journal events, 572 message bytes** in total. Every host's
   journal bracketed the interval; two recorded zero events for these units.
   On VyOS, `suricata.service` and `chrony.service` had **159 events, 56,109
   message bytes**, but the journal did not bracket the full window. Do not
   extrapolate that partial observation. Only counts left each host. These
   are payload bytes accepted by the **local** journal, not firewall log volume,
   all platform logs, wire sizes, or bytes accepted by a future backend.
   Unknown-size records are counted separately. No persistent collector was
   installed in that trial.

**Additional source-local counts for the same seven UTC dates.** Counts
below are retained records and message bytes, not estimates of total
traffic or central-backend acceptance:

| Allowlisted source | Retained events | Message bytes | Coverage |
|---|---:|---:|---|
| VyOS kernel firewall verdicts | 545,490 | 113,926,348 | All seven dates had events (peak 19,378,147 bytes/day), but the journal did not bracket the start. Lower bound. |
| NAS PostgreSQL JSON-file log | 37,985 | 31,654,972 | The first day begins partway through the retained file. Six subsequent dates contained 36,005 events / 30,189,135 bytes. |
| Kubernetes Gatus container | 13,144 | 2,259,041 | The current pod's log API returned only part of Nov 29 and all of Nov 30. The earlier dates are missing coverage, **not** five proven silent days. |

The [application counter](../../monitoring/app-log-volume.py) runs at the
source. For PostgreSQL it opens only that container's verified current
JSON log file, drops root and supplementary groups, then counts a bounded
snapshot; it does not mount Docker into a pod. For Gatus, a temporary
non-root pod had only `get pods/log` for the one exact named pod, a ten-minute
projected token, no list/exec/Secret or node-proxy rights, and a bounded
read. Its namespace, Role and RoleBinding were removed. No log records left
either source environment. For firewall counts, use the `vyos-firewall`
mode of the journal sampler with a transient low-priority journal-reader
identity. Limit resident memory/cgroup usage, not virtual address space:
a low `RLIMIT_AS` prevented journal mapping and that failed measurement was
discarded. This sample still omits unapproved services, rotated-out records,
and any receiver drops.

   The [Loki cold-restore fixture](../../monitoring/loki-pilot.test.py) qualified
   3.7.11 in an unprivileged network namespace with no external interfaces.
   It ingested seven synthetic events spanning seven days, checked protocol,
   interface, address, port, verdict, rule, time and a deliberate gap, flushed
   and stopped Loki, copied its local data to an empty target, and reran the
   same queries there. Twenty tiny queries per run returned the expected event
   IDs. Observed p95 was **7.45 ms before / 6.71 ms after**, snapshot size
   **89,300 bytes**, copy/start/readiness plus checks **16.22 s**. This is a
   functional fixture, not a load or retention-expiry benchmark. The initial
   immediate range query returned only the newest backfilled event; the tested
   fixture disables query splitting, permits querying recent ingesters for the
   backfill window, and checks visibility after explicit flush. Do not copy
   these settings to a loaded deployment without measurement.

   Use the official `v3.7.11` `loki-linux-amd64.zip` (SHA-256
   `85063c20203a7c1f24c2eaab3b057ae088a849118a1ee7828351785ce195af79`).
   After verifying and extracting the binary, from the repo root:

   ```bash
   unshare -Urn sh -eu -c 'ip link set lo up; exec python3 monitoring/loki-pilot.test.py "$1"' fixture /path/to/loki-linux-amd64
   ```

   The test verifies the binary hash, binds loopback inside the namespace,
   disables usage reporting, uses only disposable private data and stops its
   server. No general-log backend or collector is deployed by this test.

**Seven-day expiry was tested separately** with the same binary and the
`--expiry` argument after the binary path. A nine-day-old fixture and an
in-policy one-day-old fixture were **both accepted, queried, flushed and
identified as separate chunk objects** before compaction. With the seven-day
policy unchanged, the out-of-policy object disappeared, the retained file
kept its original hash, and a fresh reader found only the retained event.
The retention phase including reopen took 84.8 s with accelerated **fixture**
compaction/checkpoint/deletion intervals.

An earlier run found the old file absent but it **reappeared on graceful
shutdown**: the event was backdated but had only just been written to the
WAL. The passing trial first verified zero chunks in the source ingester and
two completed checkpoints after eviction. This proves settled synthetic data
expiry, not guaranteed erasure from a live WAL, backup or production
storage at a wall-clock deadline. Keep the fresh-reader and physical-file
checks; a narrow query returning zero alone is not retention evidence.

**Bounded ingest and replay.** For `--load`, use the same verified binary
and loopback-only namespace in a **fresh** 1-CPU / 512 MiB user cgroup:

```bash
systemd-run --user --wait --collect --pipe -p CPUQuota=100% -p MemoryMax=512M \
  --working-directory="$PWD" unshare -Urn sh -eu -c \
  'ip link set lo up; exec python3 monitoring/loki-pilot.test.py "$1" --load' fixture /path/to/loki-linux-amd64
```

The sender generated 20,000 synthetic lines (3,374,121 message bytes).
All 80 batches received HTTP 204; native count and byte queries matched
the sender both after flush and after reopening the store. Sending took
0.705 s; replay and queries used 1.700 CPU-seconds with 0.519 s throttled.
Peak cgroup memory was 109,039,616 bytes, count-query p95 was 95.01 ms,
and data after clean stop occupied 4,616,689 logical file bytes. These
are synthetic short-run costs, including fixed overhead, **not** sustained
site capacity, a production compression ratio or a measurement of lost
events between a real source and receiver.

Only propose a pinned Fleet bundle after source permissions, capacity under
failure, receiver/privacy policy and the relevant acceptance tests pass. Stop
the pilot by disabling only its collectors/rules/routes through their owners;
retain local logs, existing monitors and recovery data. No production service
should depend on a working observability stack.
