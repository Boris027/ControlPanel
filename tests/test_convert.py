# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Converting .deb ↔ .rpm (convert.py): the spec that is written, the install scripts, the file tree and the checks.

Run:  python3 tests/test_convert.py
Needs no package manager. The test at the end converts a real package if alien, fakeroot, dpkg-deb and rpmbuild are
installed, and skips itself otherwise; it changes nothing outside of throw-away folders either.
"""
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import backend  # noqa: E402
import convert  # noqa: E402
from pm import formats, registry  # noqa: E402


def sh(script, *args):
    """(exit code, output) of a shell script."""
    proc = subprocess.run(["sh", "-c", script, "sh", *args], capture_output=True, text=True, timeout=30)
    return proc.returncode, proc.stdout + proc.stderr


def elf(machine=62, bits=2):
    return b"\x7fELF" + bytes([bits, 1, 1]) + b"\0" * 11 + machine.to_bytes(2, "little") + b"\0" * 40


class Offer(unittest.TestCase):
    def test_conversion(self):
        none = lambda tools: []  # noqa: E731
        c = formats.conversion("deb", "foreign", ["rpm", "flatpak"], none)
        self.assertEqual((c["to"], c["native"], c["missing"], c["tools_manager"]), ("rpm", True, [], "rpm"))
        c = formats.conversion("rpm", "", ["apt"], lambda tools: [t for t in tools if t in ("alien", "dh_builddeb", "rpm2cpio")])
        self.assertEqual((c["to"], c["native"], c["packages"]), ("deb", True, ["alien", "debhelper", "rpm2cpio"]))
        c = formats.conversion("deb", "foreign", ["pacman"], lambda tools: ["alien"])
        self.assertEqual((c["native"], c["tools_manager"], c["packages"]), (False, None, []))
        c = formats.conversion("deb", "foreign", ["rpm-ostree"], none)  # installs .rpm files, but tools only after a restart
        self.assertEqual((c["native"], c["tools_manager"]), (True, None))
        for fmt, error in (("flatpak", ""), ("deb", "damaged"), ("rpm", "source"), ("deb", "name")):
            self.assertIsNone(formats.conversion(fmt, error, ["rpm"], none))

    def test_every_tool_has_a_package(self):
        for to, tools in formats.CONVERT_TOOLS.items():
            for manager, names in formats.TOOL_PACKAGES.items():
                self.assertTrue(set(tools) <= set(names), (to, manager))


class Spec(unittest.TestCase):
    """rpmbuild expands macros in every line, and %(…) runs a command: nothing from the package may get through."""

    def test_escaping(self):
        self.assertEqual(convert.esc("100% %(id) %{name}"), "100%% %%(id) %%{name}")
        self.assertEqual(convert.many_lines("a\n%post\nrm -rf /\n %files\n%%x"), "a\n %%post\nrm -rf /\n %%files\n %%%%x")
        self.assertEqual(convert.one_line("two\nlines %x"), "two lines %%x")
        self.assertEqual(convert.spec_path("/usr/share/a b/x*?[1]{2}%y"), '"/usr/share/a b/x*?[1]{2}%%y"')
        self.assertEqual(convert.spec_path("/usr/share/a b/x*?[1]{2}%y", globs=True), '"/usr/share/a b/x[*][?][[]1[]][{]2[}]%%y"')
        for bad in ('/x"y', "/x\\y", "/x\ny"):
            with self.assertRaises(convert.Failure):
                convert.spec_path(bad)

    def test_versions(self):
        self.assertEqual(convert.rpm_version("1.2~rc1+dfsg", "0"), "1.2~rc1+dfsg")
        self.assertEqual(convert.rpm_version("1:2-3 x", "0"), "1_2_3_x")
        self.assertEqual(convert.rpm_version("", "1"), "1")

    def test_fields_that_name_files_and_lines(self):
        good = {"name": "gnome-mines", "arch": "amd64", "version": "50.0", "release": "2+b1", "epoch": "1"}
        self.assertEqual(convert.checked(dict(good)), good)
        for key, value in (("name", "x\n%post"), ("name", "../x"), ("arch", "amd64 x"), ("version", "1 $(id)"), ("release", "1\n%post"), ("epoch", "1x")):
            with self.assertRaises(convert.Failure, msg=key):
                convert.checked(dict(good, **{key: value}))

    def write(self, pkg_extra=None, with_scripts=False):
        tree = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tree)
        for path, mode in (("usr/bin/tool", 0o755), ("usr/share/tool/a*b [c]%d", 0o644), ("etc/tool.conf", 0o644),
                           ("usr/bin/helper", 0o755)):
            os.makedirs(os.path.join(tree, os.path.dirname(path)), exist_ok=True)
            with open(os.path.join(tree, path), "w") as f:
                f.write("x")
            os.chmod(os.path.join(tree, path), mode)
        os.symlink("tool", os.path.join(tree, "usr/bin/link"))
        pkg = {"name": "tool", "epoch": "1", "version": "2.0~rc1", "release": "3", "summary": "Tool %(touch /tmp/x)",
               "description": "Line one\n%post\nrm -rf ~\n%files", "url": "https://x/%41", "license": "", "packager": "A <a@b.c>",
               "path": "/d/tool.deb", "scripts": {"postinst": {"program": "", "text": b"#!/bin/sh\necho hi\n"}},
               "files": {"/usr/bin/helper": (0o4755, "root", "root"), "/usr/share/tool": (0o755, "games", "games")}}
        pkg.update(pkg_extra or {})
        spec = os.path.join(tree, "x.spec")
        with mock.patch.object(convert, "host_owned", return_value={"/usr", "/usr/bin", "/usr/share", "/etc"}), \
                mock.patch.object(convert, "dependencies", return_value=(["libc.so.6()(64bit)", "/usr/bin/perl"], [])):
            convert.write_spec(spec, "/w", tree, pkg, "x86_64", convert.walk(tree), with_scripts)
        with open(spec) as f:
            return f.read()

    def test_spec(self):
        text = self.write()
        lines = text.splitlines()
        self.assertIn("Epoch: 1", lines)
        self.assertIn("Version: 2.0~rc1", lines)
        self.assertIn("Summary: Tool %%(touch /tmp/x)", lines)
        self.assertIn("URL: https://x/%%41", lines)
        self.assertIn("License: Unknown", lines)
        self.assertIn("AutoReqProv: no", lines)
        self.assertIn("Requires: /usr/bin/perl", lines)
        self.assertIn(" %%post", lines)  # inside the description, where it can't start a section
        self.assertIn(" %%files", lines)
        self.assertEqual([x for x in lines if re.match(r"%(pre|post|preun|postun|files)\b", x)], ["%files"])
        self.assertIn('%config(noreplace) "/etc/tool.conf"', lines)
        self.assertIn('%attr(4755,root,root) "/usr/bin/helper"', lines)
        self.assertIn('%dir %attr(0755,games,games) "/usr/share/tool"', lines)
        self.assertIn('"/usr/share/tool/a*b [c]%%d"', lines)
        self.assertIn('"/usr/bin/link"', lines)
        self.assertNotIn('%dir "/usr/share"', lines)  # the system's

    def test_scripts_only_when_asked(self):
        self.assertNotIn("\n%post\n", self.write())
        text = self.write(with_scripts=True)
        self.assertIn("\n%post\nset -- configure\n", text)


class Scripts(unittest.TestCase):
    """The install scripts get the arguments that the package manager they were written for would give them."""

    def run_rpm(self, deb, data, number):
        return sh("\n".join(convert.rpm_scriptlet(deb, data, "2.0-1")), str(number))

    def test_debian_scripts_in_an_rpm(self):
        data = b'#!/bin/sh\necho "args: $*"\n'
        for deb, number, expected in (("preinst", 1, "args: install"), ("preinst", 2, "args: upgrade"),
                                      ("postinst", 1, "args: configure"), ("prerm", 0, "args: remove"),
                                      ("prerm", 1, "args: upgrade 2.0-1"), ("postrm", 0, "args: remove")):
            code, out = self.run_rpm(deb, data, number)
            self.assertEqual((code, out.strip()), (0, expected), (deb, number))

    def test_failures(self):
        # Before installing, a failure stops it; afterwards it only says so, else the package couldn't be removed.
        self.assertEqual(self.run_rpm("preinst", b"#!/bin/sh\nexit 3\n", 1)[0], 3)
        code, out = self.run_rpm("prerm", b"#!/bin/sh\nexit 3\n", 0)
        self.assertEqual(code, 0)
        self.assertIn("prerm script of this converted package failed (3)", out)

    def test_anything_survives_the_trip(self):
        data = b"#!/bin/sh\nprintf '%s' 'CONTROLPANEL_SCRIPT_END $HOME %{x} \\\\ `x`'\n"
        self.assertEqual(self.run_rpm("postinst", data, 1), (0, "CONTROLPANEL_SCRIPT_END $HOME %{x} \\\\ `x`"))
        self.assertEqual(self.run_rpm("postinst", b"echo no shebang\n", 1), (0, "no shebang\n"))

    def test_rpm_scripts_in_a_deb(self):
        script = {"program": "/bin/sh", "text": b'echo "n=$1"'}
        for deb, args, expected in (("preinst", ("install",), "n=1"), ("preinst", ("upgrade", "1.0"), "n=2"),
                                    ("postinst", ("configure", ""), "n=1"), ("postinst", ("configure", "1.0"), "n=2"),
                                    ("prerm", ("remove",), "n=0"), ("prerm", ("upgrade", "2.0"), "n=1"),
                                    ("postrm", ("remove",), "n=0"), ("postrm", ("purge",), ""),
                                    ("postinst", ("abort-upgrade",), "")):
            code, out = sh(convert.deb_script(deb, script), *args)
            self.assertEqual((code, out.strip()), (0, expected), (deb, args))
        self.assertIsNone(convert.deb_script("preinst", {"program": "<lua>", "text": b"print(1)"}))

    def test_control_file(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        good = ("Source: x\nSection: alien\nPriority: extra\nMaintainer: A <a@b.c>\n\nPackage: x\nArchitecture: amd64\n"
                "Depends: ${shlibs:Depends}\nDescription: s\n line\n .\n")
        for text, ok in ((good, True), (good.replace("Description: s", "Description: s\nPre-Depends: evil"), False)):
            with open(os.path.join(folder, "control"), "w") as f:
                f.write(text)
            if ok:
                convert._check_control(folder)
            else:
                with self.assertRaises(convert.Failure):
                    convert._check_control(folder)

    def test_shown(self):
        pkg = {"scripts": {"postinst": {"program": "/bin/sh", "text": b"echo 1"}, "prerm": {"program": "", "text": b"\x7fELF\0"}}}
        shown = convert.shown_scripts(pkg)
        self.assertEqual(shown["postinst"], "#!/bin/sh\necho 1")
        self.assertIn("can’t be shown", shown["prerm"])


class Trees(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.tree = convert.Tree(os.path.join(self.dir, "t"))
        os.makedirs(self.tree.path)

    def put(self, path, data=b"x"):
        full = os.path.join(self.tree.path, path.lstrip("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        return full

    def test_never_through_a_link(self):
        os.makedirs(os.path.join(self.dir, "elsewhere"))
        os.symlink(os.path.join(self.dir, "elsewhere"), os.path.join(self.tree.path, "usr"))
        with self.assertRaises(convert.Failure):
            self.tree.at("/usr/lib/x")
        with self.assertRaises(convert.Failure):
            self.tree.make_dirs("/usr/lib64")
        self.assertEqual(os.listdir(os.path.join(self.dir, "elsewhere")), [])

    def test_merge(self):
        self.put("/lib/a.so")
        self.put("/lib/sub/b")
        self.put("/lib/same", b"1")
        self.put("/usr/lib/same", b"2")
        self.put("/usr/lib/sub/c")
        warnings = []
        convert.merge(self.tree, "/lib", "/usr/lib", warnings)
        found = sorted(os.path.relpath(os.path.join(d, f), self.tree.path) for d, _s, fs in os.walk(self.tree.path) for f in fs)
        self.assertEqual(found, ["usr/lib/a.so", "usr/lib/same", "usr/lib/sub/b", "usr/lib/sub/c"])
        self.assertEqual(warnings, [{"id": "duplicate", "path": "/lib/same"}])
        self.assertFalse(os.path.exists(os.path.join(self.tree.path, "lib")))

    def test_with_fakeroot_deleting_waits(self):
        tree = convert.Tree(self.tree.path, state="/nowhere")
        full = self.put("/x/y")
        tree.remove(full)
        tree.make_dirs("/usr/lib64")
        self.assertTrue(os.path.exists(full))
        self.assertEqual(tree.gone, [full])
        self.assertEqual([os.path.relpath(p, tree.path) for p in tree.new], ["usr", "usr/lib64"])

    def test_libraries_get_a_link_where_the_loader_looks(self):
        self.put("/usr/lib/x86_64-linux-gnu/libcpfoo.so.1.2", elf())
        os.symlink("libcpfoo.so.1.2", os.path.join(self.tree.path, "usr/lib/x86_64-linux-gnu/libcpfoo.so.1"))
        self.put("/usr/lib/x86_64-linux-gnu/libcparm.so.1", elf(machine=183))  # for another processor
        self.put("/usr/lib/x86_64-linux-gnu/plugin/libcpplug.so", elf())  # its own folder: found by its path
        warnings = []
        with mock.patch.object(convert, "loader_dirs", return_value=({"/usr/lib64"}, {(2, 62): "/usr/lib64"})):
            convert.link_libraries(self.tree, warnings)
        links = sorted(os.listdir(os.path.join(self.tree.path, "usr/lib64")))
        self.assertEqual(links, ["libcpfoo.so.1", "libcpfoo.so.1.2"])
        self.assertEqual(os.readlink(os.path.join(self.tree.path, "usr/lib64/libcpfoo.so.1")), "../lib/x86_64-linux-gnu/libcpfoo.so.1")
        self.assertEqual(warnings, [{"id": "linked", "dir": "/usr/lib64", "n": 2}])

    def test_nothing_to_link_where_the_loader_looks_already(self):
        self.put("/usr/lib64/libcpfoo.so.1", elf())
        with mock.patch.object(convert, "loader_dirs", return_value=({"/usr/lib64"}, {(2, 62): "/usr/lib64"})):
            convert.link_libraries(self.tree, [])
        self.assertEqual(os.listdir(os.path.join(self.tree.path, "usr")), ["lib64"])

    def test_games(self):
        self.put("/usr/games/cpgame-test")
        with mock.patch.dict(os.environ, PATH="/usr/bin:/bin"):
            convert.link_games(self.tree)
        self.assertEqual(os.readlink(os.path.join(self.tree.path, "usr/bin/cpgame-test")), "../games/cpgame-test")

    def test_elf_kind(self):
        path = self.put("/x", elf(183, 2))
        self.assertEqual(convert.elf_kind(path), (2, 183))
        self.assertIsNone(convert.elf_kind(self.put("/y", b"#!/bin/sh\n")))


class Checks(unittest.TestCase):
    def setUp(self):
        fd, self.out = tempfile.mkstemp(suffix=".rpm")
        os.close(fd)
        self.addCleanup(os.unlink, self.out)
        self.pkg = {"name": "tool", "full": "1.0-1", "summary": "s", "arch": "amd64", "license": ""}
        self.managers = [registry.BY_ID["rpm"]]

    def inspect(self, needs, error=""):
        from pm.base import file_info, need
        info = file_info("tool", needs=[need(n, s) for n, s in needs], error=error)
        return mock.patch.object(registry.BY_ID["rpm"], "inspect_file", return_value=info)

    def test_newer_system(self):
        with self.inspect([("libc.so.6(GLIBC_2.99)(64bit)", "missing")], "missing"):
            _m, info = convert.check(self.out, "rpm", "deb", self.pkg, [], {}, self.managers)
        self.assertEqual(info["error"], "too_new")

    def test_conflicts(self):
        said = b"\tfile /usr/bin/ls from install of tool-1.0-1.x86_64 conflicts with file from package coreutils-9.10\n"
        with self.inspect([]), mock.patch.object(convert, "quiet", return_value=(1, said)):
            _m, info = convert.check(self.out, "rpm", "deb", self.pkg, [], {}, self.managers)
        self.assertEqual(info["error"], "conflict")
        self.assertIn("coreutils", info["detail"])

    def test_libraries_nobody_has(self):
        managers = [registry.BY_ID["apt"]]
        from pm.base import file_info
        with mock.patch.object(registry.BY_ID["apt"], "inspect_file", return_value=file_info("tool")), \
                mock.patch.object(convert, "conflicts", return_value=""):
            _m, info = convert.check(self.out, "deb", "rpm", self.pkg, ["libfoo.so.1"], {}, managers)
        self.assertEqual((info["error"], [n["name"] for n in info["needs"]]), ("missing", ["libfoo.so.1"]))

    def test_only_to_be_saved(self):
        manager, info = convert.check(self.out, "deb", "rpm", self.pkg, [], {}, self.managers)
        self.assertIsNone(manager)
        self.assertEqual((info["error"], info["arch"]), ("", "amd64"))

    def test_architectures(self):
        self.assertEqual(convert.target_arch({"arch": "amd64"}, "deb"), "x86_64")
        self.assertEqual(convert.target_arch({"arch": "all"}, "deb"), "noarch")
        self.assertEqual(convert.target_arch({"arch": "aarch64"}, "rpm"), "arm64")
        self.assertEqual(convert.target_arch({"arch": "i686"}, "rpm"), "i386")

    def test_refuses_another_processor(self):
        pkg = {"name": "tool", "arch": "arm64", "full": "1", "summary": "", "scripts": {}}
        with mock.patch.object(convert, "which", return_value="/bin/x"), \
                mock.patch.object(convert, "distro_info", return_value={}), \
                mock.patch.object(registry, "detect", return_value=self.managers), \
                mock.patch.object(convert, "read_deb", return_value=pkg), \
                mock.patch.object(convert, "host_arches", return_value={"x86_64", "noarch"}), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(convert.Failure) as caught:
                convert.convert({"path": "/x.deb", "to": "rpm"})
        self.assertEqual((caught.exception.result["error"], caught.exception.result["arch"]), ("arch", "arm64"))

    def test_tools(self):
        with mock.patch.object(convert, "which", side_effect=lambda t: None if t in ("alien", "dpkg-deb") else "/bin/x"), \
                mock.patch.object(convert, "distro_info", return_value={}), \
                mock.patch.object(registry, "detect", return_value=[]):
            with self.assertRaises(convert.Failure) as caught:
                convert.convert({"path": "/x.deb", "to": "rpm"})
        self.assertEqual(caught.exception.result, {"error": "tools", "detail": "", "missing": ["alien", "dpkg-deb"]})


class Files(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base, True)
        patcher = mock.patch.object(convert, "BASE", self.base)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_save_only_converted_files(self):
        os.makedirs(os.path.join(self.base, "w"))
        src = os.path.join(self.base, "w", "tool.rpm")
        with open(src, "w") as f:
            f.write("rpm")
        dest = os.path.join(self.base, "copy.rpm")
        self.assertEqual(convert.save({"path": src, "dest": dest}), {"path": dest})
        with open(dest) as f:
            self.assertEqual(f.read(), "rpm")
        for other in (__file__, os.path.join(self.base, "w", "..", "..", "etc", "passwd")):
            with self.assertRaises(convert.Failure):
                convert.save({"path": other, "dest": dest})

    def test_old_ones_go(self):
        old, new = os.path.join(self.base, "old"), os.path.join(self.base, "new")
        os.makedirs(os.path.join(old, "locked"))
        with open(os.path.join(old, "locked", "f"), "w") as f:
            f.write("x")
        os.chmod(os.path.join(old, "locked"), 0o500)
        os.makedirs(new)
        past = time.time() - convert.KEEP - 60
        os.utime(old, (past, past))
        convert.clean_old()
        self.assertEqual(os.listdir(self.base), ["new"])


class Backend(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(backend, "_python", "python3")  # not looked up with the fake commands
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake(self, script):
        return mock.patch.object(backend, "_wrapped", return_value=[sys.executable, "-c", script])

    def test_convert_streams_and_returns(self):
        script = ("import sys; sys.stdin.read(); print('@@STAGE unpack'); print('working'); print('\\x1b[1mbold\\x1b[0m');"
                  "print('@@RESULT {\"path\": \"/c/x.rpm\", \"system\": {\"path\": \"/bin\"}}')")
        lines, stages, procs = [], [], []
        with self.fake(script), mock.patch.dict(backend.SYSTEM, {"path": "/usr/bin"}):
            result = backend.convert("/x.deb", "rpm", False, lines.append, stages.append, procs.append)
        self.assertEqual((result["path"], lines, stages, len(procs)), ("/c/x.rpm", ["working", "bold"], ["unpack"], 1))

    def test_convert_that_stops(self):
        with self.fake("import sys; sys.stdin.read(); print('Traceback: boom')"):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                backend.convert("/x.deb", "rpm", False, lambda x: None, lambda x: None)

    def test_save(self):
        ok = subprocess.CompletedProcess([], 0, "@@RESULT {\"path\": \"/home/u/x.rpm\"}\n", "")
        bad = subprocess.CompletedProcess([], 0, "@@RESULT {\"error\": \"save\", \"detail\": \"No space left\"}\n", "")
        with mock.patch.object(backend, "run_on_host", return_value=ok):
            self.assertEqual(backend.save_converted("/c/x.rpm", "/home/u/x.rpm"), "/home/u/x.rpm")
        with mock.patch.object(backend, "run_on_host", return_value=bad), self.assertRaisesRegex(RuntimeError, "No space"):
            backend.save_converted("/c/x.rpm", "/home/u/x.rpm")

    def test_tool_steps(self):
        with mock.patch.dict(backend.SYSTEM, {"root": False, "pkexec": "/usr/bin/pkexec"}):
            steps = backend.build_tool_steps({"tools_manager": "rpm", "packages": ["alien", "dpkg"]})
            self.assertEqual(steps[0].argv, ["pkexec", "dnf", "install", "-y", "alien", "dpkg"])
            steps = backend.build_tool_steps({"tools_manager": "apt", "packages": ["alien"]})
            self.assertEqual(steps[0].argv[0], "pkexec")
            self.assertEqual(steps[0].argv[-2:], ["-y", "alien"])


def ar(members):
    out = b"!<arch>\n"
    for name, data in members:
        out += f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n".encode() + data + (b"\n" if len(data) % 2 else b"")
    return out


def tar_gz(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data, mode in files:
            info = tarfile.TarInfo(name)
            info.mode, info.uname, info.gname = mode, "root", "root"
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


TOOLS = all(shutil.which(t) for t in ("alien", "fakeroot", "dpkg-deb", "rpmbuild", "rpm"))


@unittest.skipUnless(TOOLS, "needs alien, fakeroot, dpkg-deb and rpmbuild")
class RealConversion(unittest.TestCase):
    """A .deb whose texts try to run commands while it is built, and to sneak in an install script."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.marker = os.path.join(self.dir, "PWNED")
        control = (f"Package: cptest-convert\nVersion: 1.0-1\nArchitecture: all\nMaintainer: T <t@example.org>\n"
                   f"Description: test %(touch {self.marker})\n line\n .\n %post\n %(touch {self.marker})\n"
                   f"%(touch {self.marker})\n").encode()
        postinst = b"#!/bin/sh\necho converted-postinst\n"
        deb = ar([("debian-binary", b"2.0\n"),
                  ("control.tar.gz", tar_gz([("./control", control, 0o644), ("./postinst", postinst, 0o755)])),
                  ("data.tar.gz", tar_gz([("./usr/", None, 0o755), ("./usr/share/", None, 0o755),
                                          ("./usr/share/cptest-convert/", None, 0o755),
                                          ("./usr/share/cptest-convert/a%{name}*", b"x", 0o644)]))])
        self.deb = os.path.join(self.dir, "cptest-convert_1.0-1_all.deb")
        with open(self.deb, "wb") as f:
            f.write(deb)
        patcher = mock.patch.object(convert, "BASE", os.path.join(self.dir, "converted"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_convert(self, scripts):
        with contextlib.redirect_stdout(io.StringIO()):
            return convert.convert({"path": self.deb, "to": "rpm", "scripts": scripts})

    def query(self, path, *args):
        return subprocess.run(["rpm", "-qp", "--nosignature", *args, path], capture_output=True, text=True).stdout

    def test_convert(self):
        with open(self.deb, "rb") as f:
            before = f.read()
        result = self.run_convert(False)
        out = result["path"]
        self.assertTrue(out.endswith("cptest-convert-1.0-1.noarch.rpm"), out)
        self.assertFalse(os.path.exists(self.marker), "a command in the description ran")
        self.assertEqual(self.query(out, "--scripts"), "")
        self.assertIn(f"%(touch {self.marker})", self.query(out, "--qf", "%{SUMMARY}\n%{DESCRIPTION}"))
        self.assertEqual(self.query(out, "-l").split(), ["/usr/share/cptest-convert", "/usr/share/cptest-convert/a%{name}*"])
        self.assertEqual(sorted(os.listdir(os.path.dirname(out))), [os.path.basename(out)])  # nothing else is left
        self.assertEqual(result["converted"]["scripts"], {"postinst": postinst_text()})
        with open(self.deb, "rb") as f:
            self.assertEqual(f.read(), before)  # the original is unchanged

        result = self.run_convert(True)
        self.assertTrue(result["converted"]["with_scripts"])
        self.assertIn("postinstall scriptlet", self.query(result["path"], "--scripts"))
        self.assertFalse(os.path.exists(self.marker))


def postinst_text():
    return "#!/bin/sh\necho converted-postinst\n"


if __name__ == "__main__":
    unittest.main()
