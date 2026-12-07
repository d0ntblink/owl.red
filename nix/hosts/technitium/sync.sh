#!/usr/bin/env bash
# Technitium full-sync — applies ALL GitOps config from the owl.red repo.
# Covers: server settings, DNS zones, DHCP scopes, DHCP reservations.
#
# DHCP serving state is checked even when the Git SHA has not changed.
# Triggered by: systemd timer (every 15 min) + manual: systemctl start technitium-sync
#
# Requires: /etc/technitium/sync.token (API token written by Ansible bootstrap).
# State:    /var/lib/technitium-sync/last-sha  (tracks last applied commit)
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/d0ntblink/owl.red.git}"
REPO_DIR="${REPO_DIR:-/opt/owl.red}"
STATE_DIR="${STATE_DIR:-/var/lib/technitium-sync}"
TOKEN_FILE="${TOKEN_FILE:-/etc/technitium/sync.token}"
DHCP_ENABLE_ALLOWED="${DHCP_ENABLE_ALLOWED:-false}"
API_BASE="http://localhost:5380/api"
GITOPS_DIR="${REPO_DIR}/gitops/technitium"

# ── Helpers ───────────────────────────────────────────────────────────────────

log()  { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die()  { log "ERROR: $*" >&2; exit 1; }

# POST to Technitium API with form data. Token is injected automatically.
# Additional curl args (--data-urlencode key=val, -d key=val) via "$@".
api_json() {
  local endpoint="$1"; shift
  local resp
  resp=$(printf '%s' "${TOKEN}" | curl -sf -X POST "${API_BASE}/${endpoint}" --data-urlencode 'token@-' "$@") \
    || die "HTTP error calling ${endpoint}"
  local status msg
  status=$(printf '%s' "${resp}" | jq -r '.status // "error"')
  msg=$(printf '%s' "${resp}" | jq -r '.errorMessage // ""')
  [[ "${status}" == "ok" ]] || die "${endpoint} — ${msg}"
  printf '%s\n' "${resp}"
}

api() {
  api_json "$@" > /dev/null
}

# Zone import: zone data is the raw POST body so token must be in the query string.
api_zone_import() {
  local zone="$1" zonefile="$2"
  local resp
  resp=$(curl -sf -X POST \
    "${API_BASE}/zones/import?token=${TOKEN}&zone=${zone}&overwrite=true&overwriteZone=true&overwriteSoaSerial=false" \
    -H "Content-Type: text/plain" \
    --data-binary @"${zonefile}") || die "Zone import failed: ${zone}"
  local status msg
  status=$(printf '%s' "${resp}" | jq -r '.status // "error"')
  msg=$(printf '%s' "${resp}" | jq -r '.errorMessage // ""')
  [[ "${status}" == "ok" ]] || die "zones/import (${zone}) — ${msg}"
}

read_scope_states() {
  SCOPE_STATES=$(api_json "dhcp/scopes/list")
  printf '%s' "${SCOPE_STATES}" | jq -e '
    .response.scopes | type == "array" and
    all(.[]; (.name | type == "string") and (.enabled | type == "boolean"))
  ' > /dev/null || die "Invalid DHCP scope-state response"
}

scope_state_matches() {
  printf '%s' "${SCOPE_STATES}" | jq -e --arg name "$1" --argjson enabled "$2" '
    any(.response.scopes[]; .name == $name and .enabled == $enabled)
  ' > /dev/null
}

disable_scope() {
  local name="$1"
  if scope_state_matches "${name}" true; then
    api "dhcp/scopes/disable" --data-urlencode "name=${name}"
    read_scope_states
    scope_state_matches "${name}" false || die "DHCP scope did not disable: ${name}"
    log "  Disabled DHCP: ${name}"
  fi
}

# Convert a JSON object to a bash array of --data-urlencode key=value pairs.
# Outputs null-delimited strings for safe consumption via readarray -d ''.
json_to_form_args() {
  jq -j 'to_entries[] | select(.key | startswith("_") | not) |
    "--data-urlencode\u0000", "\(.key)=\(.value | tostring)\u0000"' <<< "$1"
}

validate_zone() {
  local zone="$1" file="$2"
  [[ -f "$file" && ! -L "$file" && -s "$file" ]] || die "Invalid zone file"
  [[ $(stat -c %s -- "$file") -le 1048576 ]] || die "Zone file exceeds the preflight limit"
  [[ "$zone" =~ ^[a-z0-9][a-z0-9.-]*$ ]] || die "Invalid zone filename"
  LC_ALL=C awk '
    /^[[:space:]]*;/ { next }
    /^[[:space:]]*\$/ && toupper($1) != "$ORIGIN" && toupper($1) != "$TTL" { exit 1 }
  ' "$file" || die "Unsupported zone directive: $zone"
  named-checkzone -q -i local "$zone" "$file" || die "Zone preflight failed: $zone"
}

# This explicit maintenance mode never falls through to the full-sync writer.
zone_transition() (
  local arm="$1" from to name side sha work ttl old_ip new_ip serial_from serial_to ip
  local zone_path=gitops/technitium/zones/owl.red.zone
  [[ ! -L "$arm" && -f "$arm" && $(stat -c '%u:%a' "$arm") == "$(id -u):600" ]] \
    || die "Invalid zone-only authorization file"
  jq -e 'type == "object" and keys == ["from","name","to"] and
    (.from,.to | type == "string" and test("^[0-9a-f]{40}$")) and .from != .to and
    (.name | type == "string" and test("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.owl\\.red$"))' \
    "$arm" >/dev/null || die "Invalid zone-only transition"
  from=$(jq -r .from "$arm"); to=$(jq -r .to "$arm"); name=$(jq -r .name "$arm")
  assert_serving() {
    jq -e --argjson desired "$SCOPES_JSON" '
      [.response.scopes[] | {name,enabled}] as $live |
      ($desired|length)>0 and all($desired[]; .enabled) and
      all($desired[]; .name as $n | ([$live[]|select(.name==$n)] == [{name:$n,enabled:true}])) and
      all($live[]; . as $s | ($s.enabled|not) or any($desired[]; .name==$s.name))
    ' <<< "$SCOPE_STATES" >/dev/null || die "Zone-only transition requires converged serving scopes"
  }
  assert_serving
  if [[ "$CURRENT_SHA" == "$from" && "$LAST_SHA" == "$from" ]]; then
    log "Zone-only transition armed; waiting for its exact revision"
    exit 0
  fi
  [[ "$CURRENT_SHA" == "$to" && ( "$LAST_SHA" == "$from" || "$LAST_SHA" == "$to" ) ]] \
    || die "Unexpected revision while zone-only transition is armed"
  [[ $(git -C "$REPO_DIR" show -s --format=%P "$to") == "$from" &&
     $(git -C "$REPO_DIR" diff --no-renames --name-status "$from" "$to" --) == $'M\t'"$zone_path" ]] \
    || die "Zone-only transition is not an isolated single-parent zone edit"
  work=$(mktemp -d)
  trap 'rm -f -- "$work"/{from,to}.{zone,rrs,masked,target,serial}; rmdir -- "$work"' EXIT
  for side in from to; do
    if [[ "$side" == from ]]; then sha="$from"; else sha="$to"; fi
    [[ $(git -C "$REPO_DIR" ls-tree "$sha" -- "$zone_path") == '100644 blob '* ]] || die "Expected a regular Git zone blob"
    git -C "$REPO_DIR" show "$sha:$zone_path" > "$work/$side.zone"
    validate_zone owl.red "$work/$side.zone"
    named-checkzone -q -D -i local -o "$work/$side.rrs" owl.red "$work/$side.zone"
    # Mask exactly the A value and apex serial. TTL, zone contents and all
    # other SOA fields must remain identical in the canonical database.
    awk -v owner="$name." -v base="$work/$side" '
      $1==owner {
        if (NF!=5 || $3!="IN" || $4!="A") exit 1
        print $2, $5 > (base ".target"); $5="@address"; a++
      }
      $1=="owl.red." && $4=="SOA" {
        if (NF!=11 || $7 !~ /^[0-9]+$/) exit 1
        print $7 > (base ".serial"); $7="@serial"; s++
      }
      {print}
      END {if(a!=1 || s!=1) exit 1}
    ' "$work/$side.rrs" > "$work/$side.masked" || die "Not a single ordinary A record"
  done
  cmp -s "$work/from.masked" "$work/to.masked" || die "Additional zone changes refused"
  read -r ttl old_ip < "$work/from.target"
  read -r ttl new_ip < "$work/to.target"
  serial_from=$(<"$work/from.serial"); serial_to=$(<"$work/to.serial")
  if [[ "$old_ip" == "$new_ip" ]] || (( serial_to <= serial_from || serial_to - serial_from >= 2147483648 )); then
    die "Expected a new A value and a forward SOA serial"
  fi
  native_ip() {
    api_json zones/records/get -d zone=owl.red --data-urlencode "domain=$name" | jq -er \
      --arg name "$name" --argjson ttl "$ttl" '
      .response | select(.zone.name=="owl.red" and .zone.type=="Primary" and
        .zone.disabled==false and .zone.internal==false and .zone.dnssecStatus=="Unsigned") |
      .records | select(length==1) | .[0] |
      select(.type=="A" and .name==$name and .ttl==$ttl and .disabled==false and
        (.expiryTtl//0)==0 and (.comments//"")=="" and (.rData|keys)==["ipAddress"]) | .rData.ipAddress'
  }
  ip=$(native_ip) || die "Live A record is absent, ambiguous or has unmanaged attributes"
  if [[ "$ip" == "$old_ip" && "$LAST_SHA" == "$from" ]]; then
    api zones/records/update -d zone=owl.red --data-urlencode "domain=$name" -d type=A \
      --data-urlencode "ipAddress=$old_ip" --data-urlencode "newIpAddress=$new_ip" \
      --data-urlencode "ttl=$ttl" -d ptr=false -d createPtrZone=false -d updateSvcbHints=false
  elif [[ "$ip" != "$new_ip" ]]; then
    die "Live A record diverged from the reviewed transition"
  fi
  [[ $(native_ip) == "$new_ip" ]] || die "A record update not confirmed by native readback"
  dig +time=2 +tries=1 +norecurse +noall +comments +answer @127.0.0.1 "$name." A |
    awk -v name="$name." -v ttl="$ttl" -v ip="$new_ip" '
      /->>HEADER<<-/ && /status: NOERROR,/ {ok=1}
      /^;; flags:/ && /[ ;]aa[ ;]/ {aa=1}
      NF && $0 !~ /^;/ {n++; if(NF==5 && $1==name && $2==ttl && $3=="IN" && $4=="A" && $5==ip) hit++}
      END {exit !(ok && aa && n==1 && hit==1)}' || die "Authoritative A answer not confirmed"
  read_scope_states
  assert_serving
  if [[ "$LAST_SHA" != "$to" ]]; then
    printf '%s\n' "$to" > "$STATE_DIR/last-sha.next"
    mv -- "$STATE_DIR/last-sha.next" "$STATE_DIR/last-sha"
  fi
  log "Verified zone-only transition; no full sync or DHCP mutation"
)

# ── Preflight ─────────────────────────────────────────────────────────────────

[[ -s "${TOKEN_FILE}" ]] || die "API token missing at ${TOKEN_FILE} — run Ansible bootstrap first"
TOKEN=$(tr -d '[:space:]' < "${TOKEN_FILE}")
mkdir -p "${STATE_DIR}"

# ── Git sync ──────────────────────────────────────────────────────────────────

if [[ -d "${REPO_DIR}/.git" ]]; then
  branch=$(git -C "${REPO_DIR}" symbolic-ref --quiet --short HEAD) || die "Detached sync checkout"
  [[ "$branch" == main ]] || die "Sync checkout is not on main"
  dirty=$(git -C "${REPO_DIR}" status --porcelain --untracked-files=normal)
  [[ -z "$dirty" ]] || die "Sync checkout has local changes; leaving it untouched"
  git -C "${REPO_DIR}" fetch --quiet origin
  git -C "${REPO_DIR}" merge-base --is-ancestor HEAD origin/main || die "Sync checkout diverged from origin/main"
  git -C "${REPO_DIR}" merge --quiet --ff-only origin/main
else
  git clone --quiet --branch main "${REPO_URL}" "${REPO_DIR}"
fi

CURRENT_SHA=$(git -C "${REPO_DIR}" rev-parse HEAD)
LAST_SHA=$(cat "${STATE_DIR}/last-sha" 2>/dev/null || echo "")

[[ -f "${GITOPS_DIR}/dhcp/scopes.json" ]] || die "DHCP scope manifest is missing"
SCOPES_JSON=$(jq -ce '
  if type == "array" and length > 0 and
     all(.[]; (.name | type == "string" and length > 0) and
              (.enabled | type == "boolean")) and
     ([.[].name] | length == (unique | length))
  then . else error("Expected unique named DHCP scopes with boolean enabled values") end
' "${GITOPS_DIR}/dhcp/scopes.json") || die "Invalid DHCP scope manifest"

# No client-specific CAPPORT service has been qualified. Do not pass an
# arbitrary new DHCP feature through scopes/set on the serving guest network.
jq -e '
  all(.[] | select(.name == "vlan30-guest-net");
    all(to_entries[]; (.key | startswith("_")) or
      ((.key as $k | ["name","enabled","startingAddress","endingAddress",
          "subnetMask","routerAddress","useThisDnsServer","dnsServers",
          "ntpServers","ignoreClientIdentifierOption","blockLocallyAdministeredMacAddresses",
          "leaseTimeDays","leaseTimeHours","leaseTimeMinutes","domainName"] | index($k)) != null
       and (.value | type == "boolean" or type == "number" or
         (type == "string" and (test("[[:cntrl:]]") | not))))))' \
  <<< "${SCOPES_JSON}" >/dev/null || die "Unreviewed guest DHCP field or value; CAPPORT is not qualified"

[[ "${DHCP_ENABLE_ALLOWED}" == "true" || "${DHCP_ENABLE_ALLOWED}" == "false" ]] \
  || die "DHCP_ENABLE_ALLOWED must be true or false"
if [[ "${DHCP_ENABLE_ALLOWED}" != "true" ]] && \
    printf '%s' "${SCOPES_JSON}" | jq -e 'any(.[]; .enabled)' > /dev/null; then
  die "DHCP activation is locked by host configuration"
fi

read_scope_states
printf '%s' "${SCOPE_STATES}" | jq -e --argjson desired "${SCOPES_JSON}" '
  .response.scopes as $live |
  all($desired[]; .name as $name | any($live[]; .name == $name))
' > /dev/null || die "A declared DHCP scope is missing; isolated bootstrap is required before attaching clients"
printf '%s' "${SCOPE_STATES}" | jq -e --argjson desired "${SCOPES_JSON}" '
  all(.response.scopes[];
    . as $live | (.enabled | not) or any($desired[]; .name == $live.name))
' > /dev/null || die "An unmanaged DHCP scope is enabled; review ownership before proceeding"

if [[ -e "$STATE_DIR/zone-only.json" || -L "$STATE_DIR/zone-only.json" ]]; then
  zone_transition "$STATE_DIR/zone-only.json"
  exit 0
fi

while IFS= read -r name; do
  disable_scope "${name}"
done < <(printf '%s' "${SCOPES_JSON}" | jq -r '.[] | select(.enabled == false) | .name')

RESERVATIONS_JSON='[]'
if [[ -f "${GITOPS_DIR}/dhcp-reservations.json" ]]; then
  RESERVATIONS_JSON=$(jq -ce '
    if (.scopes | type == "object" and all(.[]; .reservations | type == "array"))
      and ((.retiredReservations // []) | type == "array") then
      [.scopes | to_entries[] | (.key | gsub("_"; "-")) as $scope |
       .value.reservations[] | select(.hardwareAddress != "TBD" and .status == "confirmed") |
       {scope: $scope, hardwareAddress, ipAddress, hostName, comments: (.comments // "")}]
    else error("Invalid DHCP reservation structure") end
  ' "${GITOPS_DIR}/dhcp-reservations.json") || die "Invalid DHCP reservation manifest"
elif printf '%s' "${SCOPES_JSON}" | jq -e 'any(.[]; .enabled)' > /dev/null; then
  die "DHCP reservation manifest is required before activation"
fi

MIGRATION_LEASES='[]'
if [[ -f "${GITOPS_DIR}/dhcp/migration-leases.json" ]]; then
  MIGRATION_LEASES=$(jq -ce --argjson scopes "${SCOPES_JSON}" '
    if type == "array" and all(.[];
      (.scope | type == "string") and (.hardwareAddress | type == "string") and
      (.ipAddress | type == "string") and (.hostName | type == "string") and
      (.expires | type == "number" and . > 0) and
      (.scope as $name | any($scopes[]; .name == $name)))
    then . else error("Invalid expiring DHCP migration leases") end
  ' "${GITOPS_DIR}/dhcp/migration-leases.json") || die "Invalid DHCP migration lease manifest"
  while IFS= read -r lease; do
    name=$(printf '%s' "${lease}" | jq -r '.scope')
    hw=$(printf '%s' "${lease}" | jq -r '.hardwareAddress')
    marker=$(printf '%s' "${lease}" | jq -r '"OWL-DHCP-MIGRATION expires=\(.expires)"')
    details=$(api_json "dhcp/scopes/get" --data-urlencode "name=${name}")
    if printf '%s' "${details}" | jq -e --arg hw "${hw}" --arg marker "${marker}" '
      any(.response.reservedLeases[]?; .hardwareAddress == $hw and .comments == $marker)
    ' > /dev/null; then
      leases=$(api_json "dhcp/leases/list")
      if printf '%s' "${leases}" | jq -e --arg name "${name}" --arg hw "${hw}" '
        any(.response.leases[]?; .scope == $name and .hardwareAddress == $hw and .type == "Reserved")
      ' > /dev/null; then
        api "dhcp/leases/convertToDynamic" --data-urlencode "name=${name}" --data-urlencode "hardwareAddress=${hw}"
      else
        api "dhcp/scopes/removeReservedLease" --data-urlencode "name=${name}" --data-urlencode "hardwareAddress=${hw}"
      fi
    fi
  done < <(printf '%s' "${MIGRATION_LEASES}" | jq -c --argjson now "$(date +%s)" '.[] | select(.expires <= $now)')
fi

if { [[ "${CURRENT_SHA}" == "${LAST_SHA}" ]] ||
     { [[ "${LAST_SHA}" =~ ^[0-9a-f]{40}$ ]] &&
       git -C "${REPO_DIR}" merge-base --is-ancestor "${LAST_SHA}" "${CURRENT_SHA}" &&
       git -C "${REPO_DIR}" diff --quiet --no-ext-diff "${LAST_SHA}" "${CURRENT_SHA}" -- gitops/technitium/ ':(exclude)gitops/technitium/README.md'; }; } && \
    printf '%s' "${SCOPE_STATES}" | jq -e --argjson desired "${SCOPES_JSON}" '
      .response.scopes as $live |
      all($desired[]; . as $scope |
        any($live[]; .name == $scope.name and .enabled == $scope.enabled))
    ' > /dev/null; then
  if [[ "${CURRENT_SHA}" != "${LAST_SHA}" ]]; then
    printf '%s\n' "${CURRENT_SHA}" > "${STATE_DIR}/last-sha.next"
    mv -- "${STATE_DIR}/last-sha.next" "${STATE_DIR}/last-sha"
  fi
  log "DHCP state verified; DNS/DHCP inputs unchanged at ${CURRENT_SHA:0:8} — skipping full sync."
  exit 0
fi

log "Syncing ${LAST_SHA:0:8} → ${CURRENT_SHA:0:8}"

# A full pass imports every zone. Catch bad input before taking serving
# scopes offline, not after the first settings or zone write.
zones="${GITOPS_DIR}/zones"
[[ -d "${zones}" && ! -L "${zones}" && -f "${zones}/owl.red.zone" ]] \
  || die "Missing local authoritative zone"
zonefiles=("${zones}/"*.zone)
for zonefile in "${zonefiles[@]}"; do
  zone=$(basename "${zonefile}" .zone)
  validate_zone "$zone" "$zonefile"
done

while IFS= read -r name; do
  disable_scope "${name}"
done < <(printf '%s' "${SCOPES_JSON}" | jq -r '.[].name')

RESERVATIONS_JSON=$(jq -cn --argjson canonical "${RESERVATIONS_JSON}" \
  --argjson migrations "${MIGRATION_LEASES}" --argjson now "$(date +%s)" '
  $canonical + [$migrations[] | select(.expires > $now) |
    . + {comments: "OWL-DHCP-MIGRATION expires=\(.expires)"} | del(.expires)]
')

# ── Server settings ───────────────────────────────────────────────────────────
# gitops/technitium/settings.json — keys map 1:1 to /api/settings/set params.
# Fields prefixed with _ are comments and are ignored by json_to_form_args.

if [[ -f "${GITOPS_DIR}/settings.json" ]]; then
  log "→ settings"
  readarray -d '' form_args < <(json_to_form_args "$(cat "${GITOPS_DIR}/settings.json")")
  api "settings/set" "${form_args[@]}"
fi

# ── DNS zones ─────────────────────────────────────────────────────────────────
# gitops/technitium/zones/*.zone — standard BIND zone files.
# Each file basename (without .zone) is the zone name.

for zonefile in "${zonefiles[@]}"; do
  zone=$(basename "${zonefile}" .zone)
  log "→ zone: ${zone}"

  zone_exists=$(curl -sf "${API_BASE}/zones/list?token=${TOKEN}" \
    | jq -r --arg z "${zone}" '.response.zones[]? | select(.name == $z) | .name')

  if [[ -z "${zone_exists}" ]]; then
    api "zones/create" -d "zone=${zone}&type=Primary"
    log "  Created primary zone: ${zone}"
  fi

  api_zone_import "${zone}" "${zonefile}"
  log "  Imported: ${zonefile##*/}"
done

# ── DHCP scopes ───────────────────────────────────────────────────────────────
# gitops/technitium/dhcp/scopes.json — array of scope objects.
# Existing scopes are updated while disabled; lifecycle uses separate API calls.

if [[ -f "${GITOPS_DIR}/dhcp/scopes.json" ]]; then
  log "→ DHCP scopes"
  while IFS= read -r scope_json; do
    name=$(printf '%s' "${scope_json}" | jq -r '.name')
    readarray -d '' form_args < <(json_to_form_args "$(printf '%s' "${scope_json}" | jq 'del(.enabled)')")
    api "dhcp/scopes/set" "${form_args[@]}"
    read_scope_states
    if ! scope_state_matches "${name}" false; then
      disable_scope "${name}"
      die "DHCP scope was not disabled after settings update: ${name}"
    fi
    log "  ${name}"
  done < <(printf '%s' "${SCOPES_JSON}" | jq -c '.[]')
fi

# ── DHCP reservations ─────────────────────────────────────────────────────────
# gitops/technitium/dhcp-reservations.json — rich MAC registry.
# Sync applies entries where status=="confirmed" and hardwareAddress!="TBD".
# Scope name derived from JSON key (underscores → dashes).

if [[ -f "${GITOPS_DIR}/dhcp-reservations.json" ]]; then
  log "→ DHCP reservations"
  while IFS= read -r retired; do
    scope=$(printf '%s' "${retired}" | jq -r '.scope')
    hw=$(printf '%s' "${retired}" | jq -r '.hardwareAddress')
    ip=$(printf '%s' "${retired}" | jq -r '.ipAddress')
    details=$(api_json "dhcp/scopes/get" --data-urlencode "name=${scope}")
    if printf '%s' "${details}" | jq -e --arg hw "${hw}" --arg ip "${ip}" '
      any(.response.reservedLeases[]?; .hardwareAddress == $hw and .address != $ip)
    ' > /dev/null; then
      die "Retired DHCP reservation changed; refusing removal"
    fi
    if printf '%s' "${details}" | jq -e --arg hw "${hw}" --arg ip "${ip}" '
      any(.response.reservedLeases[]?; .hardwareAddress == $hw and .address == $ip)
    ' > /dev/null; then
      api "dhcp/scopes/removeReservedLease" --data-urlencode "name=${scope}" --data-urlencode "hardwareAddress=${hw}"
    fi
  done < <(jq -c '.retiredReservations[]?' "${GITOPS_DIR}/dhcp-reservations.json")
  while IFS= read -r res; do
    scope=$(printf '%s' "${res}" | jq -r '.scope')
    hw=$(printf '%s' "${res}" | jq -r '.hardwareAddress')
    ip=$(printf '%s' "${res}" | jq -r '.ipAddress')
    hostname=$(printf '%s' "${res}" | jq -r '.hostName')
    comments=$(printf '%s' "${res}" | jq -r '.comments')

    # Upsert: remove any existing reservation for this MAC first (no-op if absent),
    # then add with the desired IP. This handles both new entries and IP/hostname changes.
    curl -sf -X POST "${API_BASE}/dhcp/scopes/removeReservedLease" \
      -d "token=${TOKEN}" -d "name=${scope}" \
      --data-urlencode "hardwareAddress=${hw}" > /dev/null 2>&1 || true
    api "dhcp/scopes/addReservedLease" \
      -d "name=${scope}" \
      --data-urlencode "hardwareAddress=${hw}" \
      --data-urlencode "ipAddress=${ip}" \
      --data-urlencode "hostName=${hostname}" \
      --data-urlencode "comments=${comments}"
    log "  ${hostname} → ${ip}"
  done < <(printf '%s' "${RESERVATIONS_JSON}" | jq -c '.[]')
fi

while IFS= read -r name; do
  api "dhcp/scopes/enable" --data-urlencode "name=${name}"
  read_scope_states
  scope_state_matches "${name}" true || die "DHCP scope did not enable: ${name}"
  log "  Enabled DHCP: ${name}"
done < <(printf '%s' "${SCOPES_JSON}" | jq -r '.[] | select(.enabled) | .name')

read_scope_states
printf '%s' "${SCOPE_STATES}" | jq -e --argjson desired "${SCOPES_JSON}" '
  .response.scopes as $live |
  all($desired[]; . as $scope |
    any($live[]; .name == $scope.name and .enabled == $scope.enabled))
' > /dev/null || die "DHCP serving state does not match the manifest"

# ── Save state ────────────────────────────────────────────────────────────────

printf '%s\n' "${CURRENT_SHA}" > "${STATE_DIR}/last-sha"
log "Sync complete — commit ${CURRENT_SHA:0:8}"
