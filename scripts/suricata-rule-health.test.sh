#!/usr/bin/env bash
set -euo pipefail
filter="$(dirname "$0")/../vyos/suricata-rule-health.jq"
check() {
  jq -cse -f "$filter" <<<"$1" | jq -e --arg want "$2" '.status == $want' >/dev/null
}
bad() {
  if jq -cse -f "$filter" <<<"$1" >/dev/null 2>&1; then
    echo "Invalid reply was accepted" >&2
    exit 1
  fi
}
check '{"return":"OK","message":[{"rules_loaded":15,"rules_failed":0,"rules_skipped":0}]}' loaded
check '{"return":"OK","message":[{"rules_loaded":0,"rules_failed":0,"rules_skipped":0}]}' empty
check '{"return":"OK","message":[{"rules_loaded":2,"rules_failed":0,"rules_skipped":0},{"rules_loaded":0,"rules_failed":0,"rules_skipped":0}]}' empty
check '{"return":"OK","message":[{"rules_loaded":15,"rules_failed":1,"rules_skipped":0}]}' partial
check '{"return":"OK","message":[{"rules_loaded":15,"rules_failed":0,"rules_skipped":1}]}' partial
bad ''
bad '{} {}'
bad '{"return":"NOK","message":"not ready"}'
bad '{"return":"OK","message":[]}'
bad '{"return":"OK","message":[{"rules_loaded":"15","rules_failed":0,"rules_skipped":0}]}'
bad '{"return":"OK","message":[{"rules_loaded":1,"rules_failed":0}]}'
echo "Suricata loader-health checks passed"
