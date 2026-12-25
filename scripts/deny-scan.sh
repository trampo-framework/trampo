#!/usr/bin/env bash
# Scan the tracked tree for terms that must never be published.
#   deny-scan.sh [terms-file]     terms also read from $DENY_TERMS (newline separated)
# The terms file stays out of git: publishing it would leak exactly what it protects.
set -euo pipefail
root=$(git rev-parse --show-toplevel)
terms_file=${1:-$root/deny-terms.txt}
tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
{ [ -f "$terms_file" ] && cat "$terms_file"; echo; printf '%s\n' "${DENY_TERMS:-}"; } | grep -v '^\s*$' | grep -v '^#' > "$tmp" || true

status=0
cd "$root"
# The maker chose to be named in the home page's footer. By hash: the name itself would be a find here.
maker_line=6fc8b55870283303ec96460873f42b91c6c7ace7a353051b459a74a486a19fc3
failed() { echo "deny-scan: the search failed" >&2; status=1; }
allowed() {
  case "$1" in
    '') ;;
    site/index.html:*) [ "$(printf '%s' "${1#site/index.html:*:}" | shasum -a 256 | cut -c1-64)" = "$maker_line" ];;
    *) false;;
  esac
}
if [ -s "$tmp" ]; then
  hits=$(git grep -n -i -F -f "$tmp" -- . ':!deny-terms.txt') || [ $? -eq 1 ] || failed
  allowed "$hits" || { printf '%s\n' "$hits"; echo "deny-scan: listed terms found above" >&2; status=1; }
fi
# Generic shapes no public file needs: ticket keys and 12-digit account ids.
# No \b: git grep -E ignores it on macOS, which left this scan blind there. The edges are spelled out instead.
edge='(^|[^A-Za-z0-9_])' end='($|[^A-Za-z0-9_])'
shapes=$(git grep -n -E "${edge}[A-Z]{2,6}-[0-9]{2,6}${end}|${edge}[0-9]{12}${end}" -- . ':!LICENSE' ':!scripts/deny-scan.sh') || [ $? -eq 1 ] || failed
if [ -n "$shapes" ]; then
  printf '%s\n' "$shapes"
  echo "deny-scan: ticket-key or account-id shapes found above; rename or allow explicitly" >&2; status=1
fi
[ $status -eq 0 ] && echo "deny-scan: clean"
exit $status
