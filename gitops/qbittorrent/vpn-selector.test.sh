#!/bin/sh
set -eu
VPN_CODE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
VPN_STATE=$(mktemp -d)
trap 'rm -f -- "$VPN_STATE/stable" "$VPN_STATE/request" "$VPN_STATE/vote"; rmdir -- "$VPN_STATE"' EXIT
# shellcheck source=gitops/qbittorrent/vpn-common.sh
. "$VPN_CODE/vpn-common.sh"

profile_count=$(awk '
    NF != 4 || $1 !~ /^[a-z0-9]+(-[a-z0-9]+)*$/ || ($2 != "udp" && $2 != "tcp") ||
        $3 !~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/ || $4 != 4443 || ++seen[$1] != 1 { invalid=1 }
    END { if (invalid || !NR) exit 1; print NR }
' "$VPN_CODE/vpn-profiles")
job_budget=$(awk '$1=="activeDeadlineSeconds:" {print $2}' "$VPN_CODE/vpn-benchmark.yaml")
# Include startup, probes, transfer timeouts, and tunnel teardown for every trial.
[ "$job_budget" -ge "$((profile_count * 130 + 120))" ]
[ "$job_budget" -lt 7200 ]

expect_rejection() {
    if "$@"; then die "unexpected acceptance: $*"; fi
}

qualifies 16000 20000
expect_rejection qualifies 16000 19999
expect_rejection qualifies 8000 11999
expect_rejection qualifies 0 7999
qualifies 0 8000

atomic_record "$VPN_STATE/stable" usa-chicago-udp 10000
read_stable
[ "$stable:$activated" = usa-chicago-udp:10000 ]
atomic_record "$VPN_STATE/stable" '../../unapproved' 10000
expect_rejection read_stable

atomic_record "$VPN_STATE/vote" usa-chicago-udp 10000 usa-newyork-udp 20000
confirmed_vote usa-chicago-udp 10000 usa-newyork-udp 22700
expect_rejection confirmed_vote usa-chicago-udp 10001 usa-newyork-udp 22700
expect_rejection confirmed_vote usa-chicago-udp 10000 canada 22700
expect_rejection confirmed_vote usa-chicago-udp 10000 usa-newyork-udp 22699
expect_rejection confirmed_vote usa-chicago-udp 10000 usa-newyork-udp 30801

atomic_record "$VPN_STATE/request" usa-chicago-udp 10000 usa-newyork-udp 27000
read_request
eligible_request usa-chicago-udp 10000 27900 26999
expect_rejection eligible_request usa-chicago-udp 10000 27901 26999
expect_rejection eligible_request usa-chicago-udp 10000 26999 26998
expect_rejection eligible_request usa-chicago-udp 10000 27000 27000
expect_rejection eligible_request usa-chicago-udp 10001 27000 26999
atomic_record "$VPN_STATE/request" usa-chicago-udp 10000 usa-chicago-udp 27000
expect_rejection read_request
atomic_record "$VPN_STATE/request" usa-chicago-udp '1+2' usa-newyork-udp 27000
expect_rejection read_request
printf 'FastestVPN selector policy tests passed\n'
