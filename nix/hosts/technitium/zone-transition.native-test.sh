#!/usr/bin/env bash
# Run with unshare -Urn, an empty network namespace and the CT200 Nix binary.
set -euo pipefail
umask 077
server=/nix/store/nvkjnkamw6mavi6kwj49ydrwa3zp4hxx-technitium-dns-server-14.0.0/bin/technitium-dns-server
sync=$(realpath "$(dirname "$0")/sync.sh")
[[ $(id -u) == 0 && $(awk 'NR==1{print $2}' /proc/self/uid_map) != 0 && -x "$server" ]] \
  || { echo "Requires the pinned binary and an unprivileged user namespace" >&2; exit 1; }
ip -j link show | jq -e 'map(.ifname)==["lo"]' >/dev/null
[[ -z $(ip route show default) ]]
ip link set lo up
ip link add fixture0 type veth peer name fixture1
ip addr add 192.0.2.1/24 dev fixture0
ip link set fixture0 up
ip link set fixture1 up
work=$(mktemp -d /tmp/owl-dns-transition.XXXXXXXX)
pid=''
cleanup() {
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    kill -INT "$pid"
    for _ in {1..25}; do
      kill -0 "$pid" 2>/dev/null || break
      sleep .2
    done
    if kill -0 "$pid" 2>/dev/null; then kill -KILL "$pid"; fi
    wait "$pid" 2>/dev/null || :
  fi
  # Only the private mktemp tree owned by this invocation.
  find "$work" -depth -delete
}
trap cleanup EXIT
export HOME="$work/home" STATE_DIR="$work/state" TOKEN_FILE="$work/token"
export REPO_URL="$work/origin" DHCP_ENABLE_ALLOWED=true GIT_CONFIG_NOSYSTEM=1
export REPO_DIR="$work/sync-checkout"
mkdir -p "$HOME" "$STATE_DIR" "$work/server" "$REPO_URL/gitops/technitium/"{zones,dhcp}
export DNS_SERVER_ADMIN_PASSWORD
DNS_SERVER_ADMIN_PASSWORD=$(openssl rand -hex 24)
env --default-signal=INT "$server" "$work/server" > "$work/server.log" 2>&1 &
pid=$!
base_url=http://127.0.0.1:5380/api
for _ in {1..100}; do
  kill -0 "$pid"
  if curl --disable --noproxy '*' -fs --max-time 1 -o /dev/null http://127.0.0.1:5380/; then break; fi
  sleep .2
done
printf '%s' "$DNS_SERVER_ADMIN_PASSWORD" | curl --disable --noproxy '*' -fsS --max-time 4 \
  "$base_url/user/login" -d user=admin --data-urlencode 'pass@-' | jq -jer 'select(.status=="ok")|.token' > "$TOKEN_FILE"
unset DNS_SERVER_ADMIN_PASSWORD
native() {
  local endpoint=$1; shift
  curl --disable --noproxy '*' -fsS --max-time 5 "$base_url/$endpoint" --data-urlencode "token@$TOKEN_FILE" "$@" |
    jq -ce 'select(.status=="ok")'
}
native zones/create -d 'zone=owl.red&type=Primary' >/dev/null
native zones/records/add -d 'zone=owl.red&domain=fixture.owl.red&type=A&ipAddress=192.0.2.10&ttl=300' >/dev/null
native dhcp/scopes/set -d 'name=fixture&startingAddress=192.0.2.100&endingAddress=192.0.2.200&subnetMask=255.255.255.0&routerAddress=192.0.2.1' >/dev/null
native dhcp/scopes/list | jq -e 'any(.response.scopes[];.name=="fixture" and .enabled)' >/dev/null
zone="$REPO_URL/gitops/technitium/zones/owl.red.zone"
cat > "$zone" <<'ZONE'
$ORIGIN owl.red.
$TTL 300
@ IN SOA ns hostmaster ( 1 3600 600 1209600 300 )
@ IN NS ns
ns IN A 192.0.2.1
fixture IN A 192.0.2.10
ZONE
printf '[{"name":"fixture","enabled":true}]\n' > "$REPO_URL/gitops/technitium/dhcp/scopes.json"
git -C "$REPO_URL" init -q -b main
commit() {
  git -C "$REPO_URL" add -- gitops/technitium
  git -C "$REPO_URL" -c user.name=Fixture -c user.email=fixture@example.invalid \
    -c commit.gpgsign=false commit -qm "$1" -m 'Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>'
  git -C "$REPO_URL" rev-parse HEAD
}
before=$(commit baseline)
printf '%s\n' "$before" > "$STATE_DIR/last-sha"
for stage in forward inverse; do
  if [[ "$stage" == forward ]]; then
    expected=192.0.2.11
    sed -i 's/( 1 3600/( 2 3600/;s/fixture IN A 192.0.2.10/fixture IN A 192.0.2.11/' "$zone"
  else
    expected=192.0.2.10
    sed -i 's/( 2 3600/( 3 3600/;s/fixture IN A 192.0.2.11/fixture IN A 192.0.2.10/' "$zone"
  fi
  next=$(commit "$stage")
  jq -n --arg from "$before" --arg to "$next" '{from:$from,to:$to,name:"fixture.owl.red"}' > "$STATE_DIR/zone-only.json"
  for _ in first repeat; do
    bash "$sync"
    [[ $(<"$STATE_DIR/last-sha") == "$next" && $(dig +short +norecurse @127.0.0.1 fixture.owl.red A) == "$expected" ]]
  done
  before=$next
done
printf 'private local change\n' > "$REPO_DIR/operator-local"
if bash "$sync"; then echo 'Dirty working copy was accepted' >&2; exit 1; fi
[[ -s "$REPO_DIR/operator-local" && $(<"$STATE_DIR/last-sha") == "$before" ]]
echo 'PASS: native 14.0.0 updated, served and reversed one A record; both no-change repeats and scope readbacks passed.'
