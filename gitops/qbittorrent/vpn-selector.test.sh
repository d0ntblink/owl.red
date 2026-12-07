#!/bin/sh
set -eu
VPN_CODE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
VPN_STATE=$(mktemp -d)
trap 'rm -f -- "$VPN_STATE/stable" "$VPN_STATE/request" "$VPN_STATE/vote"; rmdir -- "$VPN_STATE"' EXIT
# shellcheck source=gitops/qbittorrent/vpn-common.sh
. "$VPN_CODE/vpn-common.sh"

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
