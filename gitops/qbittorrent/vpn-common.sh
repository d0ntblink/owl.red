#!/bin/sh

log() { printf 'vpn-selector: %s\n' "$*" >&2; }
die() { log "$*"; exit 1; }

is_epoch() {
    case $1 in
        ''|*[!0-9]*|0*) return 1 ;;
    esac
    [ "${#1}" -le 10 ]
}

known_profile() {
    awk -v id="$1" '$1==id {n++} END {exit (n!=1)}' "$VPN_CODE/vpn-profiles"
}

check_profiles() {
    while read -r id protocol ipv4 port; do
        profile=$VPN_PRIVATE/$id.ovpn
        openvpn_protocol=$protocol
        [ "$protocol" != tcp ] || openvpn_protocol=tcp-client
        if [ "$(grep -Ec '^[[:space:]]*remote[[:space:]]' "$profile")" != 1 ] ||
            ! grep -Fxq "remote $ipv4 $port" "$profile" ||
            ! grep -Fxq "proto $openvpn_protocol" "$profile" ||
            ! grep -Fxq 'remote-cert-tls server' "$profile"; then
            die "profile $id does not match the allowlist or certificate policy"
        fi
    done < "$VPN_CODE/vpn-profiles"
}

atomic_record() (
    umask 077
    target=$1
    shift
    tmp=$(mktemp "$target.XXXXXX")
    trap 'rm -f -- "$tmp"' EXIT
    printf '%s\n' "$*" > "$tmp"
    mv -f -- "$tmp" "$target"
)

read_stable() {
    read -r stable activated extra < "$VPN_STATE/stable" &&
        [ -z "$extra" ] && known_profile "$stable" && is_epoch "$activated"
}

read_request() {
    read -r from generation to issued extra < "$VPN_STATE/request" &&
        [ -z "$extra" ] && known_profile "$from" && known_profile "$to" &&
        [ "$from" != "$to" ] && is_epoch "$generation" && is_epoch "$issued"
}

qualifies() {
    # A small absolute margin prevents switching between two equally slow links.
    [ "$2" -ge 8000 ] && { [ "$1" = 0 ] ||
        { [ "$2" -ge "$(($1 + 4000))" ] && [ "$(($2 * 100))" -ge "$(($1 * 125))" ]; }; }
}

confirmed_vote() {
    [ -f "$VPN_STATE/vote" ] &&
        read -r previous_from previous_generation previous_best prior extra < "$VPN_STATE/vote" &&
        [ -z "$extra" ] && is_epoch "$prior" &&
        [ "$1" = "$previous_from" ] && [ "$2" = "$previous_generation" ] &&
        [ "$3" = "$previous_best" ] && [ "$(($4 - prior))" -ge 2700 ] &&
        [ "$(($4 - prior))" -le 10800 ]
}

eligible_request() {
    [ "$from" = "$1" ] && [ "$generation" = "$2" ] &&
        [ "$issued" -le "$3" ] && [ "$(($3 - issued))" -le 900 ] &&
        [ "$issued" -gt "$4" ]
}

egress_guard() {
    # Gluetun owns the filter table; this mangle guard survives its process exit.
    for binary in iptables ip6tables; do
        add_jump=1
        if "$binary" -w 5 -t mangle -C OUTPUT -j OWL_VPN_GUARD 2>/dev/null; then
            add_jump=0
        fi
        {
            printf '*mangle\n:OWL_VPN_GUARD - [0:0]\n'
            printf '%s\n' '-A OWL_VPN_GUARD -o lo -j RETURN' '-A OWL_VPN_GUARD -o tun0 -j RETURN'
            if [ "$binary" = iptables ]; then
                for subnet in 10.244.0.0/16 10.96.0.0/12 10.0.10.0/24 10.0.20.0/24; do
                    printf '%s\n' "-A OWL_VPN_GUARD -d $subnet -j RETURN"
                done
                while read -r _ protocol ipv4 port; do
                    for uid in 0 1000; do
                        printf '%s\n' "-A OWL_VPN_GUARD -m owner --uid-owner $uid -d $ipv4 -p $protocol --dport $port -j RETURN"
                    done
                done < "$VPN_CODE/vpn-profiles"
            fi
            printf '%s\n' '-A OWL_VPN_GUARD -j DROP'
            [ "$add_jump" = 0 ] || printf '%s\n' '-I OUTPUT 1 -j OWL_VPN_GUARD'
            printf 'COMMIT\n'
        } | "${binary}-restore" --wait 5 --noflush || die "cannot enforce $binary outbound guard"
    done
}

vpn_pid=
start_vpn() {
    export OPENVPN_CUSTOM_CONFIG="$VPN_PRIVATE/$1.ovpn"
    /gluetun-entrypoint &
    vpn_pid=$!
}

stop_vpn() {
    [ -n "$vpn_pid" ] || return 0
    if kill -0 "$vpn_pid" 2>/dev/null; then
        kill -TERM "$vpn_pid" 2>/dev/null || true
        stop_attempts=0
        while kill -0 "$vpn_pid" 2>/dev/null; do
            [ "$stop_attempts" -lt 20 ] || die "Gluetun did not stop; exiting so kubelet cleans up"
            stop_attempts=$((stop_attempts + 1))
            sleep 1
        done
    fi
    wait "$vpn_pid" || true
    vpn_pid=
    # The pinned Gluetun can exit before its OpenVPN child releases tun0.
    # Signal only that orphan, adopted by this container's PID 1.
    for child in $(ps -o pid,ppid,stat,comm | awk -v parent="$$" \
        '$2==parent && $3 !~ /^Z/ && $4=="openvpn2.6" {print $1}'); do
        if [ -r "/proc/$child/status" ] && awk -v parent="$$" '
            /^Name:/ { name=$2 }
            /^PPid:/ { ppid=$2 }
            /^Uid:/ { uid=$2 }
            END { exit !(name=="openvpn2.6" && ppid==parent && (uid==0 || uid==1000)) }
        ' "/proc/$child/status"; then
            kill -TERM "$child" || die "could not stop the adopted OpenVPN process"
        fi
    done
    stop_attempts=0
    while ip link show dev tun0 >/dev/null 2>&1; do
        [ "$stop_attempts" -lt 10 ] || die "the previous OpenVPN process did not release tun0"
        stop_attempts=$((stop_attempts + 1))
        sleep 1
    done
}

tunnel_ready() {
    [ -n "$vpn_pid" ] && kill -0 "$vpn_pid" 2>/dev/null &&
        ip route get 1.1.1.1 | grep -qw 'tun0' &&
        timeout 4 /gluetun-entrypoint healthcheck >/dev/null 2>&1
}

wait_for_tunnel() {
    deadline=$(($(date +%s) + $1))
    while [ "$(date +%s)" -lt "$deadline" ]; do
        kill -0 "$vpn_pid" 2>/dev/null || return 1
        if tunnel_ready && timeout 6 wget -4q --no-proxy -T 4 -t 1 -O /dev/null \
            'https://speed.cloudflare.com/__down?bytes=1024'; then
            return 0
        fi
        sleep 2
    done
    return 1
}

initialize() {
    check_profiles
    OPENVPN_USER=$(cat "$VPN_PRIVATE/username")
    OPENVPN_PASSWORD=$(cat "$VPN_PRIVATE/password")
    if [ -z "$OPENVPN_USER" ] || [ -z "$OPENVPN_PASSWORD" ]; then
        die "missing VPN credentials"
    fi
    export OPENVPN_USER OPENVPN_PASSWORD
    trap 'stop_vpn; exit 0' TERM INT
}
