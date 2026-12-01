# Management Ingress

Fleet owns the pinned Traefik chart and its custom resources through
[values.yaml](values.yaml). The internal MetalLB VIP remains `10.0.10.201`.
Three replicas use control-plane tolerations and preferred spreading.

## TLS

Global backend certificate verification is enabled. The only scoped exception
is PDM's [ServersTransport](../pdm/pdm-serverstransport.yaml), referenced by
the PDM Service, not its Ingress. Do not restore a global bypass to repair
one backend.

The `management-ingress` Certificate uses the existing `letsencrypt-prod`
ClusterIssuer and DNS-01 automation for `traefik.owl.red`, `home.owl.red` and
`pdm.owl.red`. Its Secret supplies both the dashboard and the default TLSStore.
Rancher and Technitium retain separate Certificates. Private keys remain in
Kubernetes Secrets, never chart values or Git.

The [cert-manager controller](../cert-manager-controller/fleet.yaml) is pinned
to its existing version and uses public recursive resolvers only for DNS-01
self-checks. Internal split DNS does not contain the public ACME TXT records.
Normal client DNS and the separate scoped Cloudflare automation token remain
unchanged. Issuers stay in [their own bundle](../cert-manager/clusterissuer-prod.yaml).

Fleet normalizes only the webhook CA and verified API defaults omitted by the
chart. Admission rules, operations, API groups, service names/paths and failure
policy remain checked; entire webhook resources are not excluded.

## Dashboard Access

Both the dashboard/API route and its slash-normalizing redirect require the
`traefik-dashboard-access` middleware. Allowed sources are:

- `10.0.10.0/24`: native management network.
- `10.0.20.10/32`: the reserved administration workstation Wi-Fi address.

The LoadBalancer uses `externalTrafficPolicy: Local` to preserve source IPs.
Keep the allowlist narrow; do not allow all private networks. Forwarded headers
alone must not grant access. This is a network restriction, not user login:
trusted hosts or NAT/proxy endpoints allowed by the policy are trusted sources.
Remote administration needs a separately reviewed path.

## Internal SSO evaluation (not deployed)

**Recommendation:** trial authentik with one nonessential application that
supports native OIDC. Do not put an authentication redirect on the Traefik
entrypoint. The existing source restrictions, split DNS, TLS checks and native
accounts still apply. The [Fleet path list](../rancher/fleet/gitrepo-owl-red-fleet-local.yaml)
does not declare an IdP or outpost.

| Surface | Proposed boundary | What must continue to work |
|---|---|---|
| Future Grafana web UI | First choice for a trial: native [Generic OAuth/OIDC](https://grafana.com/docs/grafana/latest/setup-grafana/configure-security/configure-authentication/generic-oauth/), explicit allowed group mapped to Viewer. Prefer native SAML only for an app/edition that supports it but not OIDC. | Local Grafana administrator; datasource access is independent of browser login. No automatic administrator grant or linking privileged accounts by email. |
| Proxmox VE / Rancher | Consider native federation **after** the trial; qualify each installed version, realm/provider, group mapping and local account alongside it. Do not assume PDM supports the same realm as PVE. | Direct PVE local realm/console, Rancher local administrator, Kubernetes/Talos client certificates and scoped service tokens. No IdP on the path needed to repair the IdP. |
| Browser-only tools without federation | A per-app authentik forward-auth outpost is a candidate for an allowlisted UI such as Gatus. First inventory its metrics, API and probes; if the UI cannot be separated from needed non-browser paths, leave it unchanged. | Keep the source allowlist first, fail closed for protected routes on outpost failure, discard client-supplied identity headers and trust only the intended proxy/outpost. No IP/header-based impersonation or blanket `/api` exception. |
| Home Assistant, Plex/Jellyfin, Open WebUI, Arr/Seerr/downloaders | Keep native client, websocket, device and automation authentication. An optional supported *browser* integration is a separate per-app decision, not a reason to redirect these hosts. | HA companion/API and existing recorder; media clients, Plex server identity and maintenance jobs; [WebUI API keys](../open-webui/README.md#models-and-api) with no raw Ollama route; [Arr internal Services, keys and form logins](../../docs/issues/009-arr-access-and-integration-endpoints.md). |

[ADR 012](../../docs/decisions/012-cloudflare-tunnel-no-inbound-port-forwarding.md)
puts Cloudflare Tunnel **and Access** at the edge for individually approved
remote admin web apps. Authentik would be the internal identity provider; it
could later supply identity to Access, but that couples remote login to both
systems. Access still authorizes the public hostname; app roles still authorize
actions. LAN administration must resolve locally without contacting the edge.
Do not publish an IdP or recovery hostname by default, add a port forward, or
turn Access off to fix a non-browser client. [DDNS](../cloudflare-ddns/README.md)
is not evidence of an Access policy. Leave the existing Plex exception in
[ADR 022](../../docs/decisions/022-vyos-router-replacement.md) alone.

**Before entrusting an account to authentik:**

1. Select a supported [authentik release and deployment](https://docs.goauthentik.io/install-config/)
   for the cluster; budget server, worker and any outpost. If using the shared
   [PostgreSQL](../../docs/guides/postgresql.md), use a separate database/role.
   NAS loss would then take out new SSO sessions even with healthy IdP pods.
   Qualify restore of database, configuration, signing/encryption material and
   TLS/DNS on an isolated target; three storage replicas are not a backup.
2. Bind an application-specific client to exact HTTPS callbacks, minimal
   claims and a default-deny group. Require MFA for human administrators;
   enroll two independent WebAuthn/passkey authenticators and secure recovery
   material offline. Test a new session, lost first key, unmapped user, role
   removal and session expiry. Existing sessions are not a recovery test.
3. Before cutover, from an allowed management station in a **fresh** session,
   demonstrate the native local administrator path without authentik, then
   without Cloudflare, using a pilot-only failure simulation (no production
   outage). Demonstrate console/direct cluster access if ingress or NAS is
   unavailable. Local credentials and trusted client config must be retrievable
   without SSO, its database or its secret-sync service. Check native clients
   still succeed and unauthenticated/disallowed clients still fail. Never add
   a public bypass, widen an allowlist or disable TLS for the drill.
4. Record date, surface, dependency withheld, pass/fail and operator sign-off,
   **not** identities, tokens or recovery codes. Roll back only the pilot's
   provider/route through its owner; retain the local account and verify
   original access. Repeat after realm, DNS, proxy or credential changes.
   No login, enrollment, recovery drill or edge-policy verification was
   performed for this evaluation; federation remains gated on that evidence.

**Isolated recovery result (December 1 UTC):** the [Grafana OSS 13.3.2
fixture](../../monitoring/grafana-recovery.test.py) used the complete signed
distribution with an empty SQLite database, fresh random local credentials,
anonymous access off and Generic OAuth enabled. The OAuth route redirected
to the configured but deliberately unreachable IdP. In a separate fresh
session local login succeeded and the protected API confirmed local admin;
the native API authenticated independently and anonymous requests returned
401 before and after. No production route, account, token or workload was
created, and no outbound interface existed. This qualifies **Grafana's
local recovery path**, not a working authentik federation, a human passkey,
Cloudflare Access or restoration of the authentik database.

Repeat with the complete `/usr/share/grafana` tree from the signed Grafana
APT repository (`grafana` 13.3.2 amd64, `.deb` SHA-256
`ab62d8122404cc7510778d4f1c8cd7e8414b95f781a7a3d13f89f07ebb9382a6`).
The binary alone is insufficient. Verify the signed package index before
extraction; do not install or start a system service for this drill:

```bash
unshare -Urn sh -eu -c 'ip link set lo up; exec python3 monitoring/grafana-recovery.test.py "$1"' fixture /path/to/usr/share/grafana
```

## Change And Verify

Chart 42.3.0 uses `log.level`, replacing the older `logs.general.level` key.
Keep the chart pin and this values migration in the same change.

Helm does not upgrade existing CRDs automatically. Before a chart upgrade,
compare its pinned CRDs with the installed schemas and follow the upstream
CRD upgrade procedure through an explicitly approved maintenance action.
Refresh only the in-use Traefik Proxy CRDs, preserve their existing field
ownership, and retain the prior schemas for recovery. Traefik Hub CRDs are
outside this deployment's upgrade scope. Fleet remains the workload owner.

Custom Certificates, TLSStores, Middlewares and the redirect IngressRoute live
in `extraObjects` so the remote chart actually renders and owns them. Standalone
files beside a remote chart are not automatically part of its templates.
`helm.takeOwnership` permits adoption of the existing redirect objects.

After publishing, require matching desired/applied Fleet deployment IDs and
three Ready Traefik replicas:

```bash
kubectl -n fleet-local get bundle owl-red-gitops-traefik
kubectl -n traefik rollout status deployment/traefik
kubectl -n traefik get certificate management-ingress
```

Verify trusted HTTPS from the administration path, then require `403` on both
the API and redirect from an unauthorized source, including a forged forwarded
header. An in-cluster direct-pod test proves middleware behavior, not VLAN
firewall isolation. Verify Rancher, home, DNS and PDM remain reachable with
certificate verification enabled.

A healthy old release is insufficient while desired/applied IDs differ.
For `waitingForValues`, inspect the controller-owned options Secret before
changing workloads. Never delete a BundleDeployment as a generic repair:
its finalizer can uninstall the release.