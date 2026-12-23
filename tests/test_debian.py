import subprocess, sys, tarfile, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import debian as d


def member(name, link=None, mode=0o644, kind=None):
    m = tarfile.TarInfo(name)
    m.mode, m.uid = mode, 0
    if link:
        m.type, m.linkname = kind or tarfile.SYMTYPE, link
    return m


def lists(**p):
    d.Lists.rows = {n.replace("_", "-"): {"Package": n.replace("_", "-"), "Version": "1", **v} for n, v in p.items()}
    d.Lists.provides = {"virtual": ["real"]}


class Lists(unittest.TestCase):
    def tearDown(self):
        d.Lists.rows = d.Lists.provides = None

    def test_what_comes_along(self):
        lists(tool={"Depends": "tool-data (>= 1), liba | libz, virtual, libc6"}, tool_data={"Source": "tool (1)", "Depends": "tool-more"},
              tool_more={"Source": "tool"}, liba={"Pre-Depends": "libb"}, libb={"Depends": "tool"}, real={}, libc6={})
        self.assertEqual(d.closure(["tool"]), ["tool", "tool-data", "liba", "real", "tool-more", "libb"])
        self.assertEqual(d.family(["tool"]), ["tool", "tool-data", "tool-more"])
        before = d.versions(["tool"])
        d.Lists.rows["libb"]["Version"] = "1+deb13u1"
        self.assertNotEqual(before, d.versions(["tool"]), "a fixed library makes the package again")
        with self.assertRaises(d.Stop):
            d.closure(["nothing"])


class Files(unittest.TestCase):
    def test_keep(self):
        with tempfile.TemporaryDirectory() as t:
            def keep(*a, **k):
                m = d.keep(member(*a, **k), t)
                return m and (m.name, m.linkname, m.mode)
            self.assertEqual(keep("./usr/bin/a", mode=0o4755), ("usr/bin/a", "", 0o755))
            self.assertEqual(keep("./lib/x/liba.so")[0], "usr/lib/x/liba.so")
            self.assertEqual(keep("./usr/games/sl")[0], "usr/bin/sl")
            self.assertEqual(keep("./usr/bin/b", "/lib/b/b")[1], "../lib/b/b")
            self.assertEqual(keep("./usr/share/doc/a/copyright")[0], "usr/share/doc/a/copyright")
            for no in ("./usr/share/doc/a/README", "./usr/share/man/man1/a.1.gz", "./usr/include/a.h", "./var/lib/a", "./etc/init.d/a", "./usr/lib/systemd/system/a.service"):
                self.assertIsNone(keep(no), no)
            for bad in (("./usr/../../a",), ("./usr/bin/c", "../../../../etc/passwd")):
                try:
                    self.assertIsNone(keep(*bad))
                except tarfile.FilterError:
                    pass

    def test_moved(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "usr/share/nmap").mkdir(parents=True)
            (root / "usr/share/nmap/data").touch()
            (root / "usr/bin").mkdir()
            old = b"\0/usr/share/nmap/data\0/usr/share/nmap/%s\0/usr/share/zoneinfo/UTC\0/usr/bin/env\0/usr/bin/prog\0"
            (root / "usr/bin/prog").write_bytes(old)
            d.move(root)
            new = (root / "usr/bin/prog").read_bytes()
            self.assertEqual(new, b"\0/app/share/nmap/data\0/app/share/nmap/%s\0/usr/share/zoneinfo/UTC\0/usr/bin/env\0/app/bin/prog\0")
            self.assertEqual(len(new), len(old))

    def test_replace(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "usr").mkdir()
            (root / "usr/x.so.1").write_bytes(b"\0/usr/sha\1")
            d.replace(root, {"usr/x.so.*": {"/usr/sha": "/app/sha"}})
            self.assertEqual((root / "usr/x.so.1").read_bytes(), b"\0/app/sha\1")
            for bad in {"usr/y": {"a": "b"}}, {"usr/x.so.1": {"/app": "/"}}, {"usr/x.so.1": {"/usr": "/app"}}:
                with self.assertRaises(d.Stop):
                    d.replace(root, bad)

    def test_elf(self):
        self.assertIsNone(d.elf(Path(__file__)))
        need = d.elf(Path(sys.executable).resolve())
        self.assertTrue(any(n.startswith("libc.so") for n in need))
        for n in ("libc.so.6", "ld-linux-x86-64.so.2", "libm.so.6", "libnss_files.so.2"):
            self.assertTrue(d.GLIBC.fullmatch(n), n)
        for n in ("libcrypt.so.1", "libcap.so.2", "libresolver.so.1", "libmd.so.0"):
            self.assertFalse(d.GLIBC.fullmatch(n), n)

    def test_starter(self):
        with tempfile.TemporaryDirectory() as t:
            app = Path(t) / "a b"
            for x in ("bin", "commands"):
                (app / x).mkdir(parents=True)
            (app / "bin/real").write_text('#!/bin/sh\necho "$V"; for a; do echo "$a"; done\n')
            (app / "bin/real").chmod(0o755)
            f = app / "commands/c"
            f.write_text(d.START.format(outside="", env='export V="$app/x"\n', program="bin/real", args=' "-d" "$app/y"'))
            f.chmod(0o755)
            out = subprocess.run([f, "one two", "$x"], capture_output=True, text=True).stdout
            self.assertEqual(out.splitlines(), [f"{app}/x", "-d", f"{app}/y", "one two", "$x"])

    def test_out_of_the_sandbox(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "info").write_text("[Instance]\napp-path=/x/a b\nother=1\n")
            (t / "flatpak-spawn").write_text('#!/bin/sh\nfor a; do echo "$a"; done; cat\n')
            (t / "c").write_text(d.START.format(outside=d.OUTSIDE.format(command="c"), env="", program="none", args="").replace("/.flatpak-info", str(t / "info")))
            for f in "c", "flatpak-spawn":
                (t / f).chmod(0o755)
            out = subprocess.run([t / "c", "one two"], input="typed\n", env={"PATH": f"{t}:/usr/bin:/bin", "TERM": "xterm", "EDITOR": "my \"$x\" ed"}, capture_output=True, text=True).stdout
            self.assertEqual(out.splitlines(), ["--host", '--env=EDITOR=my "$x" ed', "--env=TERM=xterm", "/x/a b/commands/c", "one two", "typed"])


if __name__ == "__main__":
    unittest.main()
