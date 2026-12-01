#!/usr/bin/env bash
# Qualify the sensor binary from pinned installation media, never a live interface.
set -euo pipefail
umask 077
if [[ $# -lt 1 || $# -gt 3 || ( $# == 3 && $3 != --runtime-budget && $3 != --reload ) ]]; then
  echo "usage: $0 PINNED_ISO [REVIEWED_ET_ARCHIVE [--runtime-budget|--reload]]" >&2
  exit 2
fi
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
iso=${1:?Pass the locally verified VyOS ISO}
pin="$repo/vyos/image.json"
[[ $(id -u) != 0 ]] || { echo "Run as an ordinary controller user" >&2; exit 1; }
[[ $(sha256sum -- "$iso" | cut -d' ' -f1) == "$(jq -er .sha256 "$pin")" ]] ||
  { echo "Unexpected ISO digest" >&2; exit 1; }

work=$(mktemp -d /tmp/owl-ids-fixture.XXXXXXXX)
trap 'find "$work" -depth -delete' EXIT
root="$work/root"
updater_files=()
if [[ $# -ge 2 ]]; then
  updater_files=(usr/bin/suricata-update usr/bin/python3 usr/bin/python3.11
    usr/lib/python3.11 usr/lib/python3/dist-packages/suricata usr/lib/python3/dist-packages/yaml)
fi
if [[ $# == 3 ]]; then
  updater_files+=(usr/lib/file/magic.mgc usr/share/file/magic usr/share/file/magic.mgc
    usr/share/misc/magic usr/share/misc/magic.mgc etc/magic etc/magic.mime)
fi
if [[ "${3:-}" == --reload ]]; then
  updater_files+=(usr/bin/suricatasc usr/lib/suricata/python)
fi
"$repo/.venv/bin/python" - "$iso" "$work/fs.squashfs" <<'PY'
import pycdlib
import sys
image = pycdlib.PyCdlib()
image.open(sys.argv[1])
try:
    with open(sys.argv[2], "xb") as target:
        image.get_file_from_iso_fp(target, rr_path="/live/filesystem.squashfs")
finally:
    image.close()
PY
unsquashfs -processors 2 -no-xattrs -no-progress -quiet -d "$root" "$work/fs.squashfs" \
  lib lib64 usr/lib64/ld-linux-x86-64.so.2 'usr/lib/x86_64-linux-gnu/*.so*' \
  'usr/lib/x86_64-linux-gnu/dpdk/pmds-*/*.so*' \
  usr/bin/suricata etc/suricata/classification.config etc/suricata/reference.config \
  etc/suricata/threshold.config etc/suricata/suricata.yaml "${updater_files[@]}"
mkdir -p "$root/fixture" "$root/out" "$root/tmp"

# Two fixed TEST-NET datagrams to 192.0.2.2:9999: nonmatch first, canary second.
base64 -d > "$root/fixture/input.pcap" <<'PCAP'
1MOyoQIABAAAAAAAAAAAAP//AAABAAAAAfFTZQAAAAA4AAAAOAAAAAIAAAAAAgIAAAAAAQgARQAAKgABAABAEfa+wAACAcAAAgLPCScPABYAAG93bC1yZWQtbm9ybWFsAvFTZQAAAAA4AAAAOAAAAAIAAAAAAgIAAAAAAQgARQAAKgACAABAEfa9wAACAcAAAgLPCicPABYAAG93bC1yZWQtY2FuYXJ5
PCAP
cat > "$root/fixture/test.rules" <<'RULE'
alert udp 192.0.2.1 any -> 192.0.2.2 9999 (msg:"owl.red offline fixture"; content:"owl-red-canary"; dsize:14; sid:9000001; rev:1;)
RULE
cat > "$root/fixture/config.yaml" <<'YAML'
%YAML 1.1
---
default-log-dir: /out
classification-file: /etc/suricata/classification.config
reference-config-file: /etc/suricata/reference.config
unix-command:
  enabled: no
outputs:
  - eve-log:
      enabled: yes
      filetype: regular
      filename: /out/eve.json
      types:
        - alert
        - stats:
            totals: yes
            threads: no
YAML

# The positional argument is expanded inside the new namespace.
# shellcheck disable=SC2016
env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C timeout 35 unshare --user --map-root-user --net sh -eu -c '
  test "$(ip -o link show | wc -l)" -eq 1
  test -z "$(ip route show default)"
  exec prlimit --as=1073741824 --cpu=20 --fsize=8388608 -- \
    chroot "$1" /usr/bin/suricata --runmode single --init-errors-fatal \
      -l /out -c /fixture/config.yaml -S /fixture/test.rules -r /fixture/input.pcap
' fixture "$root"

jq -se 'any(.[]; .event_type == "stats" and .stats.decoder.pkts == 2)' "$root/out/eve.json" >/dev/null
jq -se '
  [ .[] | select(.event_type == "alert") ] |
  length == 1 and (.[0] | .pcap_cnt == 2 and
    .src_ip == "192.0.2.1" and .src_port == 53002 and
    .dest_ip == "192.0.2.2" and .dest_port == 9999 and .proto == "UDP" and
    .alert.signature_id == 9000001 and .alert.action == "allowed")
' "$root/out/eve.json" >/dev/null
echo "PASS: pinned passive engine produced one expected EVE alert on record 2; record 1 did not alert."

if [[ "${3:-}" == --reload ]]; then
  "$repo/.venv/bin/python" "$repo/scripts/suricata-et-qualify.py" "$root" "$2"
  # shellcheck disable=SC2016
  timeout -k 5 90 unshare -Urn sh -eu -c 'ip link set lo up; exec "$1" "$2" "$3"' fixture \
    "$repo/.venv/bin/python" "$repo/scripts/suricata-reload.test.py" "$root"
elif [[ $# -ge 2 ]]; then
  "$repo/.venv/bin/python" "$repo/scripts/suricata-et-qualify.py" "$root" "${@:2}"
fi
