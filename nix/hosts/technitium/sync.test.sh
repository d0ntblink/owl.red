#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PROJECT_DIR=$(cd -- "${SCRIPT_DIR}/../../.." && pwd)
TEST_ROOT=$(mktemp -d)
trap 'rm -rf -- "${TEST_ROOT}"' EXIT

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

git() {
  case "$*" in
    *"symbolic-ref --quiet --short HEAD") printf 'main\n' ;;
    *"status --porcelain --untracked-files=normal") printf '%s' "${MOCK_CHECKOUT_DIRTY:-}" ;;
    *"fetch --quiet origin"|*"merge --quiet --ff-only origin/main") ;;
    *"merge-base --is-ancestor HEAD origin/main") [[ "${MOCK_DIVERGED:-false}" == false ]] ;;
    *"merge-base --is-ancestor "*) [[ -v MOCK_USE_REAL_GIT ]] && command git "$@" ;;
    *"rev-parse HEAD") if [[ -v MOCK_USE_REAL_GIT ]]; then command git "$@"; else printf 'new-revision\n'; fi ;;
    *"show "*|*"diff "*|*"ls-tree "*) [[ -v MOCK_USE_REAL_GIT ]] && command git "$@" ;;
    *) printf 'Unexpected Git operation\n' >&2; return 1 ;;
  esac
}

curl() {
  local endpoint='' scope='' argument field data_pending=false invalid_field=false
  for argument in "$@"; do
    if [[ "${data_pending}" == true ]]; then
      field=${argument%%=*}
      [[ "${field}" != name ]] || scope=${argument#*=}
      [[ "${field}" != enabled && "${field}" != _* ]] || invalid_field=true
      data_pending=false
    else
      case "${argument}" in
        http://localhost:5380/api/*)
          endpoint=${argument#http://localhost:5380/api/}
          endpoint=${endpoint%%\?*}
          ;;
        -d|--data-urlencode) data_pending=true ;;
      esac
    fi
  done
  jq -cn --arg endpoint "${endpoint}" --arg scope "${scope}" \
    '{endpoint: $endpoint, scope: $scope}' >> "${MOCK_LOG}"
  if [[ "${MOCK_FAIL_ENDPOINT:-}" == "${endpoint}" ]]; then
    [[ "${MOCK_HTTP_FAILURE:-false}" != true ]] || return 22
    printf '{"status":"error","errorMessage":"Deliberate API failure"}\n'
    return 0
  fi
  case "${endpoint}" in
    zones/list)
      printf '{"status":"ok","response":{"zones":[{"name":"owl.red"}]}}\n'
      return 0
      ;;
    zones/records/get)
      jq -n --arg ip "$(cat "$MOCK_RECORD")" '{
        status:"ok",response:{zone:{name:"owl.red",type:"Primary",disabled:false,internal:false,dnssecStatus:"Unsigned"},
        records:[{name:"fixture.owl.red",type:"A",disabled:false,ttl:300,rData:{ipAddress:$ip}}]}}'
      return 0
      ;;
    zones/records/update)
      local old='' new='' ttl='' ptr='' hints=''
      for argument in "$@"; do
        case "$argument" in
          ipAddress=*) old=${argument#*=} ;; newIpAddress=*) new=${argument#*=} ;;
          ttl=*) ttl=${argument#*=} ;; ptr=*) ptr=${argument#*=} ;; updateSvcbHints=*) hints=${argument#*=} ;;
        esac
      done
      [[ "$old" == "$(<"$MOCK_RECORD")" && "$ttl:$ptr:$hints" == '300:false:false' ]] || return 22
      printf '%s\n' "$new" > "$MOCK_RECORD"
      ;;
    dhcp/scopes/get)
      jq -n --argjson reserved "${MOCK_MIGRATION_RESERVED:-[]}" '{status: "ok", response: {reservedLeases: $reserved}}'
      return 0
      ;;
    dhcp/leases/list)
      jq -n --argjson leases "${MOCK_MIGRATION_LEASES:-[]}" '{status: "ok", response: {leases: $leases}}'
      return 0
      ;;
    dhcp/scopes/list)
      if [[ "${MOCK_INVALID_LIST:-false}" == true ]]; then
        printf '{"status":"ok","response":{}}\n'
      else
        jq '{status: "ok", response: {scopes: .}}' "${MOCK_STATE}"
      fi
      return 0
      ;;
    dhcp/scopes/disable|dhcp/scopes/enable)
      if [[ "${MOCK_IGNORE_STATE:-}" != "${endpoint}" ]]; then
        jq --arg name "${scope}" --argjson enabled "$([[ "${endpoint}" == */enable ]] && printf true || printf false)" \
          'map(if .name == $name then .enabled = $enabled else . end)' \
          "${MOCK_STATE}" > "${MOCK_STATE}.next"
        mv -- "${MOCK_STATE}.next" "${MOCK_STATE}"
      fi
      ;;
    dhcp/scopes/set)
      if [[ "${invalid_field}" == true ]] || \
          ! jq -e --arg name "${scope}" 'any(.[]; .name == $name and .enabled == false)' "${MOCK_STATE}" > /dev/null; then
        printf '{"status":"error","errorMessage":"Unsafe scope-settings update"}\n'
        return 0
      fi
      if [[ "${MOCK_SET_ENABLES:-false}" == true ]]; then
        jq --arg name "${scope}" 'map(if .name == $name then .enabled = true else . end)' \
          "${MOCK_STATE}" > "${MOCK_STATE}.next"
        mv -- "${MOCK_STATE}.next" "${MOCK_STATE}"
      fi
      ;;
    settings/set|zones/create|zones/import|dhcp/scopes/removeReservedLease|dhcp/scopes/addReservedLease|dhcp/leases/convertToDynamic) ;;
    *) printf '{"status":"error","errorMessage":"Unexpected API operation"}\n'; return 0 ;;
  esac
  printf '{"status":"ok"}\n'
}
export -f git curl

dig() {
  [[ "${*: -3}" == '@127.0.0.1 fixture.owl.red. A' ]] || return 1
  printf ';; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1\n;; flags: qr %s; QUERY: 1, ANSWER: 1\n' "${MOCK_AA-aa}"
  printf 'fixture.owl.red. 300 IN A %s\n' "$(<"$MOCK_RECORD")"
}
export -f dig

setup_case() {
  local label="$1"
  CASE_DIR="${TEST_ROOT}/${label}"
  mkdir -p "${CASE_DIR}/repo/.git" "${CASE_DIR}/repo/gitops/technitium/dhcp" "${CASE_DIR}/state"
  export REPO_DIR="${CASE_DIR}/repo" STATE_DIR="${CASE_DIR}/state" TOKEN_FILE="${CASE_DIR}/token"
  export MOCK_STATE="${CASE_DIR}/scopes.json" MOCK_LOG="${CASE_DIR}/requests.jsonl"
  export DHCP_ENABLE_ALLOWED=false MOCK_FAIL_ENDPOINT='' MOCK_IGNORE_STATE='' MOCK_INVALID_LIST=false
  export MOCK_SET_ENABLES=false MOCK_HTTP_FAILURE=false
  export MOCK_MIGRATION_RESERVED='[]' MOCK_MIGRATION_LEASES='[]'
  printf 'offline-test-token\n' > "${TOKEN_FILE}"
  printf 'old-revision\n' > "${STATE_DIR}/last-sha"
  : > "${MOCK_LOG}"
  jq '.[0:2] | map(.enabled = false)' "${PROJECT_DIR}/gitops/technitium/dhcp/scopes.json" > "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
  jq '[.[] | {name, enabled: true}]' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${MOCK_STATE}"
  jq -n '{scopes: {vlan10_network_devices: {reservations: [
    {status: "confirmed", hardwareAddress: "02:00:00:00:00:10", ipAddress: "10.0.10.10", hostName: "test.owl.red"},
    {status: "pending", hardwareAddress: "TBD", ipAddress: "10.0.10.11", hostName: "pending.owl.red"}
  ]}}}' > "${REPO_DIR}/gitops/technitium/dhcp-reservations.json"
  printf '{}\n' > "${REPO_DIR}/gitops/technitium/settings.json"
  mkdir -p "${REPO_DIR}/gitops/technitium/zones"
  cp "${PROJECT_DIR}/gitops/technitium/zones/owl.red.zone" "${REPO_DIR}/gitops/technitium/zones/owl.red.zone"
}

run_sync() {
  bash "${SCRIPT_DIR}/sync.sh" > "${CASE_DIR}/output" 2>&1
}

setup_case unchanged_dns_inputs
export MOCK_USE_REAL_GIT=true
command git -C "$REPO_DIR" init -q
command git -C "$REPO_DIR" add gitops
command git -C "$REPO_DIR" -c user.name=Test -c user.email=test@example.invalid commit -qm baseline
command git -C "$REPO_DIR" rev-parse HEAD > "$STATE_DIR/last-sha"
command git -C "$REPO_DIR" -c user.name=Test -c user.email=test@example.invalid commit -qm app-only --allow-empty
jq '[.[] | {name, enabled}]' "$REPO_DIR/gitops/technitium/dhcp/scopes.json" > "$MOCK_STATE"
run_sync || { cat "$CASE_DIR/output"; fail 'Identical DNS inputs skipped incorrectly'; }
[[ $(< "$STATE_DIR/last-sha") == "$(command git -C "$REPO_DIR" rev-parse HEAD)" ]] || fail 'Identical input revision was not recorded'
jq -se 'all(.[]; .endpoint == "dhcp/scopes/list")' "$MOCK_LOG" > /dev/null || fail 'App-only revision performed DNS/DHCP writes'
: > "$MOCK_LOG"
printf '{"allowRecursion":true}\n' > "$REPO_DIR/gitops/technitium/settings.json"
command git -C "$REPO_DIR" add gitops
command git -C "$REPO_DIR" -c user.name=Test -c user.email=test@example.invalid commit -qm changed-settings
run_sync || { cat "$CASE_DIR/output"; fail 'Changed DNS inputs did not reconcile'; }
jq -se 'any(.[]; .endpoint == "settings/set")' "$MOCK_LOG" > /dev/null || fail 'Changed settings were incorrectly skipped'
unset MOCK_USE_REAL_GIT
printf 'PASS: app-only revisions do not write DNS/DHCP; changed inputs still reconcile\n'

expect_failure() {
  if run_sync; then fail 'Sync unexpectedly succeeded'; fi
  [[ "$(< "${STATE_DIR}/last-sha")" == old-revision ]] || fail 'Failed sync recorded a revision'
}

setup_case migration_hold
jq -n --argjson expires "$(($(date +%s) + 600))" '[{
  scope: "vlan10-network-devices", hardwareAddress: "02-00-00-00-00-99",
  ipAddress: "10.0.10.199", hostName: "migration", expires: $expires
}]' > "${REPO_DIR}/gitops/technitium/dhcp/migration-leases.json"
run_sync || { cat "${CASE_DIR}/output"; fail 'Migration hold sync failed'; }
jq -se '([.[] | select(.endpoint == "dhcp/scopes/addReservedLease")] | length == 2)' "${MOCK_LOG}" > /dev/null \
  || fail 'Unexpired migration hold was not applied with canonical reservations'
printf 'PASS: unexpired migration hold preserves its address\n'

setup_case expired_migration
printf 'new-revision\n' > "${STATE_DIR}/last-sha"
jq 'map(.enabled = false)' "${MOCK_STATE}" > "${MOCK_STATE}.next"
mv "${MOCK_STATE}.next" "${MOCK_STATE}"
jq -n '[{scope: "vlan10-network-devices", hardwareAddress: "02-00-00-00-00-99",
  ipAddress: "10.0.10.199", hostName: "migration", expires: 1}]' \
  > "${REPO_DIR}/gitops/technitium/dhcp/migration-leases.json"
export MOCK_MIGRATION_RESERVED='[{"hardwareAddress":"02-00-00-00-00-99","comments":"OWL-DHCP-MIGRATION expires=1"}]'
export MOCK_MIGRATION_LEASES='[{"scope":"vlan10-network-devices","hardwareAddress":"02-00-00-00-00-99","type":"Reserved"}]'
run_sync || { cat "${CASE_DIR}/output"; fail 'Expired migration cleanup failed'; }
jq -se 'any(.[]; .endpoint == "dhcp/leases/convertToDynamic") and
  all(.[]; .endpoint != "dhcp/scopes/addReservedLease" and .endpoint != "dhcp/scopes/enable")' "${MOCK_LOG}" > /dev/null \
  || fail 'Expired hold was not made dynamic on an unchanged revision'
printf 'PASS: expired hold returns to dynamic without a new revision or full sync\n'

for field in genericOptions captivePortal; do
  setup_case "guest_${field}"
  jq --arg key "$field" 'map(if .name == "vlan30-guest-net" then .[$key]="unqualified" else . end)' \
    "${PROJECT_DIR}/gitops/technitium/dhcp/scopes.json" > "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
  export DHCP_ENABLE_ALLOWED=true
  expect_failure
  grep -q 'Unreviewed guest DHCP field' "${CASE_DIR}/output" || fail 'Guest scope guard was not reached'
  [[ ! -s "${MOCK_LOG}" ]] || fail 'Unqualified guest option reached the API'
done
setup_case serving_guest
export DHCP_ENABLE_ALLOWED=true
cp "${PROJECT_DIR}/gitops/technitium/dhcp/scopes.json" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
jq 'map({name,enabled})' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${MOCK_STATE}"
run_sync || { cat "${CASE_DIR}/output"; fail 'Current guest scope was rejected'; }
jq -e 'any(.[]; .name == "vlan30-guest-net" and .enabled)' "${MOCK_STATE}" >/dev/null || fail 'Guest did not return to serving'
printf 'PASS: serving guest scope accepted; unqualified guest options refused before any API operation\n'

for invalid in missing malformed wrong_shape; do
  setup_case "serving_bad_registry_${invalid}"
  export DHCP_ENABLE_ALLOWED=true
  cp "${PROJECT_DIR}/gitops/technitium/dhcp/scopes.json" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
  jq 'map({name,enabled})' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${MOCK_STATE}"
  registry="${REPO_DIR}/gitops/technitium/dhcp-reservations.json"
  case "$invalid" in
    missing) rm "$registry" ;;
    malformed) printf '{' > "$registry" ;;
    wrong_shape) printf '{"scopes":[]}' > "$registry" ;;
  esac
  expect_failure
  jq -se 'all(.[]; .endpoint == "dhcp/scopes/list")' "${MOCK_LOG}" >/dev/null || fail 'Invalid registry caused API writes'
  jq -e 'all(.[]; .enabled)' "${MOCK_STATE}" >/dev/null || fail 'A serving scope was disabled'
done
printf 'PASS: missing, malformed or wrong-shape reservation manifests cannot quiesce serving scopes\n'

for invalid in missing bad_address extra_bad_zone external_directive symlink; do
  setup_case "serving_bad_zone_${invalid}"
  export DHCP_ENABLE_ALLOWED=true
  cp "${PROJECT_DIR}/gitops/technitium/dhcp/scopes.json" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
  jq 'map({name,enabled})' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${MOCK_STATE}"
  zone="${REPO_DIR}/gitops/technitium/zones/owl.red.zone"
  case "$invalid" in
    missing) rm -- "$zone" ;;
    bad_address) printf '\ninvalid IN A 300.0.0.1\n' >> "$zone" ;;
    extra_bad_zone) printf 'not a zone\n' > "${zone%/*}/other.zone" ;;
    external_directive) printf '\n%s fixture.inc\n' "\$INCLUDE" >> "$zone"; printf 'extra IN A 192.0.2.1\n' > "${CASE_DIR}/fixture.inc" ;;
    symlink) mv -- "$zone" "${CASE_DIR}/alternate.zone"; ln -s "${CASE_DIR}/alternate.zone" "$zone" ;;
  esac
  expect_failure
  jq -se 'length > 0 and all(.[]; .endpoint == "dhcp/scopes/list")' "${MOCK_LOG}" >/dev/null \
    || fail "Invalid zone caused API writes: ${invalid}"
  jq -e 'all(.[]; .enabled)' "${MOCK_STATE}" >/dev/null || fail "Serving scope disabled for ${invalid}"
  printf 'PASS: invalid zone stops before quiescing DHCP: %s\n' "$invalid"
done

setup_case disabled
run_sync || { cat "${CASE_DIR}/output"; fail 'Disabled-state sync failed'; }
jq -e 'all(.[]; .enabled == false)' "${MOCK_STATE}" > /dev/null || fail 'Scope remained enabled'
[[ "$(< "${STATE_DIR}/last-sha")" == new-revision ]] || fail 'Successful sync did not record revision'
jq -se 'all(.[]; .endpoint != "dhcp/scopes/enable") and
  ([.[] | select(.endpoint == "dhcp/scopes/addReservedLease")] | length == 1)' "${MOCK_LOG}" > /dev/null \
  || fail 'Activation occurred or pending reservation was applied'
printf 'PASS: disabled scope updates and confirmed-only reservations\n'

: > "${MOCK_LOG}"
run_sync || fail 'Converged repeated sync failed'
jq -se 'length == 1 and .[0].endpoint == "dhcp/scopes/list"' "${MOCK_LOG}" > /dev/null \
  || fail 'Converged repeated sync performed writes'
printf 'PASS: converged repeated sync performs no API writes\n'

setup_case unchanged
printf 'new-revision\n' > "${STATE_DIR}/last-sha"
run_sync || fail 'Unchanged-revision guard failed'
jq -e 'all(.[]; .enabled == false)' "${MOCK_STATE}" > /dev/null || fail 'Unchanged revision left DHCP drift'
jq -se 'all(.[]; .endpoint == "dhcp/scopes/list" or .endpoint == "dhcp/scopes/disable")' "${MOCK_LOG}" > /dev/null \
  || fail 'Unchanged revision performed a full sync'
printf 'PASS: disabled-state drift repaired without a new Git revision\n'

setup_case activation_locked
jq '.[0].enabled = true' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${CASE_DIR}/desired.next"
mv -- "${CASE_DIR}/desired.next" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
expect_failure
[[ ! -s "${MOCK_LOG}" ]] || fail 'Activation lock allowed API operations'
printf 'PASS: host activation lock rejects enabled desired state before API writes\n'

setup_case activation_allowed
export DHCP_ENABLE_ALLOWED=true
jq '.[0].enabled = true' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${CASE_DIR}/desired.next"
mv -- "${CASE_DIR}/desired.next" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
run_sync || { cat "${CASE_DIR}/output"; fail 'Approved activation failed'; }
jq -e '.[0].enabled == true and .[1].enabled == false' "${MOCK_STATE}" > /dev/null || fail 'Wrong scopes activated'
jq -se 'to_entries as $calls |
  ([$calls[] | select(.value.endpoint == "dhcp/scopes/addReservedLease") | .key] | max) <
  ([$calls[] | select(.value.endpoint == "dhcp/scopes/enable") | .key] | min)' "${MOCK_LOG}" > /dev/null \
  || fail 'Scope enabled before reservations completed'
printf 'PASS: explicitly allowed activation follows settings and reservations\n'

setup_case missing_scope
jq '.[0:1]' "${MOCK_STATE}" > "${CASE_DIR}/live.next"
mv -- "${CASE_DIR}/live.next" "${MOCK_STATE}"
expect_failure
jq -se 'all(.[]; .endpoint == "dhcp/scopes/list")' "${MOCK_LOG}" > /dev/null || fail 'Missing scope caused API writes'
printf 'PASS: missing scopes are not created enabled\n'

setup_case unmanaged_scope
jq '. + [{name: "unmanaged", enabled: true}]' "${MOCK_STATE}" > "${CASE_DIR}/live.next"
mv -- "${CASE_DIR}/live.next" "${MOCK_STATE}"
expect_failure
jq -se 'all(.[]; .endpoint == "dhcp/scopes/list")' "${MOCK_LOG}" > /dev/null || fail 'Unmanaged scope caused API writes'
printf 'PASS: unmanaged enabled scopes require ownership review\n'

for endpoint in dhcp/scopes/disable dhcp/scopes/set dhcp/scopes/addReservedLease dhcp/scopes/enable; do
  setup_case "failure_${endpoint//\//_}"
  export DHCP_ENABLE_ALLOWED=true MOCK_FAIL_ENDPOINT="${endpoint}"
  jq '.[0].enabled = true' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${CASE_DIR}/desired.next"
  mv -- "${CASE_DIR}/desired.next" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
  expect_failure
  printf 'PASS: API failure blocks success state: %s\n' "${endpoint}"
done

setup_case ignored_disable
export MOCK_IGNORE_STATE=dhcp/scopes/disable
expect_failure
jq -se 'all(.[]; .endpoint == "dhcp/scopes/list" or .endpoint == "dhcp/scopes/disable")' "${MOCK_LOG}" > /dev/null \
  || fail 'Failed disable read-back allowed configuration writes'
printf 'PASS: disable acknowledgement without state change is rejected\n'

setup_case ignored_enable
export DHCP_ENABLE_ALLOWED=true MOCK_IGNORE_STATE=dhcp/scopes/enable
jq '.[0].enabled = true' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${CASE_DIR}/desired.next"
mv -- "${CASE_DIR}/desired.next" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
expect_failure
printf 'PASS: enable acknowledgement without state change is rejected\n'

setup_case invalid_response
export MOCK_INVALID_LIST=true
expect_failure
printf 'PASS: invalid scope-state response is rejected\n'

setup_case unexpected_activation
export MOCK_SET_ENABLES=true
expect_failure
jq -e 'all(.[]; .enabled == false)' "${MOCK_STATE}" > /dev/null \
  || fail 'Unexpected settings activation was not disabled'
printf 'PASS: unexpected settings activation is disabled and fails the sync\n'

setup_case http_failure
export MOCK_FAIL_ENDPOINT=dhcp/scopes/list MOCK_HTTP_FAILURE=true
expect_failure
printf 'PASS: HTTP failure prevents a successful sync marker\n'

for invalid in missing_enabled string_enabled duplicate_name malformed_json; do
  setup_case "${invalid}"
  case "${invalid}" in
    missing_enabled) jq '.[0] |= del(.enabled)' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${CASE_DIR}/desired.next" ;;
    string_enabled) jq '.[0].enabled = "false"' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${CASE_DIR}/desired.next" ;;
    duplicate_name) jq '. + [.[0]]' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "${CASE_DIR}/desired.next" ;;
    malformed_json) printf '{\n' > "${CASE_DIR}/desired.next" ;;
  esac
  mv -- "${CASE_DIR}/desired.next" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
  expect_failure
  [[ ! -s "${MOCK_LOG}" ]] || fail 'Invalid manifest reached the API'
  printf 'PASS: invalid manifest rejected: %s\n' "${invalid}"
done

# The checkout update is intercepted here. Revision identity, parentage, diff
# and both zone blobs come from genuine private disposable Git commits.
setup_case armed_zone
export MOCK_USE_REAL_GIT=true DHCP_ENABLE_ALLOWED=true MOCK_RECORD="$CASE_DIR/live-a"
cp "${PROJECT_DIR}/gitops/technitium/dhcp/scopes.json" "${REPO_DIR}/gitops/technitium/dhcp/scopes.json"
jq 'map({name,enabled})' "${REPO_DIR}/gitops/technitium/dhcp/scopes.json" > "$MOCK_STATE"
command git -C "$REPO_DIR" init --quiet
fixture_commit() {
  command git -C "$REPO_DIR" add -- .
  command git -C "$REPO_DIR" -c user.name=Fixture -c user.email=fixture@example.invalid \
    -c commit.gpgsign=false commit --quiet -m "$1" -m 'Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>'
}
zone="$REPO_DIR/gitops/technitium/zones/owl.red.zone"
printf 'fixture 300 IN A 192.0.2.1\n' >> "$zone"
fixture_commit baseline
base=$(command git -C "$REPO_DIR" rev-parse HEAD)
printf '%s\n' "$base" > "$STATE_DIR/last-sha"
printf '192.0.2.1\n' > "$MOCK_RECORD"
arm() {
  jq -n --arg from "$1" --arg to "$2" '{from:$from,to:$to,name:"fixture.owl.red"}' > "$STATE_DIR/zone-only.json"
  chmod 600 "$STATE_DIR/zone-only.json"
}
arm "$base" 1111111111111111111111111111111111111111
run_sync || { cat "$CASE_DIR/output"; fail 'Failed while waiting for authorized revision'; }
assert_no_full_pass() {
  jq -se 'length>0 and all(.[]; .endpoint=="dhcp/scopes/list" or
    .endpoint=="zones/records/get" or .endpoint=="zones/records/update")' "$MOCK_LOG" >/dev/null ||
    fail 'Armed zone-only transition fell through to unrelated writes'
}
assert_no_full_pass
advance_zone() {
  local old new
  old=$(awk '/; serial /{print $1; exit}' "$zone")
  new=$((old+1))
  sed -i "s/$old ; serial/$new ; serial/; s/^fixture 300 IN A .*/fixture 300 IN A $1/" "$zone"
}
advance_zone 192.0.2.2
fixture_commit candidate
candidate=$(command git -C "$REPO_DIR" rev-parse HEAD)
if run_sync; then fail 'Unreviewed revision accepted while armed'; fi
assert_no_full_pass
arm "$base" "$candidate"
export MOCK_FAIL_ENDPOINT=zones/records/update
if run_sync; then fail 'Native update error was acknowledged'; fi
[[ "$(<"$STATE_DIR/last-sha")" == "$base" && "$(<"$MOCK_RECORD")" == 192.0.2.1 ]] || fail 'Failed update advanced state'
unset MOCK_FAIL_ENDPOINT
export MOCK_AA=''
if run_sync; then fail 'Unauthoritative serving answer accepted'; fi
[[ "$(<"$STATE_DIR/last-sha")" == "$base" && "$(<"$MOCK_RECORD")" == 192.0.2.2 ]] || fail 'Bad post-write state'
assert_no_full_pass
unset MOCK_AA
: > "$MOCK_LOG"
run_sync || { cat "$CASE_DIR/output"; fail 'Could not confirm already-applied change'; }
run_sync || fail 'Repeat zone-only readback failed'
assert_no_full_pass
jq -se 'all(.[]; .endpoint!="zones/records/update")' "$MOCK_LOG" >/dev/null || fail 'Retried acknowledged record write'
[[ "$(<"$STATE_DIR/last-sha")" == "$candidate" ]] || fail 'Verified revision not recorded'
advance_zone 192.0.2.1
fixture_commit inverse
inverse=$(command git -C "$REPO_DIR" rev-parse HEAD)
arm "$candidate" "$inverse"
run_sync || fail 'Reviewed inverse failed'
[[ "$(<"$MOCK_RECORD")" == 192.0.2.1 ]] || fail 'Inverse did not restore original address'
assert_no_full_pass
advance_zone 192.0.2.2
printf '\nunrelated IN A 192.0.2.3\n' >> "$zone"
fixture_commit extra
arm "$inverse" "$(command git -C "$REPO_DIR" rev-parse HEAD)"
if run_sync; then fail 'Additional zone data change accepted'; fi
assert_no_full_pass
[[ "$(<"$STATE_DIR/last-sha")" == "$inverse" ]] || fail 'Extra records advanced state'
printf 'PASS: real Git single-A transition, refused drift, failure, serving readback, repeat and inverse without DHCP writes\n'