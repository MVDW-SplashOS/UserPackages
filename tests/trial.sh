#!/bin/bash
# The whole way with the examples and a key of its own: sync, serve as the
# server does, install with flatpak. Nothing leaves this machine.
set -euo pipefail
top="$(cd "$(dirname "$0")/.." && pwd)"; T="$(mktemp -d)"
export GNUPGHOME="$T/gpg" USRPKG_PACKAGES="$T/packages" USRPKG_URL=http://127.0.0.1:8099 FLATPAK_USER_DIR="$T/flatpak"
mkdir -m700 "$GNUPGHOME"; cp -r "$top/examples" "$USRPKG_PACKAGES"
cp -r "$top"/packages/com.splashos.{Rust,Tree,Exiftool} "$USRPKG_PACKAGES"
gpg --batch --passphrase '' --quick-gen-key 'Trial <trial@example.invalid>' rsa2048 sign never
key="$(gpg --list-keys --with-colons | awk -F: '/^fpr/{print $10;exit}')"
sync() { python3 "$top/tools/usrpkg.py" sync --out "$T/out" --state "$T/state" --work "$T/work" --key "$key"; test ! -e "$T/work/failed.txt"; }

sync
mkdir "$T/www"; cp -r "$T/out/." "$T/www/"
python3 "$top/tests/server.py" "$T/www" 8099 "$T/log" & trap 'kill %1' EXIT; sleep 1

flatpak --user remote-add splashos "$USRPKG_URL/splashos.flatpakrepo"
flatpak --user remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo || true
apps="com.example.Hello com.github.huluti.Coulr com.github.Darazaki.Spedread com.splashos.Rust com.splashos.Tree com.splashos.Exiftool"
for a in $apps; do flatpak --user install -y --noninteractive --no-deps splashos "$a"; done
flatpak --user update --appstream splashos
xml="$FLATPAK_USER_DIR/appstream/splashos/x86_64/active/appstream.xml"
grep -q '<id>org.mozilla.firefox</id>' "$xml"; grep -q '<id>com.example.Hello</id>' "$xml"
test "$(grep -c 'splashos::kind' "$xml")" = 6
grep -q '<binary>cargo</binary>' "$xml"; flatpak --user info -m com.splashos.Rust | grep -q '^commands=rustc;cargo;'
test -s "$FLATPAK_USER_DIR/appstream/splashos/x86_64/active/icons/128x128/com.example.Hello.png"
! flatpak --user info -m com.github.huluti.Coulr | grep -q network
! flatpak --user info -m com.github.Darazaki.Spedread | grep -q devices=dri
grep -q SplashOS "$FLATPAK_USER_DIR/app/com.github.huluti.Coulr/current/active/files/share/doc/SPLASHOS"
# from Debian: one that runs on the system, one in the sandbox, with Perl
flatpak --user info -m com.splashos.Tree | grep -q '^unsandboxed=true'
"$FLATPAK_USER_DIR/app/com.splashos.Tree/current/active/files/commands/tree" "$top/tools" | grep -q setup.sh
flatpak --user install -y --noninteractive flathub org.freedesktop.Platform//26.08
flatpak --user run com.splashos.Exiftool -ver
flatpak --user run --filesystem="$top" com.splashos.Exiftool "$top/packages/com.splashos.Rust/64.png" | grep -q 'Image Width.*64'
# an app of Flathub's, untouched, through us
flatpak --user install -y --noninteractive --no-deps splashos org.gnome.Quadrapassel

# the second time there is nothing to do
sync
test ! -e "$T/out/summary.idx"
# a package that goes away takes its files along
rm -r "$USRPKG_PACKAGES/com.example.Hello"; sync
grep -q objects/ "$T/work/delete.txt"
cp -r "$T/out/." "$T/www/"; (cd "$T/www" && xargs -a "$T/work/delete.txt" rm -f)
flatpak --user update -y --noninteractive --no-deps
if flatpak --user remote-info splashos com.example.Hello; then echo "still there"; exit 1; fi
echo "the trial went well"
