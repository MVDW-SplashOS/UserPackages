"""Terminal programs from Debian's stable release as Flatpaks (`kind: debian`).

A program is taken out of its Debian package together with every library it is
linked to, except the C library. Where to look for them is written into each
file relative to itself (patchelf, $ORIGIN), so it starts anywhere: in the
sandbox, and also on the system itself (`system: true`).

In the sandbox the files are below /app and not /usr. Both are four letters:
a path that is in the package is changed in place, in programs too.
"""
import importlib.machinery, importlib.util, io, lzma, os, re, shutil, struct, subprocess, sys, tarfile
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent
TRIPLE = "x86_64-linux-gnu"


def load(path):
    """The code of `headers`: it knows Debian's lists, signatures and versions."""
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader = importlib.machinery.SourceFileLoader("headers", str(path))
        m = importlib.util.module_from_spec(importlib.util.spec_from_loader("headers", loader))
        loader.exec_module(m)
        return m
    finally:
        sys.dont_write_bytecode = before


headers = load(TOP / "packages/com.splashos.Headers/files/bin/headers")
Stop = headers.Stop

# the system's own, always: one process can only have one C library
GLIBC = re.compile(r"(ld-linux.*|lib(c|m|mvec|pthread|dl|rt|util|resolv|anl|nss_.*|BrokenLocale|thread_db))\.so.*")
# never followed when looking for libraries
SKIP = re.compile(r"(libc6|libc-bin|debconf.*|dpkg|install-info|init-system-helpers|systemd.*|perl(-base)?|python3.*|ucf|adduser|passwd|cdebconf|media-types|sensible-utils)$")
DROP = re.compile(r"usr/share/(man|info|lintian|bash-completion|zsh|fish|doc-base|menu|bug|applications|pixmaps|icons|metainfo|binfmts|gitweb|initramfs-tools|vim|emacs|apport|reportbug)(/|$)|usr/include(/|$)|usr/lib/(systemd|tmpfiles\.d|sysusers\.d|udev|modules-load\.d|sysctl\.d|pkgconfig|debug)(/|$)|usr/lib/[^/]+/(pkgconfig|cmake)(/|$)|etc/(init\.d|cron.*|default|logrotate\.d|pam\.d|apparmor.*|ufw|bash_completion\.d|network|dhcp|ppp|xdg|systemd|init|modprobe\.d)(/|$)|.*\.(a|la)$")


class Lists:
    """What Debian has now. Fetched once, when a package asks."""
    rows = provides = None

    @classmethod
    def get(cls):
        if cls.rows is None:
            rows, provides = {}, {}
            for base, suite in headers.SOURCES:
                name = f"main/binary-{headers.ARCH}/Packages.xz"
                data = headers.get(f"{base}/dists/{suite}/{name}", headers.signed(base, suite)[name])
                for block in lzma.decompress(data).decode().split("\n\n"):
                    p = dict(re.findall(r"^([A-Za-z0-9-]+): (.*)$", block, re.M))
                    n = p.get("Package")
                    if not n or n in rows and headers.compare(rows[n]["Version"], p["Version"]) >= 0:
                        continue
                    p["url"] = f"{base}/{p['Filename']}"
                    rows[n] = p
                    for x in p.get("Provides", "").split(","):
                        if x.strip():
                            provides.setdefault(x.split()[0], []).append(n)
            cls.rows, cls.provides = rows, provides
        return cls


def row(name):
    p = Lists.get().rows.get(name)
    if not p:
        raise Stop(f"Debian has no package {name}")
    return p


def needs(name):
    """The packages it depends on; the first that exists of a choice."""
    l, p = Lists.get(), row(name)
    for one in ", ".join(filter(None, (p.get("Pre-Depends"), p.get("Depends")))).split(","):
        for alt in one.split("|"):
            n = re.split(r"[\s(:]", alt.strip())[0]
            n = n if n in l.rows else next(iter(sorted(l.provides.get(n, []))), None)
            if n:
                if not SKIP.fullmatch(n):
                    yield n
                break


def closure(names):
    """The packages and all they depend on, the nearest first."""
    seen = list(dict.fromkeys(names))
    for n in seen:
        seen += [x for x in dict.fromkeys(needs(n)) if x not in seen]
    return seen


def family(names):
    """With what they need from their own source: nmap comes with nmap-common."""
    def source(n):
        return row(n).get("Source", n).split()[0]
    names = list(dict.fromkeys(names))
    for n in names:
        names += [x for x in dict.fromkeys(needs(n)) if x not in names and source(x) == source(n)]
    return names


def versions(names):
    """Another answer means: build it again."""
    return "".join(f"{n}={row(n)['Version']}\n" for n in sorted(closure(names)))


# ---- unpacking --------------------------------------------------------------

def unpack(name, cache, into):
    p = row(name)
    f = cache / p["SHA256"]
    if not f.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        f.write_bytes(headers.get(p["url"], p["SHA256"]))
    deb = f.read_bytes()
    at = 8
    while not (member := deb[at:at + 16].decode().strip().rstrip("/")).startswith("data.tar"):
        size = int(deb[at + 48:at + 58])
        at += 60 + size + size % 2
        if at >= len(deb):
            raise Stop(f"{name}: the package is empty")
    data = deb[at + 60:at + 60 + int(deb[at + 48:at + 58])]
    if member.endswith(".zst"):
        data = subprocess.run(["zstd", "-dc"], input=data, stdout=subprocess.PIPE, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        t.extractall(into, members=(m for m in t if not m.isdir()), filter=keep)
    return into


def keep(m, into):
    """Files and links that are of use, all below usr/ or etc/."""
    def usr(path):
        path = os.path.normpath(path)
        path = re.sub(r"^(/?)(lib|lib64|bin|sbin)/", r"\1usr/\2/", path)
        return re.sub(r"^(/?)usr/games/", r"\1usr/bin/", path)
    name = usr(m.name)
    if not name.startswith(("usr/", "etc/")) or DROP.match(name) or not (m.isfile() or m.issym() or m.islnk()):
        return None
    if name.startswith("usr/share/doc/") and not name.endswith("/copyright"):
        return None
    link = m.linkname
    if m.issym():
        link = usr(link)
        if link.startswith("/"):
            link = os.path.relpath(link, "/" + os.path.dirname(name))
    elif m.islnk():
        link = usr(link)
    # not setuid: in a Flatpak it cannot be
    m = m.replace(name=name, linkname=link, mode=0o755 if m.mode & 0o111 else 0o644, uid=None, gid=None, uname=None, gname=None, deep=False)
    return tarfile.data_filter(m, into)


# ---- ELF ----------------------------------------------------------------------

def elf(f):
    """The libraries it is linked to; None when it is not a dynamic ELF file."""
    with open(f, "rb") as h:
        head = h.read(64)
        if head[:6] != b"\x7fELF\x02\x01" or len(head) < 64:
            return None
        phoff, = struct.unpack_from("<Q", head, 32)
        size, count = struct.unpack_from("<HH", head, 54)
        h.seek(phoff)
        table = h.read(size * count)
        parts = [struct.unpack_from("<IIQQQQ", table, i * size) for i in range(count)]
        dyn = next((p for p in parts if p[0] == 2), None)
        if not dyn:
            return None
        h.seek(dyn[2])
        data = h.read(dyn[5])
        tags = [struct.unpack_from("<qQ", data, i) for i in range(0, len(data) - 15, 16)]
        tags = tags[:next((i for i, t in enumerate(tags) if t[0] == 0), len(tags))]
        at = dict(tags).get(5)
        seg = next((p for p in parts if p[0] == 1 and at is not None and p[3] <= at < p[3] + p[5]), None)
        if not seg:
            return []
        h.seek(seg[2] + at - seg[3])
        text = h.read(dict(tags).get(10, 0))
        return [text[v:text.index(b"\0", v)].decode() for t, v in tags if t == 1]


def programs(top):
    for f in sorted(top.rglob("*")):
        if f.is_file() and not f.is_symlink():
            n = elf(f)
            if n is not None:
                yield f, n


def missing(top):
    """{library: a file that needs it}"""
    have = {f.name for f in top.rglob("*") if ".so" in f.name}
    return {n: f for f, need in programs(top) for n in need if n not in have and not GLIBC.fullmatch(n)}


def libraries(root, names, cache, work):
    """Adds the packages with the libraries the files in root need."""
    todo = [n for n in closure(names) if n not in names]
    used = []
    while lack := missing(root):
        def like(n):
            # libpcre2-8.so.0 is in libpcre2-8-0, libssl.so.3 in libssl3t64
            stems = [re.sub(r"[^a-z0-9]", "", x.replace(".so", "").lower()) for x in lack]
            me = re.sub(r"[^a-z0-9]", "", re.sub(r"t64$", "", n))
            return not any(me == s or s.startswith(me) or me.startswith(s) for s in stems)
        for n in sorted(todo, key=like):
            part = work / "lib"
            shutil.rmtree(part, ignore_errors=True)
            part.mkdir(parents=True)
            unpack(n, cache, part)
            if any(f.name in lack for f in part.rglob("*")):
                # it may come with programs and settings nobody asked for
                for d in ("usr/bin", "usr/sbin", "usr/libexec", "etc"):
                    shutil.rmtree(part / d, ignore_errors=True)
                shutil.copytree(part, root, symlinks=True, dirs_exist_ok=True)
                todo.remove(n)
                used.append(n)
                break
        else:
            raise Stop("no package has " + ", ".join(f"{k} (for {v.name})" for k, v in lack.items()))
    return used


# ---- making it work somewhere else -----------------------------------------------

def rpaths(root):
    """Every file finds the libraries from where it is itself."""
    where = {}
    for f in root.rglob("*"):
        if ".so" in f.name:
            where.setdefault(f.name, f.parent)
    for f, need in programs(root):
        dirs = list(dict.fromkeys(where[n] for n in need if n in where))
        if dirs:
            subprocess.run(["patchelf", "--set-rpath", ":".join("$ORIGIN" if d == f.parent else "$ORIGIN/" + os.path.relpath(d, f.parent) for d in dirs), f], check=True)


USR = re.compile(rb"/usr/((?:s?bin|lib(?:exec|64)?|share)/[A-Za-z0-9_.+-]+(?:/[A-Za-z0-9_.+-]+)*)")


def move(root):
    """/usr/share/nmap is /app/share/nmap: as long, so also in a program."""
    usr = root / "usr"

    def there(m):
        path = m[1].decode()
        if (usr / path).is_file():
            return b"/app/" + m[1]
        while path.count("/"):
            if (usr / path).exists() and not (path == f"lib/{TRIPLE}" and m[1].decode() != path):
                return b"/app/" + m[1]
            path = os.path.dirname(path)
        return m[0]
    for f in sorted(root.rglob("*")):
        if f.is_file() and not f.is_symlink():
            old = f.read_bytes()
            new = USR.sub(there, old)
            if new != old:
                f.write_bytes(new)


def replace(root, pairs):
    """Other text of the same length in a file, for what `move` cannot see."""
    for path, texts in pairs.items():
        files = [f for f in sorted(root.glob(path)) if f.is_file() and not f.is_symlink()]
        if not files:
            raise Stop(f"replace: there is no {path}")
        for old, new in ((a.encode(), b.encode()) for a, b in texts.items()):
            if len(old) != len(new):
                raise Stop(f"replace: {old.decode()} and {new.decode()} are not as long")
            if not any(old in f.read_bytes() for f in files):
                raise Stop(f"replace: {old.decode()} is not in {path}")
            for f in files:
                f.write_bytes(f.read_bytes().replace(old, new))


START = """#!/bin/sh
app="${{0%/commands/*}}"
{outside}{env}exec "$app/{program}"{args} "$@"
"""
# started in the sandbox after all (by a Flatpak that does not know
# `unsandboxed`): out of it again
OUTSIDE = """if [ -e /.flatpak-info ]; then
    here=
    while IFS= read -r l; do case "$l" in app-path=*) here="${{l#*=}}" ;; esac; done < /.flatpak-info
    # not in the loop: the program would read that file as its input
    if [ -n "$here" ]; then
        set -- "$here/commands/{command}" "$@"
        # what the terminal knows and the session does not
        for v in TERM COLORTERM NO_COLOR EDITOR VISUAL PAGER SSH_AUTH_SOCK; do
            eval '[ -z "$'$v'" ] || set -- "--env='$v'=$'$v'" "$@"'
        done
        exec flatpak-spawn --host "$@"
    fi
fi
[ -n "$SSL_CERT_FILE" ] || [ -e /etc/ssl/certs/ca-certificates.crt ] || [ ! -e /etc/pki/tls/certs/ca-bundle.crt ] || export SSL_CERT_FILE=/etc/pki/tls/certs/ca-bundle.crt
"""


def commands(p):
    """{command: program in the Debian package, below /usr}"""
    out = {}
    for c in p["commands"]:
        out.update({str(k): str(v) for k, v in c.items()} if isinstance(c, dict) else {str(c): str(c)})
    return {c: x if "/" in x else f"bin/{x}" for c, x in out.items()}


def assemble(p, files, cache, work):
    """Fills the folder `files` (it becomes /app) and says what is in it."""
    root = work / "root"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    names = family(p["packages"])
    for n in names:
        unpack(n, cache, root)
    cmds = commands(p)
    usr = root / "usr"
    if (usr / "sbin").is_dir():
        shutil.copytree(usr / "sbin", usr / "bin", symlinks=True, dirs_exist_ok=True)
        shutil.rmtree(usr / "sbin")
        (usr / "sbin").symlink_to("bin")
    for c in p.get("remove") or []:
        found = sorted(root.glob(c))
        if not found:
            raise Stop(f"remove: there is no {c}")
        for f in found:
            shutil.rmtree(f) if f.is_dir() and not f.is_symlink() else f.unlink()
    for c, program in cmds.items():
        if not (usr / program).exists():
            raise Stop(f"there is no {program}; only {' '.join(sorted(x.name for x in (usr / 'bin').iterdir()))}")
    used = libraries(root, names, cache, work)
    system = p.get("system")
    for f in list(root.rglob("*")):
        if f.is_symlink() and not f.exists() and not os.path.lexists(f.parent / os.readlink(f)):
            f.unlink()
    if system:
        shutil.rmtree(usr / "share/locale", ignore_errors=True)
    else:
        move(root)
    replace(root, p.get("replace") or {})
    rpaths(root)
    files.mkdir(parents=True, exist_ok=True)
    shutil.copytree(usr, files, symlinks=True, dirs_exist_ok=True)
    if (root / "etc").is_dir():
        shutil.copytree(root / "etc", files / "etc", symlinks=True, dirs_exist_ok=True)
    (files / "commands").mkdir()
    for c, program in cmds.items():
        env = "".join(f'export {k}="{str(v).replace("@app@", "$app")}"\n' for k, v in (p.get("environment") or {}).items())
        args = "".join(f' "{str(a).replace("@app@", "$app")}"' for a in (p.get("arguments") or {}).get(c, []))
        f = files / "commands" / c
        f.write_text(START.format(outside=OUTSIDE.format(command=c) if system else "", env=env, program=program, args=args))
        f.chmod(0o755)
    return used
