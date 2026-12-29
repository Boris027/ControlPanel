# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tests that need neither GTK nor a real package manager, and change nothing on the system.

Run:  python3 tests/test_managers.py
Package managers are simulated with sample output; export/import works in throw-away home folders.
"""
import io
import json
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
from pm import arch, base, brew, debian, devtools, distrobox, nix, others, registry, rpmdb, snap  # noqa: E402

MANIFEST = "manifest.json"


def fake_run(outputs):
    """Replacement for pm.base.run: the output of the first entry whose key the command line starts with."""
    def run(cmd, timeout=120):
        return next((out for start, out in outputs.items() if " ".join(cmd).startswith(start)), "")
    return run


def prog(source, pkg, name=None, **extra):
    return SimpleNamespace(source=source, pkg=pkg, name=name or pkg, extra=extra, key=f"{source}:{pkg}", kind="app",
                           protected=False)


def entry(source, pkg, **extra):
    return backend.Entry(0, source, pkg, pkg, "1", extra, [], 0, [], "install")


class RememberedAnswer(unittest.TestCase):
    """DNF's slowest answer is only asked for again if packages changed."""
    def names(self, state, known, answer=("a.x86_64",)):
        m, asked = rpmdb.Dnf(), []

        def query(cmd, **_k):
            asked.append(cmd)
            if answer is None:
                raise RuntimeError("no")
            return "\n".join(answer)
        m.known = known
        with mock.patch.multiple(rpmdb, database_state=lambda: state, query=query):
            return m._unneeded(), len(asked), m.known

    def test_all(self):
        old = {"state": [["db", 1, 2]], "names": ["b.noarch"]}
        self.assertEqual(self.names([["db", 1, 2]], old), (["b.noarch"], 0, old))
        new = {"state": [["db", 9, 2]], "names": ["a.x86_64"]}
        self.assertEqual(self.names([["db", 9, 2]], old), (["a.x86_64"], 1, new))
        self.assertEqual(self.names(None, old), (["a.x86_64"], 1, None))
        self.assertEqual(self.names([["db", 9, 2]], old, None), ([], 1, None))  # a failure isn't remembered


class Parsers(unittest.TestCase):
    def scan(self, module, manager, outputs, which=None):
        patches = [mock.patch.object(module, "run", fake_run(outputs))]
        if which:
            patches.append(mock.patch.object(module, "which", which))
        self.system = {"family": "x"}
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return manager.scan(self.system)

    def test_apt(self):
        with mock.patch.object(debian.Apt, "_owners", lambda self: {}):
            items = self.scan(debian, debian.Apt(), {
                "dpkg-query": "bash\t5.2\t1500\tyes\trequired\tii \tshell\nfoo:amd64\t1.0\t200\tno\toptional\tii \tFoo\n"
                              "gone\t1\t1\tno\toptional\trc \tx\nodd\t1\t\tno\toptional\tii \tno size\n",
                "apt-get -s autoremove": "Remv foo:amd64 [1.0]\nRemv bash [5.2]\n"})
        self.assertEqual([(i["pkg"], i["protected"], i["size"]) for i in items],
                         [("bash", True, 1500 * 1024), ("foo:amd64", False, 200 * 1024), ("odd", False, 0)])
        self.assertEqual([i["key"] for i in debian.Apt().scan_unused(items, {})], ["unused:apt:foo:amd64"])
        self.assertEqual(debian.Apt().parse_preview("Remv a [1]\nRemv b:amd64 [2]"),
                         [("a", "dependent"), ("b:amd64", "dependent")])

    def pacman(self, helper):
        arch._cache.clear()
        with tempfile.TemporaryDirectory() as local, mock.patch.object(arch, "LOCAL", local):
            os.makedirs(f"{local}/gtk4-demos-1:4.14-1")
            items = self.scan(arch, arch.Pacman(), {
                "pacman -Qmq": "yay-bin\n", "pacman -Qdtq": "libx\nyay-bin\n",
                "pacman -Qi": "Name            : bash\nInstalled Size  : 1.50 MiB\n\nName            : yay-bin\n"
                              "Version         : 12-1\n\nName : libx\nInstalled Size : 5.00 KiB\n"},
                lambda *n: helper if "yay" in n else "/usr/bin/pacman")
            return items, arch.Aur().scan({})

    def test_pacman_and_aur(self):
        repo, aur = self.pacman("/usr/bin/yay")
        self.assertEqual([i["pkg"] for i in repo], ["bash", "libx"])
        self.assertEqual([i["key"] for i in aur], ["aur:yay-bin"])
        self.assertEqual([i["pkg"] for i in arch.Pacman().scan_unused(repo, {})], ["libx"])
        self.assertEqual([i["source"] for i in arch.Aur().scan_unused(aur, {})], ["aur"])
        self.assertEqual(arch._pkg_of("gtk4-demos-1:4.14-1"), "gtk4-demos")

    def test_pacman_keeps_aur_packages_without_a_helper(self):
        self.assertEqual([i["pkg"] for i in self.pacman(None)[0]], ["bash", "yay-bin", "libx"])

    def test_rpm_survives_odd_values(self):
        with mock.patch.object(rpmdb, "launcher_owners", lambda: {"code.x86_64": {"Name": "Visual Studio Code"}}):
            items = self.scan(rpmdb, rpmdb.Dnf(), {
                "rpm -qa": "code\tx86_64\t(none):1.0-1\t500\t9\tEditor\nodd\tnoarch\t1:2-3\t(none)\t(none)\tOdd\n"})
        self.assertEqual([(i["name"], i["kind"], i["version"], i["size"]) for i in items],
                         [("Visual Studio Code", "app", "1.0-1", 500), ("odd", "package", "1:2-3", 0)])

    def test_rpm_launchers_are_asked_in_one_call(self):
        calls = []

        def run(cmd, timeout=120):
            calls.append(cmd)
            return "foo.x86_64\nfile /b.desktop is not owned by any package\n"
        with mock.patch.object(rpmdb, "glob", SimpleNamespace(glob=lambda *a, **k: ["/a.desktop", "/b.desktop"])), \
                mock.patch.object(rpmdb, "desktop_apps", lambda paths: {p: {"Name": p} for p in paths}), \
                mock.patch.object(rpmdb, "run", run):
            self.assertEqual(list(rpmdb.launcher_owners()), ["foo.x86_64"])
        self.assertEqual(len(calls), 1)

    def test_dnf_and_zypper_previews(self):
        text = "Removing:\n foo x86_64 1\nRemoving dependent packages:\n bar x86_64 1\n\nTransaction Summary:\n x\n"
        self.assertEqual(rpmdb.Dnf().parse_preview(text), [("foo", "target"), ("bar", "dependent")])
        text = "The following 2 packages are going to be REMOVED:\n  foo bar\n\n2 packages to remove.\n"
        self.assertEqual([n for n, _r in rpmdb.Zypper().parse_preview(text)], ["foo", "bar"])

    def test_brew(self):
        items = self.scan(brew, brew.Brew(), {
            "env HOMEBREW_NO_AUTO_UPDATE=1 brew info": json.dumps({
                "formulae": [{"name": "jq", "installed": [{"version": "1.7", "time": 5, "installed_on_request": True}]},
                             {"name": "oniguruma", "installed": [{"version": "6", "installed_on_request": False}]}],
                "casks": [{"token": "x-app", "name": ["X App"], "installed": "2.0"}]}),
            "env HOMEBREW_NO_AUTO_UPDATE=1 brew autoremove": "==> Would autoremove 1 unneeded formula:\noniguruma\n"},
            lambda *n: "/home/linuxbrew/.linuxbrew/bin/brew")
        self.assertEqual([(i["pkg"], i["kind"]) for i in items],
                         [("jq", "app"), ("oniguruma", "package"), ("cask:x-app", "app")])
        self.assertEqual([i["pkg"] for i in brew.Brew().scan_unused(items, {})], ["oniguruma"])
        self.assertEqual(brew.Brew().install_paths(items[0]), ["/home/linuxbrew/.linuxbrew/Cellar/jq"])

    def test_nix(self):
        listing = {"hello": {"storePaths": ["/nix/store/abc-hello-2.12"], "originalUrl": "flake:nixpkgs",
                             "attrPath": "legacyPackages.x86_64-linux.hello"}}
        for elements, remove in ((listing, "hello"), (list(listing.values()), "/nix/store/abc-hello-2.12")):
            with mock.patch.object(nix.Nix, "_uses_env", lambda self: False):
                it = self.scan(nix, nix.Nix(), {"nix --extra": json.dumps({"elements": elements})})[0]
            self.assertEqual((it["name"], it["version"], it["extra"]["remove"]), ("hello", "2.12", remove))
        with mock.patch.object(nix.Nix, "_uses_env", lambda self: True):  # must never call "nix profile"
            it = self.scan(nix, nix.Nix(), {"nix-env -q": "hello-2.12\n"})[0]
        self.assertEqual((it["name"], it["extra"]["remove"]), ("hello", "hello-2.12"))
        self.assertTrue(self.system["nix_env"])

    def test_developer_tools(self):
        outputs = {
            "pipx list": json.dumps({"venvs": {"black": {"metadata": {"main_package": {
                "package": "black", "package_or_url": "black", "package_version": "24", "apps": ["black"]}}},
                "mine": {"metadata": {"main_package": {"package": "mine", "package_or_url": "/src/mine"}}}}}),
            "uv tool dir": "/u/tools\n", "uv tool list": "No tools installed\nruff v0.4.1\n- ruff\n",
            "cargo install --list": "ripgrep v14.1.0:\n    rg\nfd-find v9.0.0 (/src/fd):\n    fd\n",
            "npm prefix": "/proc\n",  # exists and is never writable
            "npm ls": json.dumps({"dependencies": {"npm": {"version": "10"}, "typescript": {"version": "5"}}})}
        items = self.scan(devtools, devtools.Pipx(), outputs)
        self.assertEqual([(i["pkg"], i["extra"]["local"]) for i in items], [("black", False), ("mine", True)])
        self.assertEqual([(i["pkg"], i["version"]) for i in devtools.Uv().scan({})], [("ruff", "0.4.1")])
        self.assertEqual([(i["pkg"], i["extra"]["bins"], i["extra"]["local"]) for i in devtools.Cargo().scan({})],
                         [("ripgrep", ["rg"], False), ("fd-find", ["fd"], True)])
        self.assertEqual([(i["pkg"], i["protected"]) for i in devtools.Npm().scan(self.system)],
                         [("npm", True), ("typescript", False)])

    def test_distrobox_and_snap(self):
        items = self.scan(distrobox, distrobox.Distrobox(), {
            "distrobox list": "ID | NAME | STATUS | IMAGE\nab12 | arch | Up 2 hours | docker.io/library/archlinux:latest\n"})
        self.assertEqual((items[0]["pkg"], items[0]["extra"]["image"]), ("arch", "docker.io/library/archlinux:latest"))
        items = self.scan(snap, snap.Snap(), {
            "snap list": "Name Version Rev Tracking Publisher Notes\ncode 1 2 latest/stable vscode classic\n"
                         "core22 1 2 latest/stable canonical base\ncorectrl 1 2 latest/stable me -\n"})
        self.assertEqual([(i["pkg"], i["extra"]["classic"]) for i in items], [("code", True), ("corectrl", False)])

    def test_xbps(self):
        with mock.patch.object(others, "desktop_apps", lambda paths: {p: {"Name": "Vim"} for p in paths}):
            items = self.scan(others, others.Xbps(), {
                "xbps-query -l": "ii vim-gtk-9.0.1_1   Vi improved\nii glibc-2.38_2   libc\n",
                "xbps-query -o": "vim-gtk-9.0.1_1: /usr/share/applications/vim.desktop (regular file)\n",
                "xbps-query -O": "vim-gtk-9.0.1_1\n"})
        self.assertEqual([(i["pkg"], i["name"], i["version"], i["kind"], i["protected"]) for i in items],
                         [("vim-gtk", "Vim", "9.0.1_1", "app", False), ("glibc", "glibc", "2.38_2", "package", True)])
        self.assertEqual([i["pkg"] for i in others.Xbps().scan_unused(items, {})], ["vim-gtk"])

    def test_portage(self):
        for text, want in (("firefox-125.0.1-r1", ("firefox", "125.0.1-r1")), ("gtk+-3.24.41", ("gtk+", "3.24.41"))):
            self.assertEqual(others._VER.match(text).groups(), want)
        with tempfile.TemporaryDirectory() as vdb, mock.patch.object(others, "VDB", vdb):
            for slot in ("3.11.9", "3.12.3"):
                os.makedirs(f"{vdb}/dev-lang/python-{slot}")
                with open(f"{vdb}/dev-lang/python-{slot}/SIZE", "w") as f:
                    f.write("1000\n")
            items = others.Portage().scan({})
            self.assertEqual({i["pkg"] for i in items}, {"dev-lang/python"})
            self.assertEqual(len({i["key"] for i in items}), 2)
            self.assertEqual(others.Portage().install_paths(dict(items[0], name="Launcher Title")), [])

    def test_apk(self):
        with tempfile.NamedTemporaryFile("w", suffix="installed") as f, mock.patch.object(others, "APK_DB", f.name):
            f.write("P:musl\nV:1.2\nT:libc\nI:600000\n\nP:curl\nV:8.0\nT:url tool\nI:1000\nF:usr/bin\nR:curl\n\n")
            f.flush()
            self.assertEqual([(i["pkg"], i["size"], i["protected"]) for i in others.Apk().scan({})],
                             [("musl", 600000, True), ("curl", 1000, False)])
            self.assertEqual([r["files"] for r in others.Apk()._records()], [[], ["/usr/bin/curl"]])


class Commands(unittest.TestCase):
    def setUp(self):
        backend.SYSTEM.clear()
        backend.SYSTEM.update(root=False, pkexec="/usr/bin/pkexec")
        backend.AVAILABLE[:] = [m.id for m in registry.MANAGERS]

    def remove(self, *items, data=None):
        return [s.argv for s in backend.build_steps(items, data)]

    def install(self, *entries):
        return [s.argv for s in backend.build_install_steps(entries)]

    def test_every_manager_is_complete(self):
        self.assertEqual(len(registry.BY_ID), len(registry.MANAGERS))
        for m in registry.MANAGERS:
            self.assertTrue(m.label and m.icon, m.id)
            self.assertTrue(not m.programs or m.remove_cmd or type(m).steps is not base.Manager.steps, m.id)

    def test_uninstall(self):
        self.assertEqual(self.remove(prog("apt", "foo"), prog("rpm", "a.x86_64", package="a"), prog("rpm", "b.noarch")),
                         [["pkexec", "dnf", "remove", "-y", "--setopt=clean_requirements_on_remove=True", "a.x86_64", "b.noarch"],
                          ["pkexec", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "remove", "-y", "--auto-remove", "foo"]])
        self.assertEqual(self.remove(prog("aur", "yay-bin")), [["pkexec", "pacman", "-Rs", "--noconfirm", "yay-bin"]])
        self.assertEqual(self.remove(prog("brew", "jq")), [["env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew", "uninstall",
                                                            "--formula", "jq"]])
        npm = self.remove(prog("npm", "a", root=False), prog("npm", "b", root=True))
        self.assertEqual([a[0] for a in npm], ["npm", "pkexec"])
        # An AppImage in a folder of the administrator: all of those in one password prompt, the others without one.
        images = self.remove(prog("appimage", "/opt/a", files=["/opt/a"], root=True), prog("appimage", "~/b", files=["~/b"]),
                             prog("appimage", "/opt/c", files=["/opt/c", "~/c.desktop"], root=True))
        self.assertEqual(images, [["rm", "-f", "--", "~/b"], ["pkexec", "rm", "-f", "--", "/opt/a", "/opt/c", "~/c.desktop"]])
        backend.SYSTEM["root"] = True
        self.assertEqual(self.remove(prog("snap", "x"))[0][0], "snap")

    def test_flatpak_deletes_data_only_where_asked(self):
        a, b = prog("flatpak", "org.A", installation="user"), prog("flatpak", "org.B", installation="user")
        cmds = self.remove(a, b, data={a.key: ["/x"]})
        self.assertIn(["flatpak", "uninstall", "-y", "--noninteractive", "--user", "--delete-data", "org.A"], cmds)
        self.assertIn(["flatpak", "uninstall", "-y", "--noninteractive", "--user", "org.B"], cmds)

    def test_flatpak_asks_the_administrator_only_when_polkit_refused(self):
        def attempts(item, output, clean=False):
            calls = []

            def run(argv, timeout=None, input=None):
                calls.append(argv[0])
                return SimpleNamespace(returncode=1 if argv[0] != "pkexec" else 0, stdout="", stderr=output)

            steps = backend.build_clean_steps([item]) if clean else backend.build_steps([item])
            with mock.patch.object(backend, "run_on_host", run):
                ok = [backend.run_step(s).ok for s in steps]
            return calls, ok

        refused = "error: Flatpak system operation Uninstall not allowed for user"
        system = prog("flatpak", "org.A", installation="system")
        self.assertEqual(attempts(system, refused), (["flatpak", "pkexec"], [True]))
        self.assertEqual(attempts(system, refused, clean=True), (["flatpak", "pkexec"], [True]))
        self.assertEqual(attempts(system, "error: org.B needs it")[0], ["flatpak"])  # another reason: no password prompt
        self.assertEqual(attempts(prog("flatpak", "org.A", installation="user"), refused)[0], ["flatpak"])
        update = SimpleNamespace(source="flatpak", pkg="org.A", key="u", protected=False, extra={"installation": "system",
                                                                                                  "ref": "org.A//stable"})
        self.assertFalse(any(s.root_retry for s in backend.build_update_steps([update], [update])))  # automatic: never asks

    def test_snap_purges_only_where_asked(self):
        a, b, c = (prog("snap", n) for n in "abc")
        cmds = self.remove(a, b, c, data={a.key: ["/x"], b.key: ["/x"]})
        self.assertEqual(cmds[0], ["pkexec", "snap", "remove", "c"])
        self.assertIn("--purge", cmds[1][3])
        self.assertEqual(cmds[1][-2:], ["a", "b"])

    def test_successful_command_that_removed_nothing(self):
        step = backend.build_steps([prog("portage", "a/b")])[0]
        out = SimpleNamespace(returncode=0, stdout=">>> No packages selected for removal by depclean", stderr="")
        with mock.patch.object(backend, "run_on_host", lambda argv: out):
            res = backend.run_step(step)
        self.assertEqual((res.ok, res.done), (False, []))

    def test_install(self):
        self.assertEqual(self.install(entry("rpm", "a.x86_64", package="a")), [["pkexec", "dnf", "install", "-y", "a"]])
        self.assertEqual(self.install(entry("flatpak", "org.X", installation="user", origin="flathub")),
                         [["flatpak", "install", "-y", "--noninteractive", "--or-update", "--user", "flathub", "org.X"]])
        self.assertEqual(self.install(entry("snap", "code", classic=True)), [["pkexec", "snap", "install", "--classic", "code"]])
        self.assertEqual(self.install(entry("brew", "x", tap="me/tools"))[0][-1], "me/tools/x")
        self.assertEqual(self.install(entry("nix", "hello-1", attr="hello"))[0][-1], "nixpkgs#hello")
        backend.SYSTEM.update(nix_env=True, npm_root=True)
        self.assertEqual(self.install(entry("nix", "hello"))[0][0], "nix-env")
        self.assertEqual(self.install(entry("npm", "@vue/cli"))[0][0], "pkexec")

    def test_one_unknown_package_does_not_stop_the_others(self):
        # A fake installer that refuses any transaction containing "bad".
        cmd = ["sh", "-c", 'for p in "$@"; do [ "$p" = bad ] && exit 1; done; exit 0', "sh"]
        names = ["a", "bad", "c"]
        step = backend.Step("x", backend._install_argv(cmd, names), [prog("apt", n) for n in names], names)
        with mock.patch.object(backend, "SANDBOXED", False):
            res = backend.run_step(step)
        self.assertFalse(res.ok)
        self.assertEqual([i.pkg for i in res.done], ["a", "c"])

    def test_hostile_names_from_an_import_file_are_never_installed(self):
        bad = [entry("rpm", "--setopt=x=1"), entry("rpm", "x", package="/tmp/evil.rpm"), entry("apt", "foo-"),
               entry("apt", "-oAPT::x"), entry("pacman", "https://evil/x.pkg"), entry("rpm", "@group"),
               entry("npm", "user/repo"), entry("npm", "git+https://x"), entry("flatpak", "x", origin="--from"),
               entry("distrobox", "a", image="$(reboot)"), entry("snap", "a b"), entry("portage", "../x"),
               entry("rpm", "x", package=["list"]), entry("cargo", "x", local=True), entry("nix", "x", attr="a;b"),
               entry("slackware", "x"), entry("aur", "x"), entry("apt", "a\nb")]
        good = [entry("rpm", "gcc-c++"), entry("apt", "g++"), entry("brew", "python@3.12"), entry("npm", "@vue/cli"),
                entry("portage", "app-editors/vim"), entry("flatpak", "org.gimp.GIMP", origin="flathub")]
        backend.set_import_status(bad + good, [])
        self.assertEqual([e.pkg for e in bad if e.status != "manual"], [])
        self.assertEqual([e.pkg for e in good if e.status != "install"], [])

    def test_import_status(self):
        backend.AVAILABLE[:] = ["rpm", "brew"]
        es = [entry("brew", "jq"), entry("brew", "fd"), entry("apt", "vim"), entry("rpm", "code.aarch64", package="code")]
        backend.set_import_status(es, [prog("brew", "fd"), prog("rpm", "code.x86_64", package="code")])
        self.assertEqual([e.status for e in es], ["install", "installed", "unavailable", "installed"])

    def test_commands_get_a_predictable_environment(self):
        with mock.patch.object(backend, "SANDBOXED", False), mock.patch.dict(os.environ, {"LANGUAGE": "es", "LC_ALL": "es_ES"}):
            out = backend.run_on_host(["sh", "-c", 'echo "$LC_ALL[$LANGUAGE]"; cat']).stdout
        self.assertEqual(out, "C.UTF-8[]\n")


class HomeFolder(unittest.TestCase):
    """Everything here runs in separate processes whose $HOME is a temporary folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)

    def home(self, name):
        os.makedirs(f"{self.tmp}/{name}", exist_ok=True)
        return f"{self.tmp}/{name}"

    def write(self, path, text="x"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def run_script(self, home, script, payload=None):
        p = subprocess.run([sys.executable, "-"], input=backend.bundle(script, payload), capture_output=True,
                           text=True, env=dict(os.environ, HOME=home))
        self.assertTrue(p.stdout, p.stderr)
        return json.loads(p.stdout)

    def transfer(self, home, **payload):
        return self.run_script(home, "transfer.py", payload)

    def record(self, source, pkg, **extra):
        return {"key": pkg, "source": source, "pkg": pkg, "name": pkg, "version": "1", "kind": "app", "summary": "",
                "extra": extra}

    def test_scanner_runs(self):
        data = self.run_script(self.home("h"), "scanner.py")
        self.assertEqual(set(data), {"system", "managers", "items", "errors", "unneeded"})
        self.assertEqual(data["errors"], {})

    def test_locator_uses_the_package_name_and_spares_shared_folders(self):
        h = self.home("h")
        for d in (".config/Code", ".config/systemd", ".local/share/flatpak"):
            self.write(f"{h}/{d}/f")
        os.symlink("/etc", f"{h}/.cache")
        it = dict(self.record("rpm", "code.x86_64", package="code"), name="Visual Studio Code")
        shared = [self.record("brew", n) for n in ("systemd", "flatpak")]
        res = self.run_script(h, "locator.py", [it] + shared)
        self.assertEqual([d["path"] for d in res["code.x86_64"]["data"]], [f"{h}/.config/Code"])
        self.assertEqual(res["systemd"]["data"] + res["flatpak"]["data"], [])

    def test_data_is_found_when_home_is_behind_a_symlink(self):  # Bazzite, Silverblue: /home -> /var/home
        self.write(f"{self.home('var')}/me/.config/foo/f")
        os.symlink("var", f"{self.tmp}/home")
        res = self.run_script(f"{self.tmp}/home/me", "locator.py", [self.record("brew", "foo")])
        self.assertEqual([d["path"] for d in res["foo"]["data"]], [f"{self.tmp}/home/me/.config/foo"])

    def test_export_and_import(self):
        a, b = self.home("a"), self.home("b")
        top = f"{a}/.var/app/org.x.Y"
        self.write(f"{top}/config/a.txt", "hello")
        os.link(f"{top}/config/a.txt", f"{top}/config/hardlink.txt")
        os.symlink("config/a.txt", f"{top}/link")
        os.symlink("/etc/passwd", f"{top}/evil")
        os.mkfifo(f"{top}/pipe")
        self.write(f"{top}/cache/big")
        image = self.write(f"{a}/Downloads/Tool.AppImage", "binary")
        res = self.transfer(a, mode="export", with_data=True, path=f"{a}/out", items=[
            self.record("flatpak", "org.x.Y", installation="user"), self.record("appimage", image, files=[image])])
        self.assertEqual((res["path"], res["entries"], res["skipped"]), (f"{a}/out.cpbackup", 2, 1))
        self.assertEqual(os.stat(res["path"]).st_mode & 0o077, 0, "the file may contain logins: owner only")

        manifest = self.transfer(b, mode="inspect", path=res["path"])
        self.assertEqual([(e["data"], e["files"]) for e in manifest["entries"]],
                         [([".var/app/org.x.Y"], []), ([], ["Tool.AppImage"])])
        done = self.transfer(b, mode="restore", path=res["path"], data=[0], files=[1])
        self.assertEqual(done, {"restored": 4, "skipped": 1})
        top = f"{b}/.var/app/org.x.Y"
        for f in ("config/a.txt", "config/hardlink.txt", "link"):
            with open(f"{top}/{f}") as fh:
                self.assertEqual(fh.read(), "hello")
        self.assertEqual(sorted(os.listdir(top)), ["config", "link"])
        self.assertTrue(os.access(f"{b}/Applications/Tool.AppImage", os.X_OK))

    def test_a_different_appimage_is_not_overwritten(self):
        a, b = self.home("a"), self.home("b")
        image = self.write(f"{a}/T.AppImage", "new one")
        out = self.transfer(a, mode="export", with_data=False, path=f"{a}/o.cpbackup",
                            items=[self.record("appimage", image, files=[image])])["path"]
        self.write(f"{b}/Applications/T.AppImage", "old")
        for _i in range(2):
            self.transfer(b, mode="restore", path=out, data=[], files=[0])
        self.assertEqual(sorted(os.listdir(f"{b}/Applications")), ["T (2).AppImage", "T.AppImage"])

    def backup(self, entries, members):
        path = f"{self.tmp}/crafted.cpbackup"
        with tarfile.open(path, "w:gz") as tar:
            def add(name, data=b"", **attrs):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                for k, v in attrs.items():
                    setattr(info, k, v)
                tar.addfile(info, io.BytesIO(data))
            add(MANIFEST, json.dumps({"format": 1, "entries": entries}).encode())
            for name, data, attrs in members:
                add(name, data, **attrs)
        return path

    def test_hostile_backup_cannot_leave_the_program_folder(self):
        h = self.home("h")
        os.makedirs(f"{h}/.config/ok")
        os.symlink(self.home("outside"), f"{h}/.config/ok/existing")
        link = {"type": tarfile.SYMTYPE}
        e = {"source": "flatpak", "pkg": "a", "name": "a", "files": ["../../x.AppImage", "run.sh"],
             "data": [".config/ok", ".ssh", ".config", ".config/ok/../../.bashrc", ".config/systemd"]}
        path = self.backup([e], [
            ("data/0/.config/ok/fine", b"1", {}), ("data/0/.ssh/authorized_keys", b"x", {}),
            ("data/0/.config/other", b"x", {}), ("data/0/.config/ok/../../.bashrc", b"x", {}),
            ("data/0/.config/systemd/user/x.service", b"x", {}), ("data/0/.config/ok/existing/f", b"x", {}),
            ("data/0/.config/ok/up", b"", dict(link, linkname="../..")), ("data/0/.config/ok/up/f", b"x", {}),
            ("data/0/.config/ok/abs", b"", dict(link, linkname="/etc")),
            ("files/0/../../x.AppImage", b"x", {}), ("files/0/run.sh", b"x", {}), ("data/7/.config/ok/f", b"x", {})])
        self.transfer(h, mode="restore", path=path, data=[0], files=[0])
        found = sorted(os.path.relpath(os.path.join(r, f), h) for r, d, fs in os.walk(h) for f in fs + d)
        self.assertEqual(found, [".config", ".config/ok", ".config/ok/existing", ".config/ok/fine", ".config/ok/up",
                                 ".config/ok/up/f"])
        self.assertFalse(os.path.islink(f"{h}/.config/ok/up"))
        self.assertEqual(os.listdir(f"{self.tmp}/outside"), [])

    def test_damaged_files_give_a_readable_error(self):
        h = self.home("h")
        for path in (self.write(f"{h}/a.cpbackup", "not a tar"), self.backup([{"source": 1}], [])):
            self.assertIn("export file", self.transfer(h, mode="inspect", path=path)["error"])


if __name__ == "__main__":
    unittest.main()
