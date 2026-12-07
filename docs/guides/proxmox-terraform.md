# Proxmox cluster IaC — coverage, passthrough, and how to add a node

Audit of every guest on the Proxmox cluster vs. Terraform, the exact passthrough
commands, how to add a VM/LXC (incl. **adding a Talos node**), and inconsistencies to know.

The coverage baseline below was recorded 2026-06-18. The
[2026-10-14 audit](../issues/008-live-state-vs-repository.md) confirms eight
running guests, but not a safe whole-root apply: Technitium has one untagged NIC
versus five tagged target NICs, and live Talos is 1.8.1 versus the 1.7.5 source/
ISO pins. Follow [G4](../../ROADMAP.md#stabilization-gates) for the touched root.
Network work does not authorize NAS VM/passthrough/disk/boot/power changes.
VyOS production VM 103 is declared in its own root.
The old VM 100, its disk, installer ISO and
scaffold have been explicitly retired.

## How Terraform is run here

Use **independent** root modules with separate state; the examples below are not
an exhaustive module inventory. The wrapper injects
`root@pam` from Bitwarden (password auth — API tokens can't set privileged/passthrough config, see
[issue 003](../issues/003-proxmox-api-token-passthrough-restriction.md)):

```bash
scripts/terraform-run.sh -chdir=terraform/proxmox/technitium  plan   # Talos cluster + Technitium LXC
scripts/terraform-run.sh -chdir=terraform/proxmox/nas         plan   # Unraid NAS VM
scripts/terraform-run.sh -chdir=terraform/proxmox/vyos-vm     plan   # VyOS production VM lifecycle
```
Endpoint defaults to `https://10.0.10.3:8006/` (edge.pve). State is local/git-ignored ([ADR 015](../decisions/015-terraform-remote-state-deferred.md)).

## Coverage matrix (live guest → Terraform)

| VMID | Name | Node | Type | Terraform | Passthrough |
|------|------|------|------|-----------|-------------|
| 103 | `edge.owl.red` (VyOS) | edge | VM | `terraform/proxmox/vyos-vm/` (managed) | `hostpci0=01:00`, `hostpci1=04:00`, declared in Terraform |
| 101 | `nas.owl.red` (Unraid) | storage | VM | ✅ `terraform/proxmox/nas/nas.tf` (`started=false`, `protection=true`) | 4× `hostpci` + `usb0` |
| 301 | `macOS-VM` (test desktop shell) | storage | VM | [Imported independent root](../../terraform/proxmox/vm301/main.tf); [adoption and GUI boundary](#vm-301-test-desktop) | None |
| 200 | `technitium` | edge | LXC | ✅ `terraform/proxmox/technitium/technitium-lxc.tf` | none |
| 231 | `pdm` | cp1 | LXC | **scaffold** `terraform/proxmox/pdm/` (import pending) | none |
| 601 | `cp1-talos` | cp1 | VM | ✅ `terraform/proxmox/technitium/main.tf` (`control_planes`) | none |
| 602 | `cp2-talos` | cp2 | VM | ✅ `main.tf` | none |
| 603 | `cp3-talos` | cp3 | VM | ✅ `main.tf` | none |
| 604 | `worker1-talos` | worker1 | VM | ✅ `main.tf` (`workers`) | none |

Every current guest is represented in code. `231` remains a **scaffold** and must be
`terraform import`-ed and shown to produce **no plan diff** before any `apply` (see each file's header).

### VM 301 test desktop

This is a Proxmox guest on **storage**, not a nested VM inside Unraid 101.
On Dec 7 the existing `storage/301` was imported at
`proxmox_virtual_environment_vm.test_desktop`. No disk was created, moved
or resized. The system volume is `local-lvm:vm-301-disk-1`, **50 GiB**
(`virtio0`). The existing 4 MiB EFI volume and 2,548 MiB installer volume
were retained. The VM configuration fingerprint was identical before and
after import, the VM stayed stopped, and a full refreshed plan was a no-op.

The root covers the guest's identity, CPU, memory, network, VMware VGA and
EFI disk configuration. The operator owns power, console, boot order,
installer media, machine identity and existing custom QEMU arguments. The
provider pin reads `ide0` optical media as a disk and rounds `ide2` down to
2 GiB. Do not copy that list from state into a disk-creation plan. The
root checks the system disk by interface, storage ID, actual volume name
and logical size. It refuses to create a missing guest or destroy the one
in state. `prevent_destroy` is a Terraform guard, not a PVE lock or backup.
The existing system disk has `backup=0` and `cache=unsafe`; adoption did not
silently change these policies. Review them before keeping valuable data there.

For GUI work, open **storage → 301 (macOS-VM) → Console** in the existing
authenticated Proxmox web UI. No new public listener or VNC port is needed.
Adopting the shell does not install an OS or make attached media bootable.

To recheck the plan from the repo root, use the normal Bitwarden environment
for `scripts/terraform-run.sh`. Do not source `env.secret` as a shell script.
The VM 301 provider requires verified TLS to the storage node. Add the cluster
CA obtained over the already pinned SSH path to a **temporary copy** of the
controller trust bundle so the secrets service is still trusted:

```bash
(
  set -eu
  umask 077
  bundle=$(mktemp)
  trap 'rm -f -- "$bundle"' EXIT
  cat /etc/ssl/certs/ca-certificates.crt > "$bundle"
  ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes -i ~/.ssh/id_ed25519_owl_ansible \
    root@10.0.10.4 'cat /etc/pve/pve-root-ca.pem' >> "$bundle"
  export SSL_CERT_FILE="$bundle" PROXMOX_VE_INSECURE=false PROXMOX_VE_ENDPOINT=https://10.0.10.4:8006/
  root=terraform/proxmox/vm301
  terraform -chdir="$root" init -lockfile=readonly
  scripts/terraform-run.sh -chdir="$root" plan -detailed-exitcode
)
```

Exit `0` means no changes, `2` means review changes, and `1` means failure.
Use only this root and its private local state. Never apply a create,
replacement or disk change as part of adoption. For recovery on a fresh
controller, restore the private state or verify identity and use `terraform
import proxmox_virtual_environment_vm.test_desktop storage/301` through
the same wrapper and root. To relinquish ownership, back up state privately
and remove the binding **without destroying the VM**; retire the matching
resource and import block before planning again. Never publish state or
unredacted plan output, which can include opaque launch arguments.

## Hardware / USB Passthrough Reference

The following commands record existing hardware assignments. They are not
routine post-apply steps and must not be rerun for network work. Any proposed
passthrough change requires separate approval, live hardware verification and a
guest-specific recovery plan. Existing assignments are not being changed here.

**NAS (101), on `storage`:**
```bash
qm set 101 -hostpci0 '0000:01:00,pcie=1,rombar=0'   # LSI SAS3008 HBA #1
qm set 101 -hostpci1 '0000:03:00,pcie=1,rombar=0'   # LSI SAS3008 HBA #2
qm set 101 -hostpci2 '0000:02:00,pcie=1,rombar=0'   # NVIDIA GTX 1060 6GB (Plex)
qm set 101 -hostpci3 '0000:06:00,pcie=1,rombar=0'   # Intel 82599ES 10G SFP+
qm set 101 -usb0     'host=24a9:205a,usb3=1'         # virtual USB license gadget (issue 004)
```
**VyOS (103), on `edge`:** its two exclusive PCI assignments are owned by
[the VM root](../../terraform/proxmox/vyos-vm/main.tf). They are not a manual
post-apply step. VM 100 no longer exists; never replay its old `qm set` commands.
> `edge.owl.red` is **pinned** to `edge` (PCIe NIC passthrough); do not migrate it.
> `started=false` and `protection=true` are configuration values, not a guarantee
> that Terraform cannot stop or recreate a guest. Verify installed-provider
> semantics, lifecycle rules and the exact plan before any apply. Reject
> unintended power, replacement or hardware actions instead of relying on flags.

## Add a new Talos node (the easy path)

The cluster uses `for_each` maps in `terraform/proxmox/technitium/main.tf`.
The example below uses the accepted native-LAN `/24`, not VLAN activation approval.
Match the currently approved subnet/version plan and first prove that a reviewed
plan adds only the new node; existing cluster/LXC drift must not be applied with it.

1. **Hardware/PVE:** install Proxmox on the new mini-PC, join it to the cluster (e.g. node `worker2`),
   and put the Talos ISO on its `local:iso/` (`ansible/playbooks/04-prep-talos-iso.yml` or `pveam`/`wget`).
2. **Code** — add to `local.workers` (or `local.control_planes`) in `main.tf`:
   ```hcl
   "worker2-talos" = { node = "worker2", vmid = 605, ip = "10.0.10.25/24", mac = "02:00:00:00:00:25", cores = 4, memory = 12288 }
   ```
   The VM, the `talos_machine_configuration_apply`, and (for control planes) the VIP/etcd join all flow
   from that single entry.
3. **Repo bookkeeping** (keep these in sync — they are not auto-derived):
   - `ansible/inventory/hosts.yml` — add `worker2_pve` and `worker2_k8s`
   - [Device inventory](../device-inventory.md) — physical host and guest records
   - `gitops/technitium/zones/owl.red.zone` — `worker2.k8s A 10.0.10.25` + **bump SOA serial**
   - `gitops/technitium/dhcp-reservations.json` — MAC reservation
   - `talos/patches/worker2.yaml` — standalone patch (mirror of the `main.tf` inline patch)
4. **Review, then apply the approved plan only:** reject changes to existing guests, NICs, versions, passthrough or power which are not part of adding this node
5. **Verify:** `kubectl get nodes` (and `talosctl health`) shows the new node Ready.

For a new **non-Talos** VM/LXC use a suitable existing root as a reference, then
review resource identity, state, storage, network and power behavior. Do not copy
NAS/router hardware assignments or execute their passthrough reference commands
as boilerplate.

## Talos time source

The [shared time patch](../../talos/patches/time.yaml) is consumed by both
Terraform machine configuration resources. Include it alongside the
per-node network/storage patches for standalone preparation. Do **not**
apply the mixed Terraform root to change this one field.

On November 30 the four Talos 1.8.1 nodes had no explicit `machine.time`
and reported `time.cloudflare.com`. From each node `talosctl time --check
10.0.10.1` agreed with the router within 2 ms before the change. The native
`--mode=no-reboot --dry-run` diff added only the time server list. The worker
was trialled first with `--mode=try --timeout=3m`; the whole returned machine
configuration, effective time servers, synchronized time, unchanged boot IDs,
four Ready nodes, API VIP and three direct API endpoints, and three etcd
voters were checked before and after confirmation. The worker remained on
the router beyond the rollback interval before control planes were changed
one at a time. A final check after **all four** rollback deadlines verified
the time-only change persisted on every node, with synchronization and health
checks still passing. No provider apply, rebootstrap, PKI change or ISO change.

Use the pinned client and private talosconfig. For each node,
`get timeservers -o json` must report only `10.0.10.1`,
`get timestatus -o json` must report `synced: true` and `syncDisabled: false`,
and `time --check 10.0.10.1` must return an actual comparison. A ready API or
a fresh configuration timestamp by itself does not prove synchronized time.
Recovery is **one node at a time**: the exact private preimage and time-only
`inverse.json` are under `~/.local/state/owl-red/talos-ntp-<hostname>-*/`.
Check identity, review drift and use the inverse with the same guarded
dry-run/trial/confirm process. Never replay a stale whole machine config.

## Inconsistencies / take note

1. **ROADMAP §13.2 table was stale** — it listed the Talos VMs and the NAS as "needs `.tf`", but `601–604`
   are in `main.tf` and `101` is `nas.tf`. VM 100 has since been retired; only `231` (PDM) still has the noted scaffold/import gap.
2. **Misleading module name:** `terraform/proxmox/technitium/` provisions the **entire Talos cluster** *and*
   the Technitium LXC — not just Technitium. Consider renaming to `…/cluster` (or splitting the LXC out).
3. **NAS VM description drift (live):** the on-Proxmox description for VM 101 is stale/contradictory — it
   claims `hostpci0=0000:02:00` and that `hostpci2/3` were "REMOVED (I350 reclaimed)", and calls the 10G NIC an
   "I350". Reality + `nas.tf` say `hostpci0=01:00` with all four present and the 10G NIC is the **82599ES**
   (the I350 is onboard host-mgmt, not passed). `nas.tf` is correct; the live description should be corrected.
4. **Power flags are not lifecycle guarantees:** the source uses different `started`
   values for Talos and NAS/router guests. Reconcile actual provider/state behavior
   and review the plan; do not infer "never starts/stops/recreates" from those flags.
5. **Passthrough ownership is guest-specific:** VyOS hardware is declared in Terraform. NAS assignments above remain a protected historical/manual floor; do not move them or add a second writer during network work.
6. **Talos management uses `/24` IPs** after the completed prefix migration. That does not activate tagged VLANs or authorize an unrelated root apply.
7. **Talos generation matches the live version:** the 2026-10-30 read-only check
   confirmed all four nodes run 1.8.1 / Kubernetes 1.31.1. Machine-configuration
   generation and future ISO preparation now use 1.8.1. Existing VMs still have
   1.7.5 recovery ISOs attached and boot from `scsi0` first; those references are
   deliberately preserved until verified replacement media and a media-only
   plan are reviewed. No guest reboot or machine-configuration apply was performed.
   The private plan proposes only four machine-configuration updates, but comparison
   with live configuration found additional HostDNS/label differences and the
   worker's cluster-name difference. Resolve these deliberately before applying;
   valid Terraform and matching version pins do not prove no configuration drift.
8. **K8s control-plane VIP `10.0.10.20`** (`cluster_endpoint`) is real and now documented in the README service-VIP table.
