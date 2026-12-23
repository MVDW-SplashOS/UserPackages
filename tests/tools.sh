#!/bin/bash
# Installs all `tools` and `debian` packages from the live server into a folder of its own
# (about 5 GB) and looks for every command they declare.  tests/tools.sh DIR
set -euo pipefail
export FLATPAK_USER_DIR="${1:?where to install}"
flatpak --user remote-add --if-not-exists splashos https://usrpkg.splashos.com/splashos.flatpakrepo
bad=0
for d in "$(dirname "$0")"/../packages/*/; do
    id="$(basename "$d")"; grep -q '^kind: \(tools\|debian\)' "$d/package.yml" || continue
    flatpak --user install -y --noninteractive --or-update splashos "$id" >/dev/null
    list="$(flatpak --user info -m "$id" | sed -n 's/^commands=//p' | tr ';' ' ')"
    flatpak --user run --command=sh "$id" -c 'r=0; for c; do command -v "$c" >/dev/null || { echo "missing: $c"; r=1; }; done; exit $r' sh $list && echo "$id: $list" || bad=1
done
exit $bad
