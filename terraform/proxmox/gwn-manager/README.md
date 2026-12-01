# GWN Manager Controller

Production: `https://gwn.owl.red`, linked from Homepage. The unprivileged NixOS
LXC is CT `201` on `edge`, native `10.0.10.32/24`, MAC `02:6f:77:10:02:01`,
2 cores, 4 GiB RAM and 24 GiB local disk. It has no client-VLAN interfaces and
does not route or serve DHCP. AP control uses direct TCP `10014`, not ingress.

## Owners

- This independent Terraform root owns only the controller LXC lifecycle.
- [NixOS configuration](../../../nix/hosts/gwn-manager/configuration.nix) owns
  the service, firewall, users and pinned runtime. The vendor package/version,
  SHA-256 and allocation are in the
  [manifest](../../../ansible/vars/gwn-manager.json).
- [Manager API runner](../../../scripts/gwn-manager-run.mjs) owns the declared
  SSID fields from [Wi-Fi policy](../../../ansible/vars/wifi-networks.yml).
- [Ingress](../../../gitops/gwn-manager/) provides trusted TLS, verified backend
  TLS and the administration allowlist. Its backend CA file is public trust
  material, not a private key. Homepage/DNS sources remain their existing owners.

## Operations

Use the [controller tool prerequisites](../../../docs/guides/controller-setup.md).
The lifecycle wrapper needs Node 24, Nix, Terraform with the committed provider
lock, OpenSSH and the existing deployment key. The API runner also uses the
existing private Bitwarden CLI/profile and Python/PyYAML venv; no npm dependency
is needed. Credentials stay in private inputs, not command arguments or Git.

```bash
terraform -chdir=terraform/proxmox/gwn-manager init -lockfile=readonly
node scripts/gwn-lxc-run.mjs plan
node scripts/gwn-lxc-run.mjs inspect
node scripts/gwn-manager-run.mjs inspect-production
node scripts/gwn-manager-run.mjs ap-plan-production
GWN_MANAGER_APPLY_ALLOWED=true node scripts/gwn-manager-run.mjs apply-production
```

When WSL cannot route to the controller's native `10.0.10.32:8443` address,
the production HTTPS ingress can be used for read-only inspection:

```bash
GWN_MANAGER_USE_INGRESS=true node scripts/gwn-manager-run.mjs audit-production
```

Ingress uses normal trusted HTTPS validation; do not disable certificate checks
or bypass the controller's management allowlist. Mutation phases are refused
over ingress. Completed IoT migration and forwarding-trial write commands have
been removed; the three accepted profiles and the unresolved DHCP acceptance
boundary are described in [Decision 024](../../../docs/decisions/024-single-ssid-iot-ppsk.md).
Private preimages and receipts remain available for controlled recovery, not
blind replay. The ordinary reconciler skips the UI-owned IoT profile.

`access_point.firmware` in the [manifest](../../../ansible/vars/gwn-manager.json)
records the approved model-specific versioned HTTPS image and SHA-256. It is an
operator maintenance reference, not an automatic firmware deployment trigger.
Verify wired management, a private native configuration snapshot and the image
checksum before using Manager's single-device upgrade workflow. Verify the AP's
actual running version and both IoT VLANs afterward; cached Manager version or
schedule status alone is not acceptance. Firmware security-version changes can
restrict downgrade recovery.

`plan` accepts a no-op, creation of this single unprivileged container, or the
reviewed memory-only reduction from 6144 to 4096 MiB. Other updates and all
replacements are refused for review. Creation is single-request guarded;
after an uncertain result inspect actual CT/state instead of retrying blindly.
`prevent_destroy` protects the Terraform resource, not every Proxmox operation.

The completed reduction used `GWN_LXC_APPLY_ALLOWED=true node
scripts/gwn-lxc-run.mjs resize`: native `pct set` hot-updates only the memory
limit, checks the service PID and remaining container configuration are unchanged,
then refreshes Terraform state without applying a resource update. It is a no-op
once source/state agree. The original 6 GiB was conservative startup headroom;
the running vendor stack used roughly 3 GiB. Keep 4 GiB and 512 MiB swap rather
than reducing to 2 GiB without heap/load qualification.

The production account was initialized by the user. Reuse Bitwarden's **GWN
Manager** login; contact `admin@owl.red`. Production OAuth app credentials are
separate from the temporary WSL instance. The backend CA and private API inputs
are controller-local under `~/.local/state/owl-red/gwn-manager/`.

## NixOS Deployment

```bash
nix-build nix/hosts/gwn-manager/check.nix -A system --no-out-link --max-jobs 2 --cores 2
GWN_LXC_APPLY_ALLOWED=true node scripts/gwn-lxc-run.mjs deploy
```

The wrapper transfers the built closure through trusted `edge` SSH and native
`pct exec`, sets CT `201`'s system profile and activates it. It checks router
VM `103` and DNS CT `200` configurations remain unchanged. No mixed-root apply
or host/network reload is part of this path.

The package extracts the fixed vendor archive without running Debian maintainer
scripts. Normal ELF dependencies and shell paths are patched. The opaque gateway
executable must remain byte-identical to the vendor copy and uses `nix-ld`;
rewriting that executable broke its embedded Node bootstrap. Shared vendor SSH
identities are excluded. The service uses the vendor checker under user `gwn`,
with a guarded root initializer and writable state at `/var/lib/gwn-manager`
(`/gwn` is its link). Nginx temp files live in state, not the Nix store.

Cold startup is sequential and can take several minutes. Verify the JSON
`/app/wizard/initial_info` endpoint as well as HTTPS; an active checker or static
login page alone is not application readiness.

## Recovery And Publication

Private preimages and operation markers live under
`~/.local/state/owl-red/gwn-lxc/` and `~/.local/state/owl-red/gwn-manager/`.
They are not independent backups. Do not copy old database directories over a
running controller. Review state and take a native database/configuration backup
before upgrades; restore testing and controller-outage acceptance remain pending.

The initializer refuses unknown existing state and vendor-version changes.
Same-version managed binary-path rebinding preserves configuration/data. Do not
remove its ownership marker to force an upgrade or rerun initialization.

Frontend certificates renew through cert-manager. The independent backend
leaf verified directly against its IP SAN `10.0.10.32` on Dec 1 and expires
**2027-10-28 01:47:44 UTC**. The committed CA expires **2126-10-04**; its
lifetime does not extend the leaf. Renewal under the same CA does not require
changing the trust anchor. If the CA itself changes, coordinate the runtime
CA input, ingress trust Secret and backend signer; do not remove the old
anchor before recovery is qualified. No automatic backend renewal is configured.

On November 30 the controller answered the application readiness request, and
the direct backend passed CA and IP verification. Fleet was reading `209d62e`;
both GitRepo templates contained `gitops/gwn-manager` but the active `fleet-local`
GitRepo did not. A clean render of that revision failed: the public
`backend-ca.pem` was present on the workstation but missing from Git. Do not
add the live path against that revision.

The bundle now uses `backend-ca.crt`, **one public CA certificate**, without
relaxing the ignore rules for PEM files or keys. Never publish
the controller's CA key, backend key, API session or recovery export. Before
adoption, verify the reviewed revision renders from a clean checkout, then
verify the actual backend with `openssl s_client -connect 10.0.10.32:8443
-verify_ip 10.0.10.32 -CAfile gitops/gwn-manager/backend-ca.crt
-verify_return_error </dev/null`. Coordinate the Technitium publication guard
before pushing; do not silently publish unrelated work. Compare existing live
resource ownership before asking Fleet to adopt the route. Recheck bundle
readiness, application JSON and TLS after adoption. Removing the Fleet path
can prune live objects; retain their recovery manifests and the public trust
anchor before any handoff. A working browser URL does not prove Fleet ownership.

**Adoption verified November 30.** Fleet and Technitium had already consumed
`7f0c12e`, which includes the public CA. From an archive of that revision, all
seven resources matched the effective live configuration. The running GitRepo
contained the other 28 declared paths in a different order. The handoff
appended only the GWN path, preserving their order and `forceSyncGeneration`.
The only SSA conflict was ownership of `.spec.paths` by `kubectl-patch`; a
resource-version-guarded apply under `fleetagent` transferred that field after
server dry-run verified the exact diff. No new Git push or direct application
deployment was required.

Both Bundle and BundleDeployment were Ready (applied deployment ID matched);
Helm reported revision 1 deployed in `infra-services`. The application JSON
returned `retCode: 0`; direct backend CA and IP verification passed. The two
existing non-ready bundles (Kometa and qBittorrent) are unrelated. Pre-adoption
objects and the public render were retained privately under
`~/.local/state/owl-red/gwn-fleet-adopt-t2rbtwqq/`. Do not remove the GitRepo
path as a diagnostic: Fleet can prune the working frontend. Controller-native
backup/restore and backend renewal are still separate work.

Dec 1 recovery preflight identified vendor `xtraBackup.sh` / `xtraRestore.sh`
in the deployed tree. The pair contains `eval` and recursive removal operations;
do **not** execute them as an unattended production qualification. CT201 had
15 GiB free and reported zero systemd restarts, neither of which qualifies
application-consistent backup or restore. Use a vendor-supported, reviewed
backup/export and a separate isolated restore target. Do not substitute a
live database-directory copy, replace keys or deliberately stop the only
controller in order to call this gate complete.