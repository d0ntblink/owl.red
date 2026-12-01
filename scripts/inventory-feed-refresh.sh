#!/usr/bin/env bash
set -euo pipefail
umask 077
state="${HOME}/.local/state/owl-red/grype"
mkdir -p -- "$state"
exec 9>"$state/feed-pipeline.lock"
flock -w 900 9
case "${1:-}" in
  daily)
    /usr/bin/python3 scripts/inventory-advisories.py 64 --refresh-db
    /usr/bin/python3 scripts/inventory-vendor-feed.py
    ;;
  observed)
    /usr/bin/python3 scripts/inventory-advisories.py 8
    /usr/bin/python3 scripts/inventory-vendor-feed.py --cached-only
    ;;
  *) echo "expected daily or observed" >&2; exit 2 ;;
esac
/usr/bin/python3 scripts/inventory-vendor-feed.py --status
