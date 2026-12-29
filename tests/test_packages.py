# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Opening package files, unused dependencies, terminal commands and Nobara's repair tools.

Run:  python3 tests/test_packages.py
Like the other tests it needs no package manager and changes nothing outside of throw-away folders.
"""
import gzip
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import backend  # noqa: E402
import filetypes  # noqa: E402
import package  # noqa: E402
from pm import appimage, arch, base, debian, flatpak, formats, others, registry, rpmdb  # noqa: E402

MACHINE = os.uname().machine


def prog(source, pkg, kind="app", **extra):
    return SimpleNamespace(source=source, pkg=pkg, name=pkg, extra=extra, key=f"{source}:{pkg}", kind=kind, protected=False)


def answers(table, default=(0, "")):
    """Replacement for base.ask(): the answer of the first entry whose key the command line starts with."""
    return lambda cmd, timeout=0: next((a for start, a in table.items() if " ".join(cmd).startswith(start)), default)


def outputs(table):
    return lambda cmd, timeout=0: answers(table)(cmd)[1]


class Formats(unittest.TestCase):
    def test_recognise(self):
        rpm = b"\xed\xab\xee\xdb\x03"
        for path, start, expected in (
                ("/a/X.RPM", rpm, ("rpm", "")), ("/a/x.rpm", b"<!DOCTYPE html>", ("rpm", "damaged")), ("/a/x.rpm", b"", ("rpm", "damaged")),
                ("/a/download", rpm, ("rpm", "name")), ("/a/x.pkg.tar.zst", b"\x28\xb5\x2f\xfd", ("pacman", "")),
                ("/a/x.apk", b"PK\x03\x04", ("apk", "android")), ("/a/x.apk", b"\x1f\x8b", ("apk", "")),
                ("/a/x.flatpakref", b"\xef\xbb\xbf[Flatpak Ref]\n", ("flatpakref", "")),
                ("/a/tool", b"\x7fELF\x02\x01\x01\x00AI\x02", ("appimage", "")), ("/a/tool", b"\x7fELF" + b"\0" * 20, (None, "unknown")),
                ("/a/x.zip", b"PK\x03\x04", (None, "unknown"))):
            fmt, error = formats.recognise(path, start)
            self.assertEqual((fmt and fmt.id, error), expected, path)

    def test_program_name(self):
        for name, expected in (("hello_2.10-3_amd64.deb", "hello"), ("gnome-chess-50.1-1.fc44.x86_64.rpm", "gnome-chess"),
                               ("code-x86_64.rpm", "code"), ("my-app-v2.AppImage", "my-app"), ("x.pkg.tar.zst", "x")):
            self.assertEqual(formats.program_name("/d/" + name), expected)

    def test_every_format_can_be_installed(self):
        for f in formats.FORMATS:
            for m in f.managers:
                self.assertIsNot(type(registry.BY_ID[m]).inspect_file, base.Manager.inspect_file, m)
                self.assertIsNot(type(registry.BY_ID[m]).file_steps, base.Manager.file_steps, m)

    def test_desktop_file_lists_every_type(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        entry = base.parse_desktop(os.path.join(root, "dev.controlpanel.Programs.desktop"))
        self.assertEqual(set(entry["MimeType"].strip(";").split(";")), set(formats.mime_types(["apk"])))
        self.assertNotIn("application/vnd.android.package-archive", formats.mime_types(["rpm"]))

    def test_files_that_do_not_fit_this_system(self):
        with tempfile.TemporaryDirectory() as d:
            def describe(name, data, *managers):
                with open(f"{d}/{name}", "wb") as f:
                    f.write(data)
                return package.describe(f"{d}/{name}", {}, [registry.BY_ID[m] for m in managers])
            fmt, manager, info = describe("hello_1.0.deb", b"!<arch>\ndebian-binary", "rpm")
            self.assertEqual((fmt.id, manager, info["error"], info["name"]), ("deb", None, "foreign", "hello"))
            self.assertEqual(describe("x.snap", b"hsqs", "rpm")[2]["error"], "no_tool")
            self.assertEqual(describe("photos.tgz", b"\x1f\x8b", "rpm")[2]["error"], "unknown")
            self.assertEqual(package.describe(d + "/nope.rpm", {}, [])[2]["error"], "unreadable")


DNF_INSTALL = """Repositories loaded.
Package      Arch   Version        Repository        Size
Installing:
 gnome-chess x86_64 0:50.1-1.fc44  @commandline   2.9 MiB
Installing dependencies:
 gnuchess    x86_64 0:6.3.0-2.fc44 nobara         4.8 MiB
Removing:
 oldchess    noarch 1:1.0-1        nobara         1.0 KiB

Transaction Summary:
 Installing:         2 packages
"""
DNF_REINSTALL = """Reinstalling:
 glibc             i686   0:2.43-9.fc44 @commandline   5.7 MiB
   replacing glibc i686   0:2.43-9.fc44 nobara         5.7 MiB

"""


class Files(unittest.TestCase):
    def patch(self, module, **what):
        for name, value in what.items():
            p = mock.patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_dnf_transaction(self):
        self.assertEqual([(n["name"], n["status"], n["version"], n["local"]) for n in rpmdb.rpm_transaction(DNF_INSTALL)],
                         [("gnome-chess", "install", "50.1-1.fc44", True), ("gnuchess", "install", "6.3.0-2.fc44", False),
                          ("oldchess", "remove", "1:1.0-1", False)])
        self.assertEqual([(n["name"], n["status"]) for n in rpmdb.rpm_transaction(DNF_REINSTALL)], [("glibc", "reinstall")])

    def rpm(self, dnf, header="gnome-chess\t(none)\t50.1\t1.fc44\tx86_64\t100\tGPL\tFedora\tx.src.rpm\tChess\n", installed="",
            check="x.rpm: digests signatures OK\n"):
        self.patch(rpmdb, ask=answers({"rpm -qp": (0, header), "rpm -K": (0, check), **dnf}), run=outputs({"rpm -q": (0, installed)}))
        info = rpmdb.Dnf().inspect_file("/x.rpm", "rpm", {})
        return info, rpmdb.Dnf().file_steps("/x.rpm", info, {})

    def test_rpm(self):
        info, steps = self.rpm({"dnf install": (1, DNF_INSTALL)})
        self.assertEqual((info["error"], info["relation"], info["signed"], info["version"]), ("", "new", True, "50.1-1.fc44"))
        self.assertEqual([n["name"] for n in info["needs"]], ["gnuchess", "oldchess"])
        self.assertEqual(steps, [(["dnf", "install", "-y", "/x.rpm"], True)])

    def test_rpm_that_is_installed(self):
        header = "glibc\t(none)\t2.43\t9.fc44\ti686\t1\tL\tV\tx.src.rpm\tS\n"
        nothing = (0, "Nothing to do.\n")
        info, steps = self.rpm({"dnf install": nothing, "dnf downgrade": nothing, "dnf reinstall": (1, DNF_REINSTALL)}, header,
                               "(none):2.43-9.fc44\n")
        self.assertEqual((info["error"], info["relation"], info["installed"]), ("", "same", "2.43-9.fc44"))
        self.assertEqual(steps[0][0][:3], ["dnf", "reinstall", "-y"])

    def test_rpm_problems(self):
        info, _steps = self.rpm({"dnf": (1, "Problem: conflicting requests\n  - nothing provides libx.so.9 needed by a-1 from @commandline\n"
                                            "  - nothing provides libx.so.9 needed by a-1 from @commandline\n")})
        self.assertEqual((info["error"], [(n["name"], n["status"]) for n in info["needs"]]), ("missing", [("libx.so.9", "missing")]))
        self.assertEqual(self.rpm({}, check="x.rpm: DIGESTS SIGNATURES NOT OK\n")[0]["error"], "damaged")
        self.assertEqual(self.rpm({}, header="error: not an rpm package\n")[0]["error"], "damaged")
        self.assertEqual(self.rpm({}, header="a\t(none)\t1\t1\tx86_64\t1\tL\tV\t(none)\tS\n")[0]["error"], "source")
        self.assertIs(self.rpm({"dnf": (1, DNF_INSTALL)}, check="x.rpm: digests OK\n")[0]["signed"], False)

    def test_diagnose(self):
        for text, error, names in (
                (" hello : Depends: libfoo (>= 2) but it is not installable\n", "missing", ["libfoo (>= 2)"]),
                ('error: cannot resolve "libbar", a dependency of "x"\n', "missing", ["libbar"]),
                ("ERROR: unable to select packages:\n  so:libz.so.1 (no such package):\n", "missing", ["so:libz.so.1"]),
                ("package a-1.aarch64 does not have a compatible architecture", "arch", []),
                ("installed package x conflicts with y", "conflict", []), ("Problem: conflicting requests", "failed", []),
                ("Failed to load RPM: unexpected EOF", "damaged", []),
                ("error: Invalid checksum of length 0 expected 32", "damaged", [])):
            found, needs = base.diagnose(text)
            self.assertEqual((found, [n["name"] for n in needs]), (error, names), text)

    def test_deb(self):
        fields = "Package: hello\nVersion: 2.10-3\nArchitecture: amd64\nInstalled-Size: 280\nDescription: says hello\n long text\n"
        self.patch(debian, run=outputs({"dpkg --print-architecture": (0, "amd64\n"), "dpkg-query": (0, "ii \t2.9\n")}),
                   ask=answers({"dpkg-deb": (0, fields), "dpkg --compare-versions 2.10-3 gt 2.9": (0, ""), "apt-get -s": (
                       0, "Inst libh1 (1.2 Debian:12 [amd64])\nInst hello [2.9] (2.10-3 local-deb [amd64])\nInst libc6 [2.1] (2.2 D [amd64])\n"
                          "Conf libh1 (1.2 D [amd64])\n")}))
        info = debian.Apt().inspect_file("/h.deb", "deb", {})
        self.assertEqual((info["relation"], info["installed"], info["size"], info["error"]), ("newer", "2.9", 280 * 1024, ""))
        self.assertEqual([(n["name"], n["status"], n["version"]) for n in info["needs"]],
                         [("libh1", "install", "1.2"), ("libc6", "upgrade", "2.2")])
        argv, root = debian.Apt().file_steps("/h.deb", info, {})[0]
        self.assertTrue(root)
        self.assertEqual(argv[-3:], ["install", "--no-remove", "/h.deb"])

    def test_pacman(self):
        text = f"Name            : foo\nVersion         : 2-1\nArchitecture    : {MACHINE}\nInstalled Size  : 1.00 KiB\n"
        self.patch(arch, ask=answers({"pacman -Qip": (0, text), "pacman -Up": (0, "@@ foo 2-1\n@@ bar 1-1\n")}),
                   run=outputs({"pacman -Q foo": (0, "foo 1-1\n"), "vercmp": (0, "1\n"), "pacman -Q": (0, "foo 1-1\n")}))
        info = arch.Pacman().inspect_file("/f", "pacman", {})
        self.assertEqual((info["relation"], info["size"], [(n["name"], n["status"]) for n in info["needs"]]),
                         ("newer", 1024, [("bar", "install")]))

    def test_apk(self):
        with tempfile.TemporaryDirectory() as d:
            raw = b""
            for name, text in ((".SIGN.RSA.x", b"sig"), (".PKGINFO", b"pkgname = foo\npkgver = 1.0-r0\npkgdesc = A tool\n")):
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w") as tar:
                    member = tarfile.TarInfo(name)
                    member.size = len(text)
                    tar.addfile(member, io.BytesIO(text))
                raw += gzip.compress(buf.getvalue())
            with open(d + "/foo.apk", "wb") as f:
                f.write(raw)
            self.patch(others, ask=answers({"apk add": (0, "(1/2) Installing libfoo (1.1-r0)\n(2/2) Installing foo (1.0-r0)\nOK\n")}))
            info = others.Apk().inspect_file(d + "/foo.apk", "apk", {})
            self.assertEqual((info["name"], info["version"], [n["name"] for n in info["needs"]]), ("foo", "1.0-r0", ["libfoo"]))
            with open(d + "/bad.apk", "wb") as f:
                f.write(raw[:40])
            self.assertEqual(others.Apk().inspect_file(d + "/bad.apk", "apk", {})["error"], "damaged")

    def bundle(self, runtime="org.gnome.Platform/x86_64/50"):
        about = gzip.compress(b"<components><component><id>org.X</id><name xml:lang='es'>Equis</name><name>X App</name><summary>Does x</summary>"
                              b"<releases><release version='1.2'/></releases></component></components>")
        return (b"flatpak\0\0ref\0app/org.X/x86_64/stable\0\0s\0metadata\0[Application]\nname=org.X\nruntime=" + runtime.encode()
                + b"\n\n[Context]\nname=other\n\0appdata\0" + about + b"\0icon-64\0\x89PNG....IEND1234\0")

    def flatpak(self, installed="", remote=(0, "ok"), data=None):
        self.patch(flatpak, ask=answers({"flatpak remote-info": remote}), run=outputs({
            "flatpak --supported-arches": (0, "x86_64\ni386\n"), "flatpak list": (0, installed)}),
            query=lambda cmd: "flathub\tFlathub\thttps://dl.flathub.org/repo/\tuser\t-\n")
        with tempfile.TemporaryDirectory() as d:
            path = d + "/x.flatpak"
            with open(path, "wb") as f:
                f.write(data or self.bundle())
            info = flatpak.Flatpak().inspect_file(path, "flatpak", {})
        return info, [] if info["error"] else flatpak.Flatpak().file_steps("/x.flatpak", info, {})[0][0]

    def test_flatpak(self):
        info, argv = self.flatpak()
        self.assertEqual((info["title"], info["version"], info["summary"], info["name"]), ("X App", "1.2", "Does x", "org.X"))
        self.assertTrue(info["icon"])
        self.assertEqual([(n["name"], n["status"], n["version"]) for n in info["needs"]], [("org.gnome.Platform", "install", "50")])
        self.assertEqual(argv, ["flatpak", "install", "-y", "--user", "--or-update", "--bundle", "/x.flatpak"])

    def test_flatpak_with_everything_installed(self):
        info, argv = self.flatpak("org.X\tstable\tx86_64\tsystem\t1.2\norg.gnome.Platform\t50\tx86_64\tsystem\t\n")
        self.assertEqual((info["needs"], info["relation"], info["error"]), ([], "same", ""))
        self.assertIn("--system", argv)
        self.assertIn("--reinstall", argv)

    def test_flatpak_without_its_runtime(self):
        info, _argv = self.flatpak(remote=(1, "error: No such ref 'runtime/…' in remote flathub"))
        self.assertEqual((info["error"], info["needs"][0]["status"]), ("missing", "missing"))
        self.assertEqual(self.flatpak(remote=(1, "error: could not resolve host"))[0]["error"], "")  # offline: can't know
        self.assertEqual(self.flatpak(data=b"flatpak\0nothing")[0]["error"], "damaged")

    def test_steps_of_a_file(self):
        backend.SYSTEM.clear()
        backend.SYSTEM.update(root=False, pkexec="/usr/bin/pkexec")
        info = base.file_info("Tool", needs=[base.need("fuse-libs", "install", manager="rpm")])
        steps = backend.build_file_steps({"path": "/t.AppImage", "manager": "appimage", "info": info}, prog("appimage", "Tool"))
        self.assertEqual(steps[0].argv, ["pkexec", "dnf", "install", "-y", "fuse-libs"])
        self.assertEqual((steps[1].argv[0], steps[1].argv[-2:]), ("python3", ["/t.AppImage", "Tool"]))


class AppImages(unittest.TestCase):
    def test_install(self):
        """With a script that behaves like an AppImage, in a home folder of its own."""
        with tempfile.TemporaryDirectory() as home:
            secret = home + "/secret.png"
            with open(secret, "wb") as f:
                f.write(b"\x89PNG secret")
            source = home + "/Down load-1.0.AppImage"
            with open(source, "w", encoding="utf-8") as f:
                f.write(f"""#!/bin/sh
[ "$1" = --appimage-extract ] || exit 1
mkdir -p squashfs-root/usr/share/icons/hicolor/64x64/apps
ln -sf {secret} squashfs-root/.DirIcon
ln -sf {secret} squashfs-root/tool.png
printf '\\211PNG real' > squashfs-root/usr/share/icons/hicolor/64x64/apps/tool.png
printf '[Desktop Entry]\\nName=My Tool\\nExec=AppRun --x %%F\\nIcon=tool\\nCategories=Game;\\nX-Evil=1\\n[Other]\\nName=No\\n' > squashfs-root/tool.desktop
""")
            proc = subprocess.run([sys.executable, "-c", appimage.INSTALL, source, "Tool"], env=dict(os.environ, HOME=home),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            target = home + "/Applications/Tool.AppImage"
            self.assertTrue(os.access(target, os.X_OK))
            self.assertFalse(os.path.exists(source))
            entry = base.parse_desktop(home + "/.local/share/applications/appimage-Tool.desktop")
            self.assertEqual((entry["Name"], entry["Exec"], entry["Categories"]), ("My Tool", f'"{target}" %F', "Game;"))
            self.assertNotIn("X-Evil", entry)
            with open(entry["Icon"], "rb") as f:
                self.assertEqual(f.read(), b"\x89PNG real")  # not the file outside that a link points to
            self.assertEqual(base.exec_command(entry), target)


class Unused(unittest.TestCase):
    def test_flatpak_runtime_in_two_installations(self):
        listing = "".join(f"{i}\t{b}\t{inst}\t1,0 GB\t{n}\n" for i, b, inst, n in (
            ("org.P", "50", "system", "Platform"), ("org.P", "50", "user", "Platform"), ("org.P.Locale", "50", "system", "Translations")))
        shown = " 1.\t   \torg.P\t50\tr\n 2.\t   \torg.P.Locale\t50\tr\n\nProceed with these changes to the system installation? [Y/n]: n\n"

        def asked(cmd, **_options):
            return SimpleNamespace(stdout=shown if "--system" in cmd else "Nothing unused to uninstall\n", stderr="")

        with mock.patch.object(flatpak, "run", outputs({"flatpak list": (0, listing)})), \
                mock.patch.object(flatpak.subprocess, "run", asked):
            found = flatpak.Flatpak().scan_unused([], {})
        self.assertEqual([(i["pkg"], i["extra"]["installation"]) for i in found], [("org.P//50", "system")])
        # The desktop must be able to ask for the password, which --noninteractive forbids.
        self.assertEqual(flatpak.Flatpak().steps([prog("flatpak", "org.P//50", "unused", installation="system", runtime=True)])[0][0],
                         ["flatpak", "uninstall", "-y", "--system", "org.P//50"])

    def test_only_rpms_that_can_be_removed(self):
        items = [base.item("rpm", f"{n}.noarch", n) for n in ("good", "bad", "held")]

        def dnf(cmd, timeout=0):
            names = [c[:-7] for c in cmd if c.endswith(".noarch")]
            if "held" in names:
                return 1, "Problem: protected\n"
            extra = "Removing dependent packages:\n precious noarch 1 x 1 B\n" if "bad" in names else ""
            return 1, "Removing:\n" + "".join(f" {n} noarch 1 x 1 B\n" for n in names) + extra

        with mock.patch.object(rpmdb, "ask", dnf):
            self.assertEqual([i["pkg"] for i in rpmdb.Dnf().removable(items, {})], ["good.noarch"])
            self.assertEqual(rpmdb.Dnf().removable(items[:1], {}), items[:1])
            self.assertEqual(rpmdb.Dnf().removable([], {}), [])

    def test_uninstall_with_and_without_dependencies(self):
        backend.SYSTEM.clear()
        backend.SYSTEM.update(root=False)

        def argv(source, clean):
            return " ".join(backend.build_steps([prog(source, "x")], clean=clean)[0].argv)

        for source, with_, without in (("rpm", "on_remove=True", "on_remove=False"), ("zypper", "--clean-deps", "--no-clean-deps"),
                                       ("pacman", "-Rs ", "-R "), ("xbps", "-y -R", "-y x"), ("apt", "--auto-remove", "remove -y x")):
            self.assertIn(with_, argv(source, True))
            self.assertIn(without, argv(source, False))
        app = prog("flatpak", "org.X", installation="user")
        self.assertEqual([s.argv for s in backend.build_clean_steps([app])],
                         [["flatpak", "uninstall", "--unused", "-y", "--noninteractive", "--user"]])
        self.assertEqual(backend.build_clean_steps([prog("flatpak", "org.P//1", "unused", installation="user", runtime=True)]), [])
        self.assertFalse(backend.can_clean([prog("snap", "x")]))

    def test_apt_preview_tells_them_apart(self):
        text = "Remv app [1]\nRemv needs-app [1]\n@@UNUSED\nRemv app [1]\nRemv needs-app [1]\nRemv liba [1]\n"
        self.assertEqual(debian.Apt().parse_preview(text), [("app", "dependent"), ("needs-app", "dependent"), ("liba", "unused")])


class Commands(unittest.TestCase):
    def test_exec_command(self):
        with mock.patch.object(base, "which", lambda n: None):
            for line, expected in (("obs %U", "obs"), ("env FOO=1 app --x", "env FOO=1 app --x"), ('"/opt/My App/run" %f', "'/opt/My App/run'"),
                                   ("flatpak run --file-forwarding org.X @@u %U @@", "flatpak run --file-forwarding org.X"), ("", "")):
                self.assertEqual(base.exec_command({"Exec": line}), expected)

    def test_commands_from_files(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("zeta", "obs-studio", "notes"):
                with open(f"{d}/{name}", "w", encoding="utf-8") as f:
                    f.write("")
                os.chmod(f"{d}/{name}", 0o644 if name == "notes" else 0o755)
            with mock.patch.object(base, "_BIN", base.re.compile(r"/([^/]+)$")):
                found = base.commands_from_files([f"{d}/{n}" for n in ("zeta", "obs-studio", "notes", "gone")], "obs-studio")
        self.assertEqual([os.path.basename(c) for c in found], ["obs-studio", "zeta"])


class FileTypes(unittest.TestCase):
    TEXT = "# mine\n[Default Applications]\ntext/plain=kate.desktop;\napplication/x-rpm=old.desktop\n\n[Added Associations]\napplication/x-rpm=b.desktop;\n"

    def test_change_keeps_everything_else(self):
        new = filetypes.change(self.TEXT, {"application/x-rpm": "me.desktop", "a/b": "me.desktop"})
        self.assertEqual(new, self.TEXT.replace("application/x-rpm=old.desktop\n", "application/x-rpm=me.desktop\na/b=me.desktop\n"))
        self.assertEqual(filetypes.change("", {"a/b": "me.desktop"}), "[Default Applications]\na/b=me.desktop\n")
        self.assertNotIn("old.desktop", filetypes.change(self.TEXT, {"application/x-rpm": None}))

    def test_on_and_off(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, XDG_CONFIG_HOME=d, XDG_CURRENT_DESKTOP="KDE"):
            path, types = d + "/mimeapps.list", ["application/x-rpm", "a/b"]
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.TEXT)
            self.assertFalse(filetypes.main("status", "me.desktop", types, {})["on"])
            state = filetypes.main("on", "me.desktop", types, {})
            self.assertEqual((state["on"], state["previous"]), (True, {"application/x-rpm": "old.desktop"}))
            self.assertFalse(filetypes.main("off", "me.desktop", types, state["previous"])["on"])
            self.assertEqual(filetypes.choices(base.read_text(path)), {"text/plain": "kate.desktop", "application/x-rpm": "old.desktop"})


class DefaultApps(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config, self.data, self.system = (os.path.join(tmp.name, d) for d in ("config", "data", "system"))
        for patch in (mock.patch.dict(os.environ, XDG_CONFIG_HOME=self.config, XDG_DATA_HOME=self.data, XDG_DATA_DIRS=self.system,
                                      XDG_CONFIG_DIRS="/nonexistent", XDG_CURRENT_DESKTOP="ubuntu:GNOME"),
                      mock.patch.object(filetypes, "data_folders", return_value=[self.data, self.system]),
                      mock.patch.object(filetypes, "which", return_value=None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.launcher(self.system, "viewer.desktop", "Viewer", "image/png;image/jpeg;image/svg+xml;application/pdf;")
        self.launcher(self.system, "paint.desktop", "Paint", "image/png;")
        self.launcher(self.system, "kde4/web.desktop", "Web", "x-scheme-handler/https;x-scheme-handler/http;text/html;image/png;")
        self.launcher(self.system, "helper.desktop", "Helper", "image/png;", "NoDisplay=true\n")
        self.launcher(self.system, "gone.desktop", "Gone", "image/png;")
        self.launcher(self.data, "gone.desktop", "Gone", "image/png;", "Hidden=true\n")

    @staticmethod
    def write(path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def launcher(self, folder, name, title, types, more=""):
        self.write(f"{folder}/applications/{name}", f"[Desktop Entry]\nType=Application\nName={title}\nExec=x %U\nMimeType={types}\n{more}")

    def test_offered(self):
        kinds = filetypes.default_apps()["kinds"]
        self.assertEqual([a["id"] for a in kinds["images"]["apps"]], ["paint.desktop", "viewer.desktop", "kde4-web.desktop"])
        self.assertEqual((kinds["images"]["current"], kinds["mail"]), ("", {"current": "", "apps": []}))

    def test_current_is_the_first_that_is_installed(self):
        self.write(f"{self.system}/applications/mimeapps.list", "[Default Applications]\nimage/jpeg=removed.desktop;viewer.desktop;\n")
        self.assertEqual(filetypes.default_apps()["kinds"]["images"]["current"], "viewer.desktop")
        self.write(f"{self.system}/applications/gnome-mimeapps.list", "[Default Applications]\nimage/jpeg=paint.desktop\n")
        self.assertEqual(filetypes.default_apps()["kinds"]["images"]["current"], "paint.desktop")
        self.write(f"{self.config}/mimeapps.list", "[Default Applications]\nimage/jpeg=helper.desktop\n")
        images = filetypes.default_apps()["kinds"]["images"]  # not in the menu, but it is the one in use
        self.assertEqual(images["current"], "helper.desktop")
        self.assertIn("helper.desktop", [a["id"] for a in images["apps"]])

    def test_choose(self):
        self.write(f"{self.config}/mimeapps.list", "[Default Applications]\nimage/gif=other.desktop\napplication/pdf=other.desktop\n")
        self.write(f"{self.config}/gnome-mimeapps.list", "[Default Applications]\nimage/png=paint.desktop\n")
        self.assertEqual(filetypes.choose("images", "viewer.desktop")["kinds"]["images"]["current"], "viewer.desktop")
        self.assertEqual(filetypes.choices(base.read_text(f"{self.config}/mimeapps.list")), {
            "image/gif": "other.desktop", "application/pdf": "other.desktop",  # it can't open the first, and wasn't chosen for the second
            "image/png": "viewer.desktop", "image/jpeg": "viewer.desktop", "image/svg+xml": "viewer.desktop"})
        self.assertEqual(filetypes.choices(base.read_text(f"{self.config}/gnome-mimeapps.list")), {"image/png": "viewer.desktop"})
        web = filetypes.choose("browser", "kde4-web.desktop")["kinds"]["browser"]
        self.assertEqual(web["current"], "kde4-web.desktop")

    def test_every_kind_has_a_title(self):
        with open(os.path.join(os.path.dirname(filetypes.__file__), "ui", "defaults_ui.py"), encoding="utf-8") as f:
            text = f.read()
        for kind in filetypes.KINDS:
            self.assertIn(f'("{kind}", N_(', text)


class Repair(unittest.TestCase):
    def test_only_on_nobara(self):
        for available, system, expected in ((["rpm"], {"nobara_repair": True}, True), (["rpm"], {}, False),
                                            (["apt"], {"nobara_repair": True}, False)):
            backend.AVAILABLE[:] = available
            backend.SYSTEM.clear()
            backend.SYSTEM.update(system)
            self.assertEqual(backend.can_repair(), expected)

    def test_steps(self):
        backend.SYSTEM.clear()
        self.assertEqual(backend.build_repair_step("repair").argv, ["pkexec", "nobara-sync", "repair"])
        self.assertEqual(backend.build_repair_step("retry-update").argv, ["pkexec", "nobara-sync", "retry-update"])
        self.assertRaises(ValueError, backend.build_repair_step, "reboot")
        step = backend.build_repair_step("repair")
        for text, expected in (('NOBARA_UPDATE_RESULT {"status": "scheduled", "reboot_required": true}', True),
                               ('NOBARA_UPDATE_RESULT {"status": "idle", "reboot_required": false}', False)):
            self.assertEqual(backend.repair_needs_restart(backend.StepResult(step, True, text, [])), expected)


class HostPython(unittest.TestCase):
    """Everything on the host runs with its Python: the newest 3.7 or later that is there."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", self.dir])
        self.bin = os.path.join(self.dir, "bin")
        os.makedirs(self.bin)
        for tool in ("awk", "sort", "cut", "sh"):  # only these, else the real Python would be found
            os.symlink(subprocess.run(["sh", "-c", f"command -v {tool}"], capture_output=True, text=True).stdout.strip(),
                       os.path.join(self.bin, tool))

    def python(self, name, ok=True):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write(f"#!/bin/sh\nexit {0 if ok else 1}\n")
        os.chmod(path, 0o755)

    def find(self):
        return subprocess.run(["sh", "-c", backend._FIND_PYTHON], capture_output=True, text=True,
                              env={"PATH": self.bin}).stdout.strip()

    def test_python3_first(self):
        self.python("python3")
        self.python("python3.12")
        self.assertEqual(self.find(), os.path.join(self.bin, "python3"))

    def test_newest_when_python3_is_too_old(self):
        self.python("python3", ok=False)
        for v in ("3.9", "3.12", "3.6"):
            self.python("python" + v, ok=v != "3.6")
        self.python("python3.13-config")
        self.assertEqual(self.find(), os.path.join(self.bin, "python3.12"))

    def test_none(self):
        self.python("python3", ok=False)
        self.assertEqual(self.find(), "")

    def test_missing_and_found(self):
        missing = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(backend, "_python", None), mock.patch.object(backend, "run_on_host", return_value=missing):
            with self.assertRaises(backend.HostPythonMissing):
                backend.host_python()
        found = subprocess.CompletedProcess([], 0, "/usr/bin/python3.11\n", "")
        with mock.patch.object(backend, "_python", None), mock.patch.object(backend, "run_on_host", return_value=found) as host:
            self.assertEqual((backend.host_python(), backend.host_python()), ("/usr/bin/python3.11", "/usr/bin/python3.11"))
            self.assertEqual(host.call_count, 1)

    def test_install_it(self):
        for said, argv in (("tool=pacman\npkexec=/usr/bin/pkexec\nuid=1000\n", ["pkexec", "pacman", "-S", "--needed", "--noconfirm",
                                                                             "python"]),
                           ("tool=apk\npkexec=\nuid=0\n", ["apk", "add", "python3"])):
            with mock.patch.dict(backend.SYSTEM, {}, clear=True), \
                    mock.patch.object(backend, "run_on_host", return_value=subprocess.CompletedProcess([], 0, said, "")):
                self.assertEqual(backend.python_install_steps()[0].argv, argv)
        with mock.patch.dict(backend.SYSTEM, {}, clear=True), \
                mock.patch.object(backend, "run_on_host", return_value=subprocess.CompletedProcess([], 0, "pkexec=\nuid=1000\n", "")):
            self.assertEqual(backend.python_install_steps(), [])

    def test_never_removed(self):
        self.assertTrue({"python3", "flatpak", "polkit", "xdg-desktop-portal"} <= rpmdb.protected_rpms())


class Folders(unittest.TestCase):
    """Folders open with xdg-open, else gio, else the file manager's D-Bus interface."""

    def run_open(self, working):
        with tempfile.TemporaryDirectory() as folder:
            log = os.path.join(folder, "log")
            for tool in ("xdg-open", "gio", "gdbus"):
                with open(os.path.join(folder, tool), "w") as f:
                    f.write(f'#!/bin/sh\necho "{tool} $*" >> {log}\n[ {tool} = {working} ]\n')
                os.chmod(os.path.join(folder, tool), 0o755)
            subprocess.run(["sh", "-c", backend._OPEN, "sh", "/h/a b", "file:///h/a%20b"],
                           env={"PATH": f"{folder}:/usr/bin:/bin"}, check=False)
            with open(log) as f:
                return f.read().splitlines()

    def test_fallbacks(self):
        self.assertEqual(self.run_open("xdg-open"), ["xdg-open /h/a b"])
        self.assertEqual(self.run_open("gio"), ["xdg-open /h/a b", "gio open /h/a b"])
        calls = self.run_open("gdbus")
        self.assertEqual(len(calls), 3)
        self.assertIn("ShowFolders ['file:///h/a%20b']", calls[2])

    def test_command(self):
        with mock.patch.object(backend.subprocess, "Popen") as popen:
            backend.open_path("/h/it's/file.txt", is_dir=False)
        argv = popen.call_args[0][0]
        self.assertEqual(argv[-2:], ["/h/it's", "file:///h/it%27s"])


if __name__ == "__main__":
    unittest.main()
