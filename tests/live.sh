#!/bin/bash
# Is the server in order? Only reads.
set -uo pipefail
url=https://usrpkg.splashos.com; bad=0
for f in summary.idx summary.idx.sig config splashos.flatpakrepo store/front.json; do
  curl -fsS -m 30 -o /dev/null "$url/$f?t=$(date +%s)" || { echo "::error::$f is not on the server"; bad=1; }
done
# any file Flathub has and we do not
commit=objects/00/$(printf '0%.0s' {1..62}).filez
to="$(curl -s -m 30 -o /dev/null -w '%{http_code} %{redirect_url}' "$url/$commit")"
if [ "$to" != "302 https://dl.flathub.org/repo/$commit" ]; then
  echo "::warning::the web server does not send missing files on to Flathub yet (it says: $to). See Server in the README."
fi
exit $bad
