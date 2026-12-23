import importlib.machinery, importlib.util, io, os, tarfile, tempfile, unittest
from pathlib import Path

T = Path(tempfile.mkdtemp())
os.environ.update(HEADERS_DIR=str(T / "top"), HEADERS_SYSTEM=str(T / "system"), XDG_CACHE_HOME=str(T / "cache"))
f = Path(__file__).resolve().parent.parent / "packages/com.splashos.Headers/files/bin/headers"
loader = importlib.machinery.SourceFileLoader("headers", str(f))
h = importlib.util.module_from_spec(importlib.util.spec_from_loader("headers", loader))
loader.exec_module(h)
LIB = f"usr/lib/{h.TRIPLE}"


def deb(files):
    """A package: text is a file, a list is a link."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:xz") as t:
        for name, x in files.items():
            m = tarfile.TarInfo("./" + name)
            if isinstance(x, list):
                m.type, m.linkname = tarfile.SYMTYPE, x[0]
                t.addfile(m)
            else:
                m.size = len(x)
                t.addfile(m, io.BytesIO(x.encode()))
    out = b"!<arch>\n"
    for name, d in (("debian-binary", b"2.0\n"), ("control.tar.xz", b"odd"), ("data.tar.xz", data.getvalue())):
        out += f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(d):<10}`\n".encode() + d + b"\n" * (len(d) % 2)
    return out


class Debian:
    """A few packages, and what they are made of."""
    ROWS = {
        "libone-dev": ("1.0", "libone1 (= 1.0), libtwo-dev | libthree-dev, libc6-dev, sometool", "libdevel", {"usr/include/one.h": "1", f"{LIB}/libone.so": ["libone.so.1"], f"{LIB}/pkgconfig/one.pc": "prefix=/usr\nlibdir=${prefix}/lib\nCflags: -I/usr/include/one -I/usr/include\nLibs: -L/usr/lib/elsewhere\n", "usr/share/doc/one/x": "no"}),
        "libone1": ("1.0", "libc6", "libs", {f"{LIB}/libone.so.1": "elf"}),
        "libtwo-dev": ("2", "libtwo2, libdeep-dev", "libdevel", {f"{LIB}/pkgconfig/two.pc": "x", f"{LIB}/libtwo.so": ["libtwo.so.2"]}),
        "libdeep-dev": ("2", "", "libdevel", {"usr/include/deep.h": "x"}),
        "sometool": ("1", "libdeep-dev", "devel", {"usr/bin/tool": "x"}),
        "libsdl-dev": ("1", "", "libdevel", {"usr/include/sdl.h": "x", f"{LIB}/libsdl.so": ["libsdl.so.0"], f"{LIB}/libgone.so": ["libgone.so.0"]}),
    }


class Headers(unittest.TestCase):
    def setUp(self):
        import shutil
        shutil.rmtree(T / "top", ignore_errors=True)
        (T / "system" / f"lib/{h.TRIPLE}/pkgconfig").mkdir(parents=True, exist_ok=True)
        (T / "system" / f"lib/{h.TRIPLE}/pkgconfig/two.pc").touch()
        (T / "system" / f"lib/{h.TRIPLE}/libsdl.so.0").touch()
        self.db = h.sqlite3.connect(":memory:")
        self.db.execute("create table p (name text primary key, version text, depends text, section text, url text, sha text, size int, about text)")
        self.db.execute("create table provides (name text, by text)")
        self.fetched = []
        for n, (v, d, s, _) in Debian.ROWS.items():
            self.db.execute("insert into p values (?,?,?,?,?,'',0,'')", (n, v, d, s, n))
        h.get = lambda url, sha=None: self.fetched.append(url) or deb(Debian.ROWS[url][3])

    def test_versions(self):
        up = ["1.0~rc1", "1.0", "1.0-1", "1.0-1+b1", "1.0-1.1", "1.0a", "1.2", "1.10", "1:0.5"]
        for a, b in zip(up, up[1:]):
            self.assertEqual((h.compare(a, b), h.compare(b, a), h.compare(a, a)), (-1, 1, 0), (a, b))

    def test_nothing_gets_out(self):
        t = h.unpack(deb({"usr/include/a.h": "x", "../../etc/passwd": "x", "usr/include/../../../b.h": "x", f"{LIB}/lib1.so": ["../../../../etc/x"], f"{LIB}/lib2.so": ["/etc/shadow"], f"lib/{h.TRIPLE}/lib3.so.1": "x", f"{LIB}/lib3.so": [f"/lib/{h.TRIPLE}/lib3.so.1"], "usr/bin/x": "x"}))
        self.assertEqual(sorted(t), ["usr/include/a.h", f"{LIB}/lib3.so", f"{LIB}/lib3.so.1"])
        self.assertEqual(t[f"{LIB}/lib3.so"][0], "lib3.so.1")
        with self.assertRaises(h.Stop):
            h.unpack(b"<html>")

    def test_add_and_remove(self):
        top = T / "top"
        new, gone, skipped = h.change(self.db, ["libone-dev"])
        # not the C library, not tools, not what the runtime has, nor what only that needs
        self.assertEqual((new, gone, skipped), (["libone-dev", "libone1", "sometool"], [], ["libtwo-dev"]))
        pc = (top / f"{LIB}/pkgconfig/one.pc").read_text()
        self.assertIn(f"prefix={top}/usr\n", pc)
        self.assertIn("libdir=${prefix}/lib\n", pc)
        self.assertIn(f"-I{top}/usr/include\n", pc)
        self.assertIn("-L/usr/lib/elsewhere", pc)
        self.assertEqual((top / f"{LIB}/libone.so").read_text(), "elf")
        self.assertFalse((top / "usr/share/doc").exists())
        self.assertEqual(h.hint(self.db, "libone-dev"), "$(pkg-config --cflags --libs one)")
        # nothing is fetched twice
        self.fetched.clear()
        h.change(self.db, ["libone-dev", "libsdl-dev"])
        self.assertEqual(self.fetched, ["libsdl-dev"])
        self.assertEqual(os.readlink(top / f"{LIB}/libsdl.so"), str(T / f"system/lib/{h.TRIPLE}/libsdl.so.0"))
        self.assertFalse((top / f"{LIB}/libgone.so").is_symlink())
        # a newer version
        self.db.execute("update p set version='1.1' where name='libone1'")
        self.assertEqual(h.change(self.db, ["libone-dev", "libsdl-dev"])[0], ["libone1"])
        _, gone, _ = h.change(self.db, ["libsdl-dev"])
        self.assertIn("libone1", gone)
        self.assertFalse((top / f"{LIB}/pkgconfig").exists())
        self.assertTrue((top / "usr/include/sdl.h").exists())
        h.change(self.db, [])
        self.assertFalse((top / "usr").exists())

    def test_names(self):
        self.assertEqual(h.names(["one"], {"libone-dev": {"files": []}}), ["libone-dev"])
        self.assertEqual(h.names(["b/a.h"], {"liba-dev": {"files": ["usr/include/b/a.h"]}}), ["liba-dev"])
        with self.assertRaises(h.Stop):
            h.names(["x"], {})
        self.assertEqual(h.resolve(self.db, "libone-dev"), "libone-dev")


if __name__ == "__main__":
    unittest.main()
