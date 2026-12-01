# Fleet Bootstrap Manifests

This directory contains the bootstrap `GitRepo` manifests for Rancher Fleet.

## Quick Reference

| Item | Value |
|------|-------|
| Repo URL | `https://github.com/d0ntblink/owl.red.git` |
| Branch | `main` |
| Secret name | `owl-red-github-auth` |
| Namespace detection | `kubectl get ns | rg '^fleet-(local|default)$'` |
| Apply one of | `gitrepo-owl-red-fleet-local.yaml` or `gitrepo-owl-red-fleet-default.yaml` |

## Bootstrap Steps

| Step | Action | Expected result |
|------|--------|-----------------|
| 1 | Detect whether `fleet-local` or `fleet-default` exists | One Fleet namespace is confirmed |
| 2 | Create `owl-red-github-auth` in that same namespace | Fleet can authenticate to the private repo |
| 3 | Apply the matching `GitRepo` manifest | Fleet starts reconciling repo paths |
| 4 | Verify `GitRepo`, `Bundle`, and `BundleDeployment` health | Bundles move to ready state |

## Create The Git Credential Secret

```bash
kubectl -n fleet-local create secret generic owl-red-github-auth \
  --type=kubernetes.io/basic-auth \
  --from-literal=username='<github-username>' \
  --from-literal=password='<github-personal-access-token>'

kubectl -n fleet-default create secret generic owl-red-github-auth \
  --type=kubernetes.io/basic-auth \
  --from-literal=username='<github-username>' \
  --from-literal=password='<github-personal-access-token>'
```

Use only the command for the namespace that actually exists in the cluster.

## Apply

> **Always apply break-glass manifests with server-side apply under the
> `fleetagent` field manager.** Plain `kubectl apply -f` uses the
> `kubectl-client-side-apply` field manager, which later conflicts with Fleet's
> own server-side apply and wedges the bundle (`conflict ... .spec.<field>`,
> bundle stuck `WaitApplied`). See [issue 006](../../../docs/issues/006-fleet-ssa-field-ownership-conflict.md).

```bash
kubectl apply --server-side --field-manager=fleetagent \
  -f gitops/rancher/fleet/gitrepo-owl-red-fleet-local.yaml
# or
kubectl apply --server-side --field-manager=fleetagent \
  -f gitops/rancher/fleet/gitrepo-owl-red-fleet-default.yaml
```

## Verify

```bash
kubectl get gitrepo -A
kubectl get bundle -A | rg owl-red
kubectl get bundledeployment -A | rg owl-red
```

The complete desired path list is in the matching GitRepo manifest above.
Compare it with the live `.spec.paths` before applying; an omitted existing
path can remove a working bundle from GitOps management and trigger pruning.
Do not use an old abbreviated list to replace the active path set.

The 2026-10-30 read-only check confirmed that the live GitRepo already includes
`gitops/guest-portal`, whose deployment is Ready. Both source templates retain
that path. On November 30 `gitops/gwn-manager` was added to the active list
from published revision `7f0c12e` and its deployment converged; see the
[verified GWN handoff](../../../terraform/proxmox/gwn-manager/README.md#recovery-and-publication).
Adding the portal to source does not require recreating its deployment or secrets.

## Local Agent Scheduling

Apply the supported Cluster settings after the local cluster is registered:

```bash
kubectl -n fleet-local patch clusters.fleet.cattle.io local \
  --type=merge --field-manager=fleetagent \
  --patch-file=gitops/rancher/fleet/cluster-local-agent-patch.yaml
kubectl -n cattle-fleet-local-system rollout status deployment/fleet-agent
```

The patch adds the control-plane toleration; Fleet's agent-management
controller regenerates its own Bundle and Deployment. It does not replace
registration credentials, namespaces or controller-generated resources.
The current agent remains single-replica; the platform PDB permits its
rescheduling rather than claiming three-replica HA.

## Adoption Notes

- Some resources were originally installed outside Fleet and may need ownership adoption before Fleet can manage them cleanly.
- This is most relevant for Helm-managed or pre-existing objects such as MetalLB resources.
- Traefik is onboarded as a dedicated Fleet Helm bundle using the upstream chart and `gitops/traefik/values.yaml`, preserving continuity with the existing release name.
- If a bundle is stuck `WaitApplied` with a `conflict ... using ... .spec.<field>`
  error in the fleet-agent logs, a stale `kubectl-client-side-apply` /
  `before-first-apply` field manager owns the field. Re-assert ownership with:
  `kubectl apply --server-side --force-conflicts --field-manager=fleetagent -f <desired.yaml>`
  then force a sync. Full procedure in [issue 006](../../../docs/issues/006-fleet-ssa-field-ownership-conflict.md).

Preserve the complete field set already owned by `fleetagent` when using
server-side apply. A partial ConfigMap under that same manager can prune its
omitted data keys. Compare the full server dry-run result before applying.
Metadata-only adoption should preserve specifications and credential values.

If `waitingForValues` is set, inspect the controller-owned options Secret and
the desired/applied deployment IDs. Do not delete a BundleDeployment to recover
missing cached values: its finalizer can uninstall the working release.

## Rancher Certificate And Scheduling

Rancher retains its separate bootstrap Helm release. Apply the small
[management overlay](../management-tls-values.yaml) through that owning release,
reusing its private values rather than exporting the bootstrap password:

```bash
helm upgrade rancher rancher \
  --repo https://releases.rancher.com/server-charts/stable \
  --version 2.14.1 --namespace cattle-system \
  --reuse-values --server-side=false \
  --values gitops/rancher/management-tls-values.yaml --wait
```

The overlay selects the DNS-01 ClusterIssuer for `tls-rancher-ingress` and uses
the chart's `extraTolerations` setting to preserve control-plane eligibility.
Check live scheduling as well as stored Helm manifests before upgrades: manual
Deployment changes are not represented by old release values. Keep the existing
hostname, private bootstrap value, three replicas and application image intact.
