#!/usr/bin/env python3
"""Makes https://usrpkg.splashos.com: Flathub with SplashOS's own packages on top.

The server only keeps what Flathub does not have. Its package list is Flathub's
list with our entries merged in, signed with our key; a file it misses is
redirected to Flathub by the web server.

  usrpkg.py sync  --out DIR --state DIR [--key FPR] [--only-list]
      builds what is new, merges, and leaves in DIR what must be uploaded
  usrpkg.py check
      reads every package description and says what is wrong with it
"""
import argparse, base64, copy, gzip, hashlib, json, os, re, shutil, struct, subprocess, sys, time, urllib.error, urllib.request, zlib
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml
from gi.repository import GLib

import debian

TOP = Path(__file__).resolve().parent.parent
FLATHUB = os.environ.get("USRPKG_FLATHUB", "https://dl.flathub.org/repo")
FLATHUB_REPO = "https://dl.flathub.org/repo/flathub.flatpakrepo"
FLATHUB_GIT = os.environ.get("USRPKG_GIT", "https://github.com/flathub")
API = "https://flathub.org/api/v2"
RATINGS = "https://odrs.gnome.org/1.0/reviews/api/ratings"
URL = os.environ.get("USRPKG_URL", "https://usrpkg.splashos.com")
ARCH = "x86_64"

INDEX = "(a{s(ayaaya{sv})}a{sv})"
SUMMARY = "(a(s(taya{sv}))a{sv})"
ENTRY = "(s(taya{sv}))"
COMMIT = "(a{sv}aya(say)sstayay)"
DIRTREE = "(a(say)a(sayay))"
# built from what is here, so nothing of Flathub's is below it
OURS = ("own", "tools", "debian")
COMMAND = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]*")
CATEGORIES = ("Utility", "Network", "System", "Development", "Office", "AudioVideo", "Graphics")
ID = re.compile(r"[A-Za-z_][\w-]*(\.[A-Za-z_][\w-]*){2,}")


class Wrong(Exception):
    pass


def say(*a):
    print("::", *a, flush=True)


def run(*cmd, **kw):
    cmd = [str(c) for c in cmd]
    print("$", " ".join(c if len(c) < 120 else c[:117] + "..." for c in cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def fetch(url, tries=4):
    for n in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "usrpkg"}), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429 or n == tries - 1:
                raise
        except OSError:
            if n == tries - 1:
                raise
        time.sleep(3 * 2**n)


def variant(kind, data):
    return GLib.Variant.new_from_bytes(GLib.VariantType(kind), GLib.Bytes.new(data), False)


def raw(v):
    return v.get_data_as_bytes().get_data()


def text(v):
    return v.get_child_value(0).get_string()


def children(v):
    return [v.get_child_value(i) for i in range(v.n_children())]


def big(n):
    """OSTree keeps some numbers the other way round."""
    return struct.unpack("<Q", struct.pack(">Q", n))[0]


# ---- package descriptions --------------------------------------------------

def package(d):
    """One folder of packages/, checked."""
    f = d / "package.yml"
    if not f.is_file():
        raise Wrong(f"{d.name}: package.yml is missing")
    p = yaml.safe_load(f.read_text()) or {}
    p["id"], p["dir"] = d.name, d
    if not ID.fullmatch(d.name):
        raise Wrong(f"{d.name}: the folder must be named after the app id")
    allowed = {
        "own": {"manifest", "branch"},
        "patch": {"note", "patches", "branch", "manifest"},
        "tweak": {"note", "overlay", "remove", "permissions", "branch"},
        "tools": {"name", "summary", "description", "extension", "commands", "keywords", "license", "url", "color", "branch"},
        "debian": {"name", "summary", "description", "packages", "commands", "system", "environment", "arguments", "remove", "replace", "permissions",
                   "category", "symbol", "keywords", "license", "url", "color", "branch"},
    }
    kind = p.get("kind")
    if kind not in allowed:
        raise Wrong(f"{d.name}: kind must be own, patch, tweak, tools or debian")
    odd = set(p) - allowed[kind] - {"kind", "id", "dir"}
    if odd:
        raise Wrong(f"{d.name}: a {kind} package has no {', '.join(sorted(odd))}")
    p.setdefault("branch", "stable")
    if kind == "own":
        p.setdefault("manifest", f"{d.name}.yml")
        if not (d / p["manifest"]).is_file():
            raise Wrong(f"{d.name}: {p['manifest']} is missing")
    elif kind == "tools":
        for k in ("name", "summary", "description", "commands", "license"):
            if not p.get(k):
                raise Wrong(f"{d.name}: {k} is missing")
        for c in p["commands"]:
            if not COMMAND.fullmatch(str(c)):
                raise Wrong(f"{d.name}: {c!r} cannot be a command")
        for size in (64, 128):
            if not (d / f"{size}.png").is_file():
                raise Wrong(f"{d.name}: {size}.png is missing")
        toolfiles(p)
    elif kind == "debian":
        for k in ("name", "summary", "description", "packages", "commands", "license"):
            if not p.get(k):
                raise Wrong(f"{d.name}: {k} is missing")
        for c in debian.commands(p):
            if not COMMAND.fullmatch(c):
                raise Wrong(f"{d.name}: {c!r} cannot be a command")
        if odd := set(p.get("arguments") or {}) - set(debian.commands(p)):
            raise Wrong(f"{d.name}: arguments for {', '.join(map(str, odd))}, which is not a command")
        if p.get("category", "Utility") not in CATEGORIES:
            raise Wrong(f"{d.name}: category must be one of {', '.join(CATEGORIES)}")
        if p.get("system") and p.get("permissions"):
            raise Wrong(f"{d.name}: with system it has no sandbox, so no permissions")
        debianfiles(p)
    else:
        if not str(p.get("note") or "").strip():
            raise Wrong(f"{d.name}: say in note what is different from Flathub's; the Store shows it")
    if kind == "patch":
        p["patches"] = sorted((d / "patches").glob("*.patch"))
        if not p["patches"]:
            raise Wrong(f"{d.name}: patches/ has no .patch files")
    if kind == "tweak":
        p["overlay"] = d / "overlay"
        for r in p.get("remove") or []:
            clean(r)
        perms(p.get("permissions") or {}, "[Application]\nname=x\n")
        if not (p["overlay"].is_dir() or p.get("remove") or p.get("permissions")):
            raise Wrong(f"{d.name}: nothing is changed: give overlay/, remove or permissions")
    return p


def packages(top=None):
    top = top or Path(os.environ.get("USRPKG_PACKAGES", TOP / "packages"))
    found, wrong = [], []
    for d in sorted(x for x in top.iterdir() if x.is_dir()):
        try:
            found.append(package(d))
        except (Wrong, yaml.YAMLError) as e:
            wrong.append(str(e))
    if wrong:
        raise Wrong("\n".join(wrong))
    return found


def clean(path):
    parts = Path(path).parts
    if not parts or path.startswith("/") or ".." in parts:
        raise Wrong(f"remove: {path!r} must be a path inside the app")
    return parts


def fingerprint(d):
    """Changes when any file of the package does."""
    h = hashlib.sha256()
    for f in sorted(x for x in d.rglob("*") if x.is_symlink() or x.is_file()):
        h.update(f"{f.relative_to(d)}\0{f.stat().st_mode & 0o111 if f.exists() else 0}\0".encode())
        h.update(os.readlink(f).encode() if f.is_symlink() else f.read_bytes())
    return h.hexdigest()


PERMS = {"shared": "shared", "sockets": "sockets", "devices": "devices", "features": "features", "filesystems": "filesystems"}


def perms(changes, metadata):
    """Flatpak's metadata with permissions added (`network`) or taken (`!network`)."""
    kf = GLib.KeyFile()
    kf.load_from_data(metadata, len(metadata.encode()), GLib.KeyFileFlags.KEEP_COMMENTS)
    for group, values in changes.items():
        if group in ("talk", "own"):
            for name in values or []:
                gone = name.startswith("!")
                kf.set_string("Session Bus Policy", name.lstrip("!"), "none" if gone else group)
        elif group == "environment":
            for k, v in (values or {}).items():
                kf.set_string("Environment", k, str(v))
        elif group in PERMS:
            try:
                now = [x for x in kf.get_string("Context", group).split(";") if x]
            except GLib.Error:
                now = []
            for v in values or []:
                bare = v.lstrip("!")
                now = [x for x in now if x.lstrip("!").split(":")[0] != bare.split(":")[0]]
                if not v.startswith("!"):
                    now.append(v)
            kf.set_string("Context", group, "".join(x + ";" for x in now))
        else:
            raise Wrong(f"permissions: {group!r} is not known; use {', '.join([*PERMS, 'talk', 'own', 'environment'])}")
    return kf.to_data()[0]


# ---- Flathub ---------------------------------------------------------------

class Upstream:
    def __init__(self):
        index = variant(INDEX, fetch(f"{FLATHUB}/summary.idx"))
        digest = bytes(index.unpack()[0][ARCH][0]).hex()
        data = gzip.decompress(fetch(f"{FLATHUB}/summaries/{digest}.gz"))
        if hashlib.sha256(data).hexdigest() != digest:
            raise Wrong("Flathub's package list is damaged")
        self.digest = digest
        self.entries = {text(e): e for e in children(variant(SUMMARY, data).get_child_value(0))}
        say(f"Flathub has {len(self.entries)} packages")

    def commit(self, ref):
        e = self.entries.get(ref)
        return bytes(e.get_child_value(1).get_child_value(1).unpack()).hex() if e else None


def objpath(checksum, kind):
    return f"objects/{checksum[:2]}/{checksum[2:]}.{kind}"


class Repo:
    """A local OSTree repository, with only as much of Flathub in it as needed."""

    def __init__(self, path):
        self.path = Path(path)
        shutil.rmtree(self.path, ignore_errors=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        run("ostree", "init", "--mode=archive-z2", f"--repo={self.path}")

    def objects(self):
        return {str(f.relative_to(self.path)) for f in (self.path / "objects").rglob("*") if f.is_file()}

    def meta(self, checksum, kind):
        """A commit, dirtree or dirmeta of Flathub's, checked by its name."""
        f = self.path / objpath(checksum, kind)
        if not f.exists():
            data = fetch(f"{FLATHUB}/{objpath(checksum, kind)}")
            if hashlib.sha256(data).hexdigest() != checksum:
                raise Wrong(f"{checksum}.{kind} is damaged")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
        return f.read_bytes()

    def tree(self, checksum):
        """All folders below a dirtree; the files stay at Flathub."""
        files, dirs = children(variant(DIRTREE, self.meta(checksum, "dirtree")))
        for d in children(dirs):
            _, tree, meta = d.unpack()
            self.meta(bytes(meta).hex(), "dirmeta")
            self.tree(bytes(tree).hex())
        return {text(f): bytes(f.get_child_value(1).unpack()).hex() for f in children(files)}

    def put(self, data, kind):
        checksum = hashlib.sha256(data).hexdigest()
        f = self.path / objpath(checksum, kind)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return checksum

    def add(self, folder):
        """Puts the files of a folder in; gives the dirtree."""
        run("ostree", "commit", f"--repo={self.path}", "--branch=overlay", "--subject=overlay", f"--tree=dir={folder}",
            "--owner-uid=0", "--owner-gid=0", "--no-xattrs", "--canonical-permissions")
        c = (self.path / "refs/heads/overlay").read_text().strip()
        tree = bytes(variant(COMMIT, self.meta(c, "commit")).get_child_value(6).unpack()).hex()
        (self.path / "refs/heads/overlay").unlink()
        (self.path / objpath(c, "commit")).unlink()
        return tree

    def over(self, below, above, remove=()):
        """One dirtree on another, without the paths in remove."""
        files, dirs = {}, {}
        for tree in (below, above):
            if not tree:
                continue
            f, d = variant(DIRTREE, self.meta(tree, "dirtree")).unpack()
            for name, c in f:
                files[name] = bytes(c)
                dirs.pop(name, None)
            for name, t, m in d:
                files.pop(name, None)
                if tree == above and name in dirs:
                    t, m = bytes.fromhex(self.over(dirs[name][0].hex(), bytes(t).hex())), dirs[name][1]
                dirs[name] = (bytes(t), bytes(m))
        for path in remove:
            name, rest = path[0], path[1:]
            if rest and name in dirs:
                dirs[name] = (bytes.fromhex(self.over(dirs[name][0].hex(), None, [rest])), dirs[name][1])
            elif rest or files.pop(name, None) is None and dirs.pop(name, None) is None:
                raise Wrong(f"remove: there is no {'/'.join(path)}")
        return self.put(raw(GLib.Variant(DIRTREE, (sorted(files.items(), key=lambda x: x[0].encode()),
                                                   [(n, *x) for n, x in sorted(dirs.items(), key=lambda x: x[0].encode())]))), "dirtree")

    def commit(self, meta, subject, root, rootmeta, key):
        """A signed commit; gives its name and size."""
        data = raw(GLib.Variant(COMMIT, (meta, b"", [], subject, "", big(int(time.time())), bytes.fromhex(root), bytes.fromhex(rootmeta))))
        checksum = self.put(data, "commit")
        (self.path / objpath(checksum, "commitmeta")).write_bytes(signature(data, key))
        return checksum, len(data)

    def file(self, checksum):
        """The contents of a file object of Flathub's."""
        data = fetch(f"{FLATHUB}/{objpath(checksum, 'filez')}")
        size = struct.unpack(">I", data[:4])[0]
        return zlib.decompress(data[8 + size:], -15)


# ---- building --------------------------------------------------------------

def sign_args(key):
    return [f"--gpg-sign={key}"] + ([f"--gpg-homedir={os.environ['GNUPGHOME']}"] if os.environ.get("GNUPGHOME") else [])


def builder(p, manifest, work, key):
    repo = Repo(work / "repo")
    run("flatpak", "remote-add", "--user", "--if-not-exists", "flathub", FLATHUB_REPO)
    run("flatpak-builder", "--user", "--install-deps-from=flathub", "--force-clean", "--disable-rofiles-fuse",
        f"--repo={repo.path}", f"--default-branch={p['branch']}", f"--state-dir={work / 'state'}", *sign_args(key),
        work / "app", manifest.name, cwd=manifest.parent)
    return repo, set()


def own(p, up, work, key):
    src = work / "src"
    shutil.copytree(p["dir"], src, symlinks=True)
    return builder(p, src / p["manifest"], work, key)


# Compilers and other tools for the terminal. They are in the freedesktop SDK
# and its extensions, which come from Flathub; the package only names them.
# Every installed extension is in /usr/lib/sdk, whichever package brought it:
# make from one finds cargo from the other.
SDK = "26.08"
EXTENSIONS = ("rust-stable", "golang", "node26", "openjdk25", "llvm23")


# What every command is started by. It adds the libraries of
# com.splashos.Headers and the programs from cargo, npm and go.
#
# What is built must also start outside, on SplashOS itself. So the linker
# writes in each program where to look (LD_RUN_PATH): in the libraries of
# headers, and in `runtime`, links to those of the SDK in Flatpak's folder on
# the disk. Not the C library and the graphics drivers: those are the system's.
STARTER = """#!/bin/sh
export PATH="${PATH#/app/bin:}:$HOME/.local/bin:$HOME/.cargo/bin:$HOME/go/bin"
top="$HOME/.local/share/headers"
lib="$top/usr/lib/x86_64-linux-gnu"

from='' is=''
while IFS= read -r line; do
    case "$line" in runtime-path=*) from="${line#*=}"; break ;; esac
done < /.flatpak-info
[ -f "$top/runtime/.from" ] && read -r is < "$top/runtime/.from"
if [ "$is" != "$from" ]; then
    new="$top/.runtime.$$"
    mkdir -p "$new" && (
        cd /usr/lib/x86_64-linux-gnu || exit
        # "active" is still right after an update
        base="${from%/files}"; base="${base%/*}/active/files/lib/x86_64-linux-gnu"
        for f in *.so.* pulseaudio/*.so; do
            case "$f" in
                ld-linux*|libc.so*|libm.so*|libmvec.so*|libpthread.so*|libdl.so*|librt.so*|libutil.so*|libresolv.so*|libanl.so*|libnss_*|libnsl.so*|libthread_db.so*|libBrokenLocale.so*|libc_malloc*) ;;
                libGL*|libEGL*|libOpenGL*|libgbm*|libdrm*) ;;
                *) echo "$base/$f" ;;
            esac
        done | xargs -d '\\n' ln -s -t "$new"
    ) 2>/dev/null
    echo "$from" > "$new/.from"
    rm -rf "$top/runtime"
    mv -T "$new" "$top/runtime" 2>/dev/null || rm -rf "$new"
fi

export LD_RUN_PATH="${LD_RUN_PATH:+$LD_RUN_PATH:}$lib:$top/runtime"
# the linker of Rust does not know that
export CARGO_BUILD_RUSTFLAGS="${CARGO_BUILD_RUSTFLAGS:+$CARGO_BUILD_RUSTFLAGS }-Clink-arg=-Wl,--disable-new-dtags,-rpath,$lib:$top/runtime"
if [ -d "$top/usr" ]; then
    in="$top/usr/include:$top/usr/include/x86_64-linux-gnu"
    export C_INCLUDE_PATH="${C_INCLUDE_PATH:+$C_INCLUDE_PATH:}$in"
    export CPLUS_INCLUDE_PATH="${CPLUS_INCLUDE_PATH:+$CPLUS_INCLUDE_PATH:}$in"
    export LIBRARY_PATH="${LIBRARY_PATH:+$LIBRARY_PATH:}$lib"
    export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:+$LD_LIBRARY_PATH:}$lib"
    export PKG_CONFIG_PATH="${PKG_CONFIG_PATH:+$PKG_CONFIG_PATH:}$lib/pkgconfig:$top/usr/share/pkgconfig"
    export CMAKE_PREFIX_PATH="${CMAKE_PREFIX_PATH:+$CMAKE_PREFIX_PATH:}$top/usr"
    export ACLOCAL_PATH="${ACLOCAL_PATH:+$ACLOCAL_PATH:}$top/usr/share/aclocal"
fi
exec "${0##*/}" "$@"
"""


def component(p, commands):
    """The entry in the catalogue of a package for the terminal."""
    c = ET.Element("component", type="console-application")

    def add(tag, text=None, to=c, **a):
        e = ET.SubElement(to, tag, {k.rstrip("_"): v for k, v in a.items()})
        e.text = text
        return e
    add("id", p["id"])
    add("name", p["name"])
    add("summary", p["summary"])
    text = add("description")
    for part in str(p["description"]).strip().split("\n\n"):
        add("p", " ".join(part.split()), text)
    add("name", "SplashOS", add("developer", id="com.splashos"))
    add("metadata_license", "CC0-1.0")
    add("project_license", p["license"])
    if p.get("url"):
        add("url", p["url"], type="homepage")
    for size in ("64", "128"):
        add("icon", f"{p['id']}.png", type="cached", width=size, height=size)
    kinds = add("categories")
    add("category", p.get("category", "Development" if p["kind"] == "tools" else "Utility"), kinds)
    add("category", "ConsoleOnly", kinds)
    words = add("keywords")
    for w in ["terminal", "command line", *(p.get("keywords") or [])]:
        add("keyword", w, words)
    has = add("provides")
    for x in commands:
        add("binary", x, has)
    if p.get("color"):
        for scheme, color in zip(("light", "dark"), p["color"]):
            add("color", color, c.find("branding") if c.find("branding") is not None else add("branding"), type="primary", scheme_preference=scheme)
    add("content_rating", type="oars-1.1")
    root = ET.Element("components", version="0.8")
    root.append(c)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def toolfiles(p):
    """metadata, catalogue entry and the files of a `tools` package."""
    ext = p.get("extension")
    if ext and ext not in EXTENSIONS:
        raise Wrong(f"{p['id']}: extension must be one of {', '.join(EXTENSIONS)}")
    runtime = f"org.freedesktop.Sdk/{ARCH}/{SDK}"
    path = ":".join(["/app/bin", "/usr/bin", *(f"/usr/lib/sdk/{e}/bin" for e in EXTENSIONS)])
    metadata = f"""[Application]
name={p['id']}
runtime={runtime}
sdk={runtime}
command=bash

[Context]
shared=network;ipc;
sockets=x11;wayland;fallback-x11;pulseaudio;ssh-auth;gpg-agent;
devices=all;
features=devel;multiarch;
filesystems=host;/tmp;

[Environment]
PATH={path}
GIT_EDITOR=nano
JAVA_HOME=/usr/lib/sdk/openjdk25
npm_config_globalconfig=/app/etc/npmrc

[X-SplashOS]
commands={"".join(f"{c};" for c in p["commands"])}
"""
    if ext:
        metadata += f"\n[Extension org.freedesktop.Sdk.Extension.{ext}]\ndirectory=sdk/{ext}\nversion={SDK}\n"
    return metadata, component(p, p["commands"])


DEBIAN_RUNTIME = "26.08"


def debianfiles(p):
    """metadata and catalogue entry of a `debian` package."""
    names = list(debian.commands(p))
    runtime = f"org.freedesktop.Platform/{ARCH}/{DEBIAN_RUNTIME}"
    system = p.get("system")
    metadata = f"""[Application]
name={p['id']}
runtime={runtime}
sdk=org.freedesktop.Sdk/{ARCH}/{DEBIAN_RUNTIME}
command={names[0]}

[Context]
shared=network;
sockets=ssh-auth;
filesystems=host;/tmp;

[Environment]
PATH=/app/commands:/app/bin:/usr/bin
TERMINFO_DIRS=/usr/share/terminfo:/run/host/usr/share/terminfo

[X-SplashOS]
commands={"".join(f"{c};" for c in names)}
"""
    if system:
        # this permission is that of running anything: flatpak and the Store
        # say so, and the commands trigger does not go without it
        metadata += "unsandboxed=true\n\n[Session Bus Policy]\norg.freedesktop.Flatpak=talk\n"
    elif p.get("permissions"):
        metadata = perms(p["permissions"], metadata)
    return metadata, component(p, names)


ICON = """<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{0}"/><stop offset="1" stop-color="{1}"/></linearGradient></defs>
  <rect x="8" y="10" width="112" height="112" rx="26" opacity=".18"/>
  <rect x="8" y="8" width="112" height="112" rx="26" fill="url(#g)"/>
  <rect x="8.75" y="8.75" width="110.5" height="110.5" rx="25.25" fill="none" stroke="#fff" stroke-opacity=".22" stroke-width="1.5"/>
  <text x="64" y="70" text-anchor="middle" font-family="Cantarell, DejaVu Sans" font-weight="800" font-size="{2}" fill="#fff">{3}</text>
  <path d="M42 86l8 7-8 7M58 100h26" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" opacity=".85"/>
</svg>"""


def icon(p, folder):
    """A tile with the command on it. The first color of the package, darker below."""
    word = str(p.get("symbol") or next(iter(debian.commands(p))))
    top = (p.get("color") or ["#5e6c84"])[-1]
    low = "#" + "".join(f"{int(int(top[i:i + 2], 16) * .62):02x}" for i in (1, 3, 5))
    svg = ICON.format(top, low, min(40, int(150 / max(3, len(word)))), word)
    for size in (64, 128):
        subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), "-o", folder / f"{size}.png"], input=svg.encode(), check=True)


def fromdebian(p, up, work, key):
    metadata, xml = debianfiles(p)
    app, repo = work / "app", Repo(work / "repo")
    files = app / "files"
    try:
        used = debian.assemble(p, files, work.parent / "debs", work)
    except debian.Stop as e:
        raise Wrong(str(e))
    say(f"{p['id']}: libraries from {', '.join(used) or 'nowhere'}")
    if (p["dir"] / "files").is_dir():
        shutil.copytree(p["dir"] / "files", files, dirs_exist_ok=True)
    icon(p, work)
    export(p, metadata, xml, app, repo, work, key)
    return repo, set()


def export(p, metadata, xml, app, repo, icons, key):
    """The catalogue entry with its icons, and the lot into the repository."""
    info = app / "files/share/app-info"
    (info / "xmls").mkdir(parents=True)
    (info / f"xmls/{p['id']}.xml.gz").write_bytes(gzip.compress(xml, mtime=0))
    for size in (64, 128):
        (info / f"icons/flatpak/{size}x{size}").mkdir(parents=True)
        shutil.copy(icons / f"{size}.png", info / f"icons/flatpak/{size}x{size}/{p['id']}.png")
    (app / "export").mkdir()
    (app / "metadata").write_text(metadata)
    run("flatpak", "build-export", "--disable-sandbox", f"--arch={ARCH}", *sign_args(key), repo.path, app, p["branch"])


def tools(p, up, work, key):
    metadata, xml = toolfiles(p)
    app, repo = work / "app", Repo(work / "repo")
    (app / "files").mkdir(parents=True)
    (app / "files/etc").mkdir()
    # npm install -g must not write to the app
    (app / "files/etc/npmrc").write_text("prefix=${HOME}/.local\n")
    if p.get("extension"):
        (app / "files/sdk" / p["extension"]).mkdir(parents=True)
    if (p["dir"] / "files").is_dir():
        shutil.copytree(p["dir"] / "files", app / "files", dirs_exist_ok=True)
    (app / "files/bin").mkdir(exist_ok=True)
    starter = app / "files/bin/.start"
    starter.write_text(STARTER)
    starter.chmod(0o755)
    for c in ["bash", *p["commands"]]:
        if not (app / "files/bin" / c).exists():
            (app / "files/bin" / c).symlink_to(".start")
    export(p, metadata, xml, app, repo, p["dir"], key)
    return repo, set()


def source(p):
    """What a package is made from: another answer means building it again."""
    f = fingerprint(p["dir"])
    if p["kind"] == "tools":
        f += hashlib.sha256(b"".join(x if isinstance(x, bytes) else x.encode() for x in (*toolfiles(p), STARTER))).hexdigest()
    if p["kind"] == "debian":
        try:
            made = [*debianfiles(p), ICON, debian.versions(p["packages"]), (TOP / "tools/debian.py").read_text()]
        except debian.Stop as e:
            raise Wrong(f"{p['id']}: {e}")
        f += hashlib.sha256(b"".join(x if isinstance(x, bytes) else x.encode() for x in made)).hexdigest()
    return f


def patch(p, up, work, key):
    src = work / "src"
    run("git", "clone", "-q", "--depth=1", "--recurse-submodules", "--shallow-submodules", f"{FLATHUB_GIT}/{p['id']}", src)
    for f in p["patches"]:
        run("git", "-C", src, "apply", "--index", "--verbose", f.resolve())
    names = [p["manifest"]] if p.get("manifest") else [f"{p['id']}.{x}" for x in ("yml", "yaml", "json")]
    manifest = next((src / n for n in names if (src / n).is_file()), None)
    if not manifest:
        raise Wrong(f"{p['id']}: Flathub's repository has no {' or '.join(names)}")
    return builder(p, manifest, work, key)


def tweak(p, up, work, key):
    """Flathub's build with a few files changed: the rest stays at Flathub."""
    ref = f"app/{p['id']}/{ARCH}/{p['branch']}"
    checksum = up.commit(ref)
    repo = Repo(work / "repo")
    head = variant(COMMIT, repo.meta(checksum, "commit"))
    meta = {text(k): k.get_child_value(1).get_variant() for k in children(head.get_child_value(0))}
    root = bytes(head.get_child_value(6).unpack()).hex()
    rootmeta = bytes(head.get_child_value(7).unpack()).hex()
    repo.meta(rootmeta, "dirmeta")
    repo.tree(root)
    theirs = repo.objects()

    over = work / "over"
    if p["overlay"].is_dir():
        shutil.copytree(p["overlay"], over, symlinks=True)
    over.mkdir(exist_ok=True)
    metadata = perms(p.get("permissions") or {}, meta["xa.metadata"].get_string())
    (over / "metadata").write_text(metadata)
    # what the desktop sees of an app is a copy, in export/
    for sub in ("applications", "icons", "metainfo", "mime", "dbus-1"):
        if (over / "files/share" / sub).is_dir():
            shutil.copytree(over / "files/share" / sub, over / "export/share" / sub, symlinks=True, dirs_exist_ok=True)
    root = repo.over(root, repo.add(over), [clean(r) for r in p.get("remove") or []])

    meta["xa.metadata"] = GLib.Variant("s", metadata)
    keep = ("xa.metadata", "xa.ref", "xa.installed-size", "xa.download-size", "ostree.ref-binding", "appdata-content-rating")
    meta = {k: meta[k] for k in keep if k in meta}
    checksum, size = repo.commit(meta, f"Flathub's {checksum[:12]}, changed by SplashOS", root, rootmeta, key)
    sizes = [meta[k].get_uint64() if k in meta else 0 for k in ("xa.installed-size", "xa.download-size")]
    repo.entry = GLib.Variant(ENTRY, (ref, (size, bytes.fromhex(checksum), {"xa.data": GLib.Variant("(tts)", (*sizes, metadata))})))
    return repo, theirs


def entries(repo):
    """What flatpak itself says about the packages in a repository."""
    idx = variant(INDEX, (repo.path / "summary.idx").read_bytes())
    digest = bytes(idx.unpack()[0][ARCH][0]).hex()
    s = variant(SUMMARY, gzip.decompress((repo.path / f"summaries/{digest}.gz").read_bytes()))
    return [e for e in children(s.get_child_value(0)) if text(e).startswith(("app/", "runtime/"))]


def build(p, up, state, out, work, key):
    say(f"building {p['id']} ({p['kind']})")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    repo, theirs = {"own": own, "patch": patch, "tweak": tweak, "tools": tools, "debian": fromdebian}[p["kind"]](p, up, work, key)
    home = state / p["id"]
    before = json.loads((home / "entry.json").read_text()) if (home / "entry.json").is_file() else None
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    if p["kind"] == "tweak":
        found = [repo.entry]
    else:
        # a delta is a second copy on the server: for a few large files it does
        # not help enough
        few = p["kind"] == "debian" and len(repo.objects()) < 500
        run("flatpak", "build-update-repo", *([] if few else ["--generate-static-deltas"]), *sign_args(key), repo.path)
        found = entries(repo)
        icons = work / "appstream"
        run("ostree", f"--repo={repo.path}", "checkout", "--user-mode", f"appstream2/{ARCH}", icons)
        if (icons / "icons").is_dir():
            shutil.copytree(icons / "icons", home / "icons")
        if p["kind"] in OURS:
            shutil.copy(icons / "appstream.xml", home / "appstream.xml")
        # flatpak's own catalogue is not the one that is served
        for branch in (f"appstream2/{ARCH}", f"appstream/{ARCH}"):
            run("ostree", f"--repo={repo.path}", "refs", "--delete", branch)
        run("ostree", f"--repo={repo.path}", "prune", "--refs-only", "--depth=0")
    files = sorted((repo.objects() - theirs) | {str(f.relative_to(repo.path)) for d in ("deltas", "delta-indexes") if (repo.path / d).is_dir()
                                                for f in (repo.path / d).rglob("*") if f.is_file()})
    for f in files:
        (out / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo.path / f, out / f)
    size = sum((out / f).stat().st_size for f in files)
    json.dump({
        "kind": p["kind"],
        "note": " ".join(str(p.get("note") or "").split()),
        "source": source(p),
        "upstream": up.commit(f"app/{p['id']}/{ARCH}/{p['branch']}"),
        "entries": [base64.b64encode(raw(e)).decode() for e in found],
        "files": files,
        # the build before stays for whoever is downloading it just now
        "previous": before["files"] if before else [],
    }, open(home / "entry.json", "w"), indent=1)
    say(f"{p['id']}: {len(files)} files, {size / 1e6:.1f} MB")


# ---- merging ---------------------------------------------------------------

def custom(component, values):
    c = component.find("custom")
    if c is None:
        c = ET.SubElement(component, "custom")
    for k, v in values.items():
        ET.SubElement(c, "value", key=k).text = v


def catalogue(theirs, state, ours):
    """Flathub's app catalogue with ours in it."""
    root = ET.fromstring(theirs)
    root.set("origin", "splashos")
    at = {}
    for c in root.findall("component"):
        at.setdefault(c.findtext("id").removesuffix(".desktop"), []).append(c)
    for app, e in ours.items():
        if e["kind"] in OURS:
            for c in at.get(app, []):
                root.remove(c)
            for c in ET.parse(state / app / "appstream.xml").getroot().findall("component"):
                custom(c, {"splashos::kind": "own"})
                root.append(c)
        else:
            for c in at.get(app, []):
                custom(c, {"splashos::kind": e["kind"], "splashos::note": e["note"]})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def appstream(up, state, ours, out, work, key):
    """Commits the merged catalogue. Icons of Flathub's stay at Flathub."""
    ref = f"appstream2/{ARCH}"
    checksum = up.commit(ref)
    repo = Repo(work / "appstream-repo")
    head = variant(COMMIT, repo.meta(checksum, "commit"))
    root, rootmeta = (bytes(head.get_child_value(i).unpack()).hex() for i in (6, 7))
    repo.meta(rootmeta, "dirmeta")
    files = repo.tree(root)
    theirs = repo.objects()
    over = work / "appstream-over"
    shutil.rmtree(over, ignore_errors=True)
    over.mkdir(parents=True)
    (over / "appstream.xml").write_bytes(catalogue(repo.file(files["appstream.xml"]), state, ours))
    for app in ours:
        if (state / app / "icons").is_dir():
            shutil.copytree(state / app / "icons", over / "icons", dirs_exist_ok=True)
    meta = {"ostree.ref-binding": GLib.Variant("as", [ref])}
    new, size = repo.commit(meta, "Update appstream", repo.over(root, repo.add(over)), rootmeta, key)
    mine = sorted(repo.objects() - theirs)
    for f in mine:
        (out / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo.path / f, out / f)
    return GLib.Variant(ENTRY, (ref, (size, bytes.fromhex(new), {}))), mine


def merged(up, ours):
    """Every package once; ours wins, with all that belongs to it."""
    every = {r: e for r, e in up.entries.items() if r.startswith(("app/", "runtime/"))}
    for e in ours.values():
        for b in e["entries"]:
            v = variant(ENTRY, base64.b64decode(b))
            every[text(v)] = v
    return every


def signature(data, key):
    r = subprocess.run(["gpg", "--batch", "--detach-sign", "--local-user", key], input=data, check=True, capture_output=True)
    return raw(GLib.Variant("a{sv}", {"ostree.gpgsigs": GLib.Variant("aay", [r.stdout])}))


def write_list(every, out, key):
    refs = GLib.VariantBuilder.new(GLib.VariantType("a(s(taya{sv}))"))
    for r in sorted(every, key=lambda r: r.encode()):
        refs.add_value(every[r])
    b = GLib.VariantBuilder.new(GLib.VariantType(SUMMARY))
    b.add_value(refs.end())
    b.add_value(GLib.Variant("a{sv}", {"xa.summary-version": GLib.Variant("u", 1)}))
    data = raw(b.end())
    digest = hashlib.sha256(data).hexdigest()
    (out / "summaries").mkdir(parents=True, exist_ok=True)
    (out / f"summaries/{digest}.gz").write_bytes(gzip.compress(data, 9, mtime=0))
    index = raw(GLib.Variant(INDEX, ({ARCH: (bytes.fromhex(digest), [], {})}, {
        "ostree.summary.mode": GLib.Variant("s", "archive-z2"),
        "ostree.summary.tombstone-commits": GLib.Variant("b", False),
        "ostree.summary.indexed-deltas": GLib.Variant("b", True),
        "ostree.summary.last-modified": GLib.Variant("t", big(int(time.time()))),
        "xa.cache-version": GLib.Variant("u", 2),
        "xa.title": GLib.Variant("s", "SplashOS"),
        "xa.comment": GLib.Variant("s", "Apps for SplashOS: Flathub's, and our own"),
        "xa.homepage": GLib.Variant("s", "https://splashos.com"),
        "xa.default-branch": GLib.Variant("s", "stable"),
    })))
    (out / "summary.idx").write_bytes(index)
    (out / "summary.idx.sig").write_bytes(signature(index, key))
    return f"summaries/{digest}.gz"


# ---- what the Store shows --------------------------------------------------

def storefront(known, old):
    """Charts, stories and ratings in one file, so that the Store asks only us."""
    def ids(path):
        hits = json.loads(fetch(f"{API}/{path}"))["hits"]
        return [i for i in (h.get("app_id") or h["id"].replace("_", ".") for h in hits) if i in known]

    front = {"version": 1, "stories": stories(known), "videos": {a: v for a, v in videos().items() if a in known}}
    for name, get in {
        "trending": lambda: ids("collection/trending?page=1&per_page=50"),
        "popular": lambda: ids("collection/popular?page=1&per_page=50"),
        "new": lambda: ids("collection/recently-added?page=1&per_page=50"),
        "today": lambda: json.loads(fetch(f"{API}/app-picks/app-of-the-day/{time.strftime('%Y-%m-%d', time.gmtime())}"))["app_id"],
        "ratings": lambda: ratings(json.loads(fetch(RATINGS)), known),
    }.items():
        try:
            front[name] = get()
        except (OSError, ValueError, KeyError, TypeError) as e:
            # yesterday's chart is better than none
            say(f"no new {name}: {e}")
            if name in old:
                front[name] = old[name]
    return front


def ratings(all_, known):
    """{app: [average, how many]}"""
    r = {}
    for app, s in all_.items():
        app = app.removesuffix(".desktop")
        n = sum(s.get(f"star{i}", 0) for i in range(1, 6))
        if n and app in known and n > r.get(app, [0, 0])[1]:
            r[app] = [round(sum(i * s.get(f"star{i}", 0) for i in range(1, 6)) / n, 2), n]
    return r


def stories(known):
    found = []
    for f in sorted((TOP / "stories").glob("*.yml")):
        s = yaml.safe_load(f.read_text())
        missing = {"title", "summary", "apps"} - set(s)
        if missing:
            raise Wrong(f"stories/{f.name}: {', '.join(sorted(missing))} is missing")
        s["apps"] = [a for a in s["apps"] if a in known]
        if s["apps"]:
            if "banner" in s:
                s["banner"] = "art/" + art(s["banner"])[0]
            found.append({k: s[k] for k in ("title", "summary", "kicker", "text", "color", "banner", "apps") if k in s})
    return found


def art(name):
    """The name a banner has on the server, which changes with the picture, and its file."""
    f = TOP / "stories/art" / name
    if Path(name).name != name or not f.is_file():
        raise Wrong(f"stories/art/{name} is not there")
    data = f.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise Wrong(f"stories/art/{name} is not a PNG")
    return f"{f.stem}-{hashlib.sha256(data).hexdigest()[:12]}.png", f


def videos():
    """{app: [{url, caption}]}"""
    found = {}
    for app, all_ in (yaml.safe_load((TOP / "videos.yml").read_text()) or {}).items():
        all_ = [{"url": v} if isinstance(v, str) else v for v in all_]
        for v in all_:
            if not re.fullmatch(r"https://[^\s\"'<>]+", v.get("url", "")):
                raise Wrong(f"videos.yml: {app}: {v.get('url')} is no https address")
        found[app] = [{k: v[k] for k in ("url", "caption") if k in v} for v in all_]
    return found


# ---- the whole thing -------------------------------------------------------

def stale(p, up, state):
    f = state / p["id"] / "entry.json"
    if not f.is_file():
        return "new"
    e = json.loads(f.read_text())
    if e["source"] != source(p) or e["kind"] != p["kind"]:
        return "changed here"
    now = up.commit(f"app/{p['id']}/{ARCH}/{p['branch']}")
    if p["kind"] not in OURS and now != e["upstream"]:
        return "changed at Flathub"
    return None


def sync(a):
    out, state, work = Path(a.out).resolve(), Path(a.state).resolve(), Path(a.work).resolve()
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    state.mkdir(parents=True, exist_ok=True)
    every = packages()
    up = Upstream()
    failed = []
    for p in every:
        if p["kind"] not in OURS and not up.commit(f"app/{p['id']}/{ARCH}/{p['branch']}"):
            failed.append(f"{p['id']}: Flathub has no such app")
            continue
        try:
            why = stale(p, up, state)
        except Wrong as e:
            failed.append(str(e))
            continue
        if not why:
            continue
        say(f"{p['id']}: {why}")
        kept = work / "kept"
        shutil.rmtree(kept, ignore_errors=True)
        if (state / p["id"]).is_dir():
            shutil.copytree(state / p["id"], kept)
        try:
            build(p, up, state, out, work / "build", a.key)
        except (Wrong, subprocess.CalledProcessError, OSError, GLib.Error, KeyError) as e:
            # one broken package must not keep the others from their updates
            failed.append(f"{p['id']}: {e}")
            shutil.rmtree(state / p["id"], ignore_errors=True)
            if kept.is_dir():
                shutil.copytree(kept, state / p["id"])

    names = {p["id"] for p in every}
    gone = set()
    for d in [x for x in state.iterdir() if x.is_dir() and x.name not in names]:
        e = json.loads((d / "entry.json").read_text())
        gone |= set(e["files"]) | set(e["previous"])
        shutil.rmtree(d)
    ours = {d.name: json.loads((d / "entry.json").read_text()) for d in sorted(state.iterdir()) if d.is_dir()}

    listing = state / "list.json"
    old = json.loads(listing.read_text()) if listing.is_file() else {}
    want = hashlib.sha256(json.dumps([up.digest, {k: [e["entries"], e["note"], e["kind"]] for k, e in ours.items()}], sort_keys=True).encode()).hexdigest()
    front = storefront({r.split("/")[1] for r in merged(up, ours) if r.startswith("app/")}, old.get("front", {}))
    (out / "store/art").mkdir(parents=True)
    for f in sorted((TOP / "stories/art").glob("*.png")):
        shutil.copy(f, out / "store/art" / art(f.name)[0])
    (out / "store/front.json").write_text(json.dumps(front, ensure_ascii=False, separators=(",", ":")))
    new = dict(old, front=front)
    if old.get("want") != want or a.force:
        entry, mine = appstream(up, state, ours, out, work, a.key)
        full = merged(up, ours)
        full[text(entry)] = entry
        listed = write_list(full, out, a.key)
        # the lists before this one stay for a while: somebody may be reading them
        history = [[*mine, listed], *old.get("history", [])]
        for h in history[4:]:
            gone |= set(h)
        new |= {"want": want, "history": history[:4]}
        say(f"{len(full)} packages, {len(ours)} of them ours")
    else:
        say("the package list is as it was")

    # what the state from before had and nobody needs any more
    before = set(old.get("server", []))
    keep = {f for e in ours.values() for f in e["files"] + e["previous"]} | {f for h in new.get("history", []) for f in h}
    new["server"] = sorted(keep)
    gone = sorted((gone | before) - keep)
    work.mkdir(parents=True, exist_ok=True)
    (work / "delete.txt").write_text("".join(f + "\n" for f in gone))
    listing.write_text(json.dumps(new, ensure_ascii=False))
    static(out, a.key)
    say(f"to upload: {sum(f.stat().st_size for f in out.rglob('*') if f.is_file()) / 1e6:.1f} MB; to delete: {len(gone)} files")
    if failed:
        (work / "failed.txt").write_text("\n".join(failed) + "\n")
        print("\n".join(f"::error::{f}" for f in failed))
    else:
        (work / "failed.txt").unlink(missing_ok=True)


def static(out, key):
    """The files that hardly change: the remote's description and the redirect rule."""
    ours = subprocess.run(["gpg", "--batch", "--export", key], check=True, capture_output=True).stdout
    theirs = base64.b64decode(re.search(r"GPGKey=(\S+)", (TOP / "tools/flathub.flatpakrepo").read_text())[1])
    if not ours:
        raise Wrong("the signing key is not here")
    # both keys: Flathub's builds keep Flathub's signature
    (out / "splashos.flatpakrepo").write_text(
        "[Flatpak Repo]\nTitle=SplashOS\n" f"Url={URL}/\n" "Homepage=https://splashos.com/\nComment=Apps for SplashOS\n"
        "Description=Everything on Flathub, and SplashOS's own packages\nDefaultBranch=stable\n"
        f"GPGKey={base64.b64encode(ours + theirs).decode()}\n")
    (out / "config").write_text("[core]\nrepo_version=1\nmode=archive-z2\nindexed-deltas=true\n")
    shutil.copy(TOP / "tools/htaccess", out / ".htaccess")
    shutil.copy(TOP / "tools/index.html", out / "index.html")


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync")
    s.add_argument("--out", required=True)
    s.add_argument("--state", required=True)
    s.add_argument("--work", default="work")
    s.add_argument("--key", required=True)
    s.add_argument("--force", action="store_true")
    sub.add_parser("check")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "check":
            for p in packages():
                print(p["id"], p["kind"])
            for f in (TOP / "stories").glob("*.yml"):
                s = yaml.safe_load(f.read_text())
                if "banner" in s:
                    art(s["banner"])
            videos()
        else:
            sync(a)
    except Wrong as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
