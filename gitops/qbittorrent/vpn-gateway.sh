#!/bin/sh
set -eu
# shellcheck source=gitops/qbittorrent/vpn-common.sh
. "$VPN_CODE/vpn-common.sh"

known_profile "$VPN_DEFAULT" || die "default profile is not allowlisted"
initialize
egress_guard

if [ -f "$VPN_STATE/stable" ]; then
    read_stable || die "invalid stored stable profile"
else
    stable=$VPN_DEFAULT
    activated=$(date +%s)
fi
active=$stable
start_vpn "$active"

if ! wait_for_tunnel 48; then
    if [ "$active" != "$VPN_DEFAULT" ]; then
        log "stored profile $active did not qualify; trying $VPN_DEFAULT"
        stop_vpn
        active=$VPN_DEFAULT
        start_vpn "$active"
        wait_for_tunnel 48 || die "neither stored nor default profile qualified"
        activated=$(date +%s)
    else
        die "default profile did not qualify"
    fi
fi
atomic_record "$VPN_STATE/stable" "$active" "$activated"
log "running $active"

while kill -0 "$vpn_pid" 2>/dev/null; do
    if [ -f "$VPN_STATE/request" ]; then
        read_request || die "invalid rotation request"
        now=$(date +%s)
        receipt=
        if [ -f "$VPN_STATE/receipt" ]; then
            read -r receipt < "$VPN_STATE/receipt" || die "invalid rotation receipt"
            is_epoch "$receipt" || die "invalid rotation receipt"
        fi
        if eligible_request "$active" "$activated" "$now" "${receipt:-0}"; then
            atomic_record "$VPN_STATE/receipt" "$issued"
            log "testing rotation $active -> $to"
            stop_vpn
            start_vpn "$to"
            if wait_for_tunnel 48; then
                active=$to
                activated=$(date +%s)
                atomic_record "$VPN_STATE/stable" "$active" "$activated"
                log "rotation committed: $active"
            else
                log "candidate $to failed; restoring $active"
                stop_vpn
                start_vpn "$active"
                wait_for_tunnel 48 || die "previous profile failed to reconnect after rollback"
                activated=$(date +%s)
                atomic_record "$VPN_STATE/stable" "$active" "$activated"
                log "rollback verified: $active"
            fi
        fi
    fi
    sleep 5
done
die "Gluetun exited unexpectedly"
