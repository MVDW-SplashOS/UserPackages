import os, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import usrpkg as u
from gi.repository import GLib


def folder(files):
    d = Path(tempfile.mkdtemp()) / "org.example.App"
    for name, text in files.items():
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text)
    return d


class Descriptions(unittest.TestCase):
    def wrong(self, files, why):
        with self.assertRaises(u.Wrong) as e:
            u.package(folder(files))
        self.assertIn(why, str(e.exception))

    def test_examples_are_right(self):
        kinds = {p["id"]: p["kind"] for p in u.packages(u.TOP / "examples")}
        self.assertEqual(sorted(kinds.values()), ["own", "patch", "tweak"])

    def test_what_is_wrong(self):
        self.wrong({"x": ""}, "package.yml is missing")
        self.wrong({"package.yml": "kind: thing"}, "kind must be")
        self.wrong({"package.yml": "kind: own"}, "org.example.App.yml is missing")
        self.wrong({"package.yml": "kind: own\nnote: x\nremove: [a]"}, "has no note, remove")
        self.wrong({"package.yml": "kind: patch"}, "say in note")
        self.wrong({"package.yml": "kind: patch\nnote: x"}, "no .patch files")
        self.wrong({"package.yml": "kind: tweak\nnote: x"}, "nothing is changed")
        self.wrong({"package.yml": "kind: tweak\nnote: x\nremove: [../a]"}, "inside the app")
        self.wrong({"package.yml": "kind: tweak\nnote: x\npermissions: {socket: [x11]}"}, "not known")

    TOOLS = "kind: tools\nname: T\nsummary: s\ndescription: |\n  one <b>\n\n  two\nlicense: MIT\ncommands: [tcc, t++]\n"

    def test_tools(self):
        png = {"64.png": "", "128.png": ""}
        self.wrong({"package.yml": "kind: tools"}, "name is missing")
        self.wrong({"package.yml": self.TOOLS}, "64.png is missing")
        self.wrong({"package.yml": self.TOOLS.replace("t++", "../t"), **png}, "cannot be a command")
        self.wrong({"package.yml": self.TOOLS + "extension: cobol\n", **png}, "extension must be one of")
        p = u.package(folder({"package.yml": self.TOOLS + "extension: golang\ncolor: ['#ffffff', '#000000']\n", **png}))
        metadata, xml = u.toolfiles(p)
        kf = GLib.KeyFile()
        kf.load_from_data(metadata, len(metadata), 0)
        self.assertEqual(kf.get_string("X-SplashOS", "commands"), "tcc;t++;")
        self.assertEqual(kf.get_string("Extension org.freedesktop.Sdk.Extension.golang", "version"), u.SDK)
        c = u.ET.fromstring(xml).find("component")
        self.assertEqual([b.text for b in c.iter("binary")], ["tcc", "t++"])
        self.assertEqual([b.text for b in c.iter("p")], ["one <b>", "two"])
        self.assertEqual(len(c.findall("branding")), 1)

    DEBIAN = "kind: debian\nname: T\nsummary: s\ndescription: d\nlicense: MIT\npackages: [t]\ncommands: [tt, {fd: fdfind}, {x: lib/x/x}]\n"

    def test_debian(self):
        self.wrong({"package.yml": "kind: debian"}, "name is missing")
        self.wrong({"package.yml": self.DEBIAN + "arguments: {nt: [a]}"}, "not a command")
        self.wrong({"package.yml": self.DEBIAN + "category: Games"}, "category must be")
        self.wrong({"package.yml": self.DEBIAN + "system: true\npermissions: {shared: ['!network']}"}, "no permissions")
        p = u.package(folder({"package.yml": self.DEBIAN + "permissions: {shared: ['!network']}"}))
        self.assertEqual(u.debian.commands(p), {"tt": "bin/tt", "fd": "bin/fdfind", "x": "lib/x/x"})
        metadata, xml = u.debianfiles(p)
        self.assertIn("commands=tt;fd;x;", metadata)
        self.assertNotIn("network", metadata)
        self.assertNotIn("org.freedesktop.Flatpak", metadata)
        self.assertIn(b"<category>Utility</category>", xml)
        metadata, _ = u.debianfiles(u.package(folder({"package.yml": self.DEBIAN + "system: true"})))
        # the one is never without the other: the permission is what people see
        self.assertIn("unsandboxed=true", metadata)
        self.assertIn("org.freedesktop.Flatpak=talk", metadata)

    def test_packages_are_right(self):
        # with commands that are not in two of them
        seen = [c for p in u.packages() if p["kind"] in ("tools", "debian") for c in (p["commands"] if p["kind"] == "tools" else u.debian.commands(p))]
        self.assertEqual(sorted(seen), sorted(set(seen)))

    def test_fingerprint(self):
        d = folder({"a": "1"})
        one = u.fingerprint(d)
        self.assertEqual(one, u.fingerprint(d))
        (d / "a").write_text("2")
        self.assertNotEqual(one, u.fingerprint(d))


class Permissions(unittest.TestCase):
    BASE = "[Application]\nname=x\n\n[Context]\nshared=network;ipc;\nfilesystems=home:ro;\n"

    def read(self, changes):
        kf = GLib.KeyFile()
        t = u.perms(changes, self.BASE)
        kf.load_from_data(t, len(t), 0)
        return lambda g, k: kf.get_string(g, k)

    def test_all(self):
        g = self.read({"shared": ["!network"], "sockets": ["wayland"], "filesystems": ["home"], "talk": ["a.b.C", "!d.e.F"], "environment": {"A": 1}})
        self.assertEqual(g("Context", "shared"), "ipc;")
        self.assertEqual(g("Context", "sockets"), "wayland;")
        self.assertEqual(g("Context", "filesystems"), "home;")
        self.assertEqual(g("Session Bus Policy", "a.b.C"), "talk")
        self.assertEqual(g("Session Bus Policy", "d.e.F"), "none")
        self.assertEqual(g("Environment", "A"), "1")


class Trees(unittest.TestCase):
    def names(self, repo, tree, at=""):
        f, d = u.variant(u.DIRTREE, repo.meta(tree, "dirtree")).unpack()
        r = {at + n: bytes(c).hex() for n, c in f}
        for n, t, _ in d:
            r |= self.names(repo, bytes(t).hex(), f"{at}{n}/")
        return r

    def test_over(self):
        repo = u.Repo(Path(tempfile.mkdtemp()) / "repo")
        one = repo.add(folder({"a": "1", "d/b": "2", "d/e/c": "3", "x/y": "4"}))
        two = repo.add(folder({"d/b": "new", "d/z": "5", "x": "a file now"}))
        was, now = self.names(repo, one), self.names(repo, repo.over(one, two, [("a",), ("d", "e")]))
        self.assertEqual(sorted(now), ["d/b", "d/z", "x"])
        self.assertNotEqual(now["d/b"], was["d/b"])
        # nothing on top is the same tree, to the byte
        self.assertEqual(repo.over(one, None), one)
        with self.assertRaises(u.Wrong):
            repo.over(one, None, [("d", "nothing")])


class Front(unittest.TestCase):
    def test_ratings(self):
        r = u.ratings({"a.desktop": {"star5": 1, "star4": 1}, "a": {"star1": 1}, "b": {}, "c": {"star5": 9}}, {"a", "b"})
        self.assertEqual(r, {"a": [4.5, 2]})

    def test_stories(self):
        s = u.stories({"org.kde.krita"})
        self.assertEqual([x["title"] for x in s], ["Your Own Studio"])
        name, file = u.art("create.png")
        self.assertEqual(s[0]["banner"], "art/" + name)
        self.assertRegex(name, r"^create-[0-9a-f]{12}\.png$")
        for wrong in ("nothing.png", "../1-create.yml", "create.svg"):
            with self.assertRaises(u.Wrong):
                u.art(wrong)

    def test_videos(self):
        v = u.videos()
        self.assertTrue(v["org.kde.krita"][0]["url"].startswith("https://"))


if __name__ == "__main__":
    unittest.main()
