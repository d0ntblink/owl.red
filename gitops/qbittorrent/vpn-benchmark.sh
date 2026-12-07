#!/bin/sh
set -eu
# shellcheck source=gitops/qbittorrent/vpn-common.sh
. "$VPN_CODE/vpn-common.sh"

started=$(date +%s)
clock_cs() { awk '{printf "%.0f\n", $1 * 100}' /proc/uptime; }

sample_kbps() (
    bytes=4000000
    dest=/bench/data
    trap 'rm -f -- "$dest"' EXIT
    start=$(clock_cs)
    timeout 14 wget -4q --no-proxy -T 8 -t 1 -O "$dest" \
        "https://speed.cloudflare.com/__down?bytes=$bytes&nonce=$(date +%s)-$1" || exit 1
    finish=$(clock_cs)
    [ "$(wc -c < "$dest")" -eq "$bytes" ] && [ "$finish" -gt "$start" ] || exit 1
    printf '%s\n' "$((bytes * 8 / ((finish - start) * 10)))"
)

measure() {
    for index in 1 2 3; do
        tunnel_ready && sample_kbps "$index" || return 1
    done
}

initialize
egress_guard
read_stable || die "waiting for a valid production stable profile"
from=$stable
generation=$activated
best=
best_speed=0
active_speed=0
while read -r id _; do
    start_vpn "$id" > /bench/gluetun.log 2>&1
    if wait_for_tunnel 38 && samples=$(measure); then
        speed=$(printf '%s\n' "$samples" | sort -n | sed -n '2p')
        log "$id median ${speed} kbit/s"
        if [ "$id" = "$from" ]; then
            active_speed=$speed
        elif [ "$speed" -gt "$best_speed" ]; then
            best=$id
            best_speed=$speed
        fi
    else
        log "$id did not pass tunnel and throughput checks"
    fi
    stop_vpn
done < "$VPN_CODE/vpn-profiles"

now=$(date +%s)
read_stable || die "production stable profile became invalid"
if [ "$from" != "$stable" ] || [ "$generation" != "$activated" ]; then
    log "production changed during the benchmark; discarding results"
    exit 0
fi
if [ "$best_speed" -eq 0 ] && [ "$active_speed" -eq 0 ]; then
    die "no profile qualified; retaining current tunnel"
fi
if ! qualifies "$active_speed" "$best_speed"; then
    atomic_record "$VPN_STATE/vote" none
    log "no candidate beat $from by the required margin"
    exit 0
fi
if [ "$((now - generation))" -lt 21600 ] && [ "$active_speed" -gt 0 ]; then
    atomic_record "$VPN_STATE/vote" none
    log "performance rotation is on cooldown"
    exit 0
fi
if confirmed_vote "$from" "$generation" "$best" "$started"; then
    atomic_record "$VPN_STATE/request" "$from" "$generation" "$best" "$now"
    atomic_record "$VPN_STATE/vote" none
    log "requested $from -> $best after two independent wins"
else
    # Compare start times so a slow sweep does not invalidate the next scheduled vote.
    atomic_record "$VPN_STATE/vote" "$from" "$generation" "$best" "$started"
    log "first win for $best; waiting for the next scheduled benchmark"
fi
