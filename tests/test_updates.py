# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tests for checking and installing updates, with sample output of the package managers. Nothing is executed.

Run:  python3 tests/test_updates.py
"""
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import backend  # noqa: E402
import updates  # noqa: E402
from pm import arch, brew, debian, devtools, flatpak, others, registry, rpmdb, snap  # noqa: E402


def program(d):
    return SimpleNamespace(**{k: d[k] for k in ("key", "source", "pkg", "name", "version", "size", "protected", "extra")})


class Base(unittest.TestCase):
    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def outputs(self, module, outputs):
        """Simulate commands: {start of the command line: output}. Records them in self.commands."""
        self.commands = []

        def fake(cmd, *_args, **_kwargs):
            line = " ".join(cmd)
            self.commands.append(line)
            return next((out for start, out in outputs.items() if line.startswith(start)), "")
        for name in ("query", "run"):
            if hasattr(module, name):
                self.patch(module, name, fake)

    def check(self, manager, system=None, fresh=False):
        found = manager.check_updates(system if system is not None else {}, fresh)
        self.assertTrue(all(u["kind"] == "update" for u in found))
        return [(u["pkg"], u["extra"]["old"], u["version"]) for u in found]

    def system(self, *managers, **facts):
        self.patch(backend, "AVAILABLE", list(managers))
        self.patch(backend, "SYSTEM", dict({"root": False, "pkexec": "/usr/bin/pkexec"}, **facts))

    def steps(self, manager, records, chosen=None):
        """Command lines for all `records`, or only for those with the given indexes."""
        all_updates = [program(r) for r in records]
        some = all_updates if chosen is None else [all_updates[i] for i in chosen]
        some = backend.complete_selection(some, all_updates)
        return [" ".join(s.argv) for s in backend.build_update_steps(some, all_updates)]


class Checking(Base):
    def test_dnf(self):
        self.outputs(rpmdb, {"dnf": "kernel|x86_64|0|7.4|1.fc44|1000|The kernel\nfoo|noarch|2|1.0|3|5|a|b\nnoise\n"})
        self.assertEqual(self.check(rpmdb.Dnf()), [("kernel.x86_64", "", "7.4-1.fc44"), ("foo.noarch", "", "2:1.0-3")])
        self.assertNotIn("--refresh", self.commands[0])
        self.check(rpmdb.Dnf(), fresh=True)
        self.assertIn("--refresh", self.commands[1])

    def test_zypper(self):
        self.outputs(rpmdb, {"zypper": '<?xml version="1.0"?>\n<stream><update-status><update-list><update name="vim" '
                             'edition="9.1-2" edition-old="9.1-1" arch="x86_64" kind="package"><summary>Vi</summary>'
                             '</update></update-list></update-status></stream>'})
        self.assertEqual(self.check(rpmdb.Zypper()), [("vim.x86_64", "9.1-1", "9.1-2")])

    def test_image_references(self):
        for ref, image in (("ostree-image-signed:docker://ghcr.io/ublue-os/bazzite:stable", "ghcr.io/ublue-os/bazzite:stable"),
                           ("ostree-unverified-registry:ghcr.io/x/y:latest", "ghcr.io/x/y:latest"),
                           ("ostree-image-signed:registry:ghcr.io/x/y:1", "ghcr.io/x/y:1"),
                           ("ostree-remote-registry:fedora:quay.io/x/y:44", "quay.io/x/y:44"), ("", "")):
            self.assertEqual(rpmdb.container_image(ref), image)

    def bazzite(self, digest, version):
        self.outputs(rpmdb, {
            "rpm-ostree status": json.dumps({"deployments": [
                {"version": "44.1", "booted": True, "container-image-reference-digest": "sha256:a",
                 "container-image-reference": "ostree-image-signed:docker://ghcr.io/ublue-os/bazzite:stable"}]}),
            "skopeo": json.dumps({"Digest": digest, "Labels": {"org.opencontainers.image.version": version}})})
        return self.check(rpmdb.RpmOstree(), {"pretty": "Bazzite"})

    def test_container_images(self):
        self.assertEqual(self.bazzite("sha256:b", "44.2"), [("system-image", "44.1", "44.2")])
        self.assertEqual(self.bazzite("sha256:a", "44.1"), [])
        self.assertEqual(self.bazzite("sha256:b", "44.1"), [])  # same version, other kind of digest

    def test_silverblue(self):
        self.outputs(rpmdb, {"rpm-ostree status": '{"deployments": [{"version": "44.1", "booted": false}]}',
                             "rpm-ostree upgrade": "AvailableUpdate:\n        Version: 44.2 (2026-12-01)\n"
                                                   "           Diff: 35 upgraded\n"})
        self.assertEqual(self.check(rpmdb.RpmOstree(), {"pretty": "Silverblue"}), [("system-image", "44.1", "44.2")])
        self.assertTrue(rpmdb.RpmOstree().restart_pending())

    def test_apt(self):
        self.outputs(debian, {"apt-get": "Inst libc6 [2.39-1] (2.39-2 Ubuntu:24.04/noble [amd64]) []\n"
                                         "Inst linux-image-6.9 (6.9 Ubuntu [amd64])\nConf libc6 (2.39-2 …)\n"
                                         "Inst libx:i386 [1] (2 Ubuntu [i386])\n"})
        self.assertEqual(self.check(debian.Apt()), [("libc6", "2.39-1", "2.39-2"), ("libx:i386", "1", "2")])

    def test_pacman_and_aur(self):
        self.patch(arch, "which", lambda *names: "/usr/bin/" + names[0])
        self.outputs(arch, {"checkupdates": "linux 6.1-1 -> 6.2-1\nfoo 1-1 -> 2-1 [ignored]\n",
                            "/usr/bin/yay": "brave-bin 1-1 -> 2-1\n"})
        self.assertEqual(self.check(arch.Pacman()), [("linux", "6.1-1", "6.2-1")])
        aur = arch.Aur().check_updates({}, False)[0]
        self.assertTrue(aur["protected"])
        self.assertEqual(aur["extra"]["command"], "yay -Sua")

    def test_pacman_without_checkupdates_is_an_error(self):
        self.patch(arch, "which", lambda *names: None)
        self.assertRaises(RuntimeError, arch.Pacman().check_updates, {}, False)

    def test_flatpak(self):
        self.outputs(flatpak, {"flatpak list": "system\nuser\nsystem\n",
                               "flatpak remote-ls --updates --system": "org.x.Y\tY\t2.0\tstable\t12.5\xa0MB\n"})
        self.assertEqual(self.check(flatpak.Flatpak()), [("org.x.Y", "", "2.0")])
        self.assertEqual(flatpak.Flatpak().check_updates({}, False)[0]["size"], 12500000)

    def test_small_distributions(self):
        self.outputs(others, {
            "apk": "busybox-1.36.1-r5 x86_64 {busybox} (GPL-2.0-only) [upgradable from: busybox-1.36.1-r4]\n",
            "xbps-install": "foo-bar-1.2_1 update x86_64 https://repo 100 50\nnew-1_1 install x86_64 https://repo 1 1\n",
            "emerge": "[ebuild     U  ] sys-apps/foo-2.0-r1:0/1::gentoo [1.0:0/1::gentoo] USE=\"x\"\n"
                      "[ebuild  N     ] dev-libs/new-1.0::gentoo  USE=\"\"\n",
            "eopkg": "nano     - Small editor\nNo packages to upgrade.\n"})
        self.assertEqual(self.check(others.Apk()), [("busybox", "1.36.1-r4", "1.36.1-r5")])
        self.assertEqual(self.check(others.Xbps()), [("foo-bar", "", "1.2_1")])
        self.assertEqual(self.check(others.Portage()), [("sys-apps/foo", "1.0", "2.0-r1")])
        self.assertEqual(self.check(others.Eopkg()), [("nano", "", "")])

    def test_universal_tools(self):
        self.outputs(snap, {"snap": "Name  Version  Rev  Size  Publisher  Notes\nfirefox  133  500  200MB  mozilla  -\n"})
        self.assertEqual(self.check(snap.Snap()), [("firefox", "", "133")])
        self.outputs(brew, {"env": json.dumps({"formulae": [{"name": "jq", "installed_versions": ["1.6"],
                                                             "current_version": "1.7", "pinned": False}],
                                               "casks": [{"name": "zed", "installed_versions": "1", "current_version": "2"}]})})
        self.assertEqual(self.check(brew.Brew()), [("jq", "1.6", "1.7"), ("cask:zed", "1", "2")])
        self.outputs(devtools, {"npm": '{"a": {"current": "1", "wanted": "1", "latest": "2"}}'})
        self.assertEqual(self.check(devtools.Npm()), [("a", "1", "2")])
        self.assertEqual(self.check(devtools.Npm(), {"npm_distro": True}), [])

    def test_failure_is_reported_and_hides_nothing(self):
        good, bad = snap.Snap(), brew.Brew()
        self.patch(good, "check_updates", lambda system, fresh: ["x"])
        self.patch(bad, "check_updates", mock.Mock(side_effect=RuntimeError("offline")))
        result = updates.check([bad, good], {}, False)
        self.assertEqual((result["updates"], result["errors"]), (["x"], {"brew": "offline"}))


def records(source, *names, **extra):
    from pm.base import update
    return [update(source, n, n, "2", "1", extra=dict({"package": n}, **extra)) for n in names]


class Installing(Base):
    def test_every_manager_can_install_what_it_lists(self):
        for m in registry.MANAGERS:
            if m.updates and m.id != "aur":
                self.system(m.id)
                for chosen in (None, [0]):
                    steps = self.steps(m, records(m.id, "a", "b", installation="user", ref="a//x"), chosen)
                    self.assertEqual(len(steps), 1, m.id)
                    self.assertEqual(steps[0].startswith("pkexec "), m.root, m.id)

    def test_dnf_and_nobara(self):
        two = records("rpm", "a", "b")
        self.system("rpm")
        self.assertEqual(self.steps("rpm", two), ["pkexec dnf upgrade -y --refresh"])
        self.assertEqual(self.steps("rpm", two, [1]), ["pkexec dnf upgrade -y b"])
        self.system("rpm", nobara=2)
        self.assertEqual(self.steps("rpm", two), ["pkexec nobara-sync cli"])
        self.assertEqual(self.steps("rpm", two, [1]), ["pkexec nobara-sync cli --package b"])
        self.system("rpm", nobara=1)
        self.assertEqual(self.steps("rpm", two, [1]), ["pkexec nobara-sync cli"])

    def test_nobara_restart(self):
        for text, expected in (("true", True), ("false", False)):
            out = 'x\nNOBARA_UPDATE_RESULT {"status": "s", "reboot_required": %s}\n' % text
            self.assertEqual(rpmdb.Dnf().needs_restart([program(records("rpm", "kernel")[0])], out), expected)

    def test_arch_is_never_partially_updated(self):
        self.system("pacman")
        self.assertEqual(self.steps("pacman", records("pacman", "a", "b"), [0]), ["pkexec pacman -Syu --noconfirm"])
        chosen = [program(records("pacman", "a")[0])]
        everything = [program(r) for r in records("pacman", "a", "b")]
        self.assertEqual(len(backend.complete_selection(chosen, everything)), 2)

    def test_steamos_keeps_its_own_updater(self):
        self.system("pacman", "flatpak", id="steamos")
        self.assertEqual([m.id for m in backend.update_managers()], ["flatpak"])

    def test_only_offered_where_the_system_can_be_updated(self):
        for expected, distro, managers in (
                (True, "nobara", ["rpm", "flatpak"]), (True, "fedora", ["rpm"]), (True, "bazzite", ["rpm-ostree", "flatpak"]),
                (True, "ubuntu", ["apt", "snap"]), (True, "linuxmint", ["apt"]), (True, "arch", ["pacman", "aur"]),
                (True, "manjaro", ["pacman"]), (True, "opensuse-leap", ["zypper"]), (True, "alpine", ["apk"]),
                (False, "nixos", ["nix", "flatpak"]), (False, "slackware", ["slackware"]),
                (False, "steamos", ["pacman", "flatpak"]), (False, "guix", ["guix", "brew"]), (False, "linux", [])):
            self.system(*managers, id=distro)
            self.assertEqual(backend.can_update_os(), expected, distro)

    def test_opensuse_variants(self):
        two = records("zypper", "a", "b")
        for distro, command in (("opensuse-leap", "pkexec zypper --non-interactive update --auto-agree-with-licenses a"),
                                ("opensuse-tumbleweed", "pkexec zypper --non-interactive dist-upgrade --auto-agree-with-licenses"),
                                ("opensuse-microos", "pkexec transactional-update --non-interactive dup")):
            self.system("zypper", id=distro)
            self.assertEqual(self.steps("zypper", two, [0]), [command])

    def test_apt_keeps_automatic_marks(self):
        self.system("apt")
        everything = self.steps("apt", records("apt", "a", "b"))[0]
        self.assertTrue(everything.endswith("upgrade --with-new-pkgs"))
        self.assertIn("--force-confold", everything)
        one = self.steps("apt", records("apt", "a", "b"), [0])[0]
        self.assertIn('apt-mark auto $auto', one)
        self.assertTrue(one.endswith(" sh a"))

    def test_flatpak_scopes(self):
        self.system("flatpak")
        both = records("flatpak", "a", installation="user", ref="a//stable") \
            + records("flatpak", "b", installation="system", ref="b//stable")
        self.assertEqual(self.steps("flatpak", both, [0]), ["flatpak update -y --noninteractive --user a//stable"])
        self.assertEqual(len(self.steps("flatpak", both)), 2)

    def test_results(self):
        self.patch(backend, "SANDBOXED", False)
        self.system("zypper")
        item = program(records("zypper", "kernel-default")[0])
        lines = []
        step = backend.Step("x", ["sh", "-c", "echo one; printf 'two\\rthree\\n'; exit 102"], [item], update=True,
                            ok_codes=(0, 102))
        result = backend.run_step(step, lines.append)
        self.assertEqual((result.ok, result.done, lines), (True, [item], ["one", "two", "three"]))
        self.assertTrue(backend.needs_restart(result))
        step.ok_codes = (0,)
        self.assertFalse(backend.run_step(step, lines.append).ok)

    def test_restart_names(self):
        for name, expected in (("kernel-core", True), ("linux", True), ("linux612", True), ("systemd", True),
                               ("linux-firmware", False), ("firefox", False), ("glib2", False)):
            self.assertEqual(snap.Snap().needs_restart([program(records("snap", name)[0])], ""), expected, name)


if __name__ == "__main__":
    unittest.main()
