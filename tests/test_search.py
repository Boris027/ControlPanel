# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tests for finding and installing new programs, with real output of the package managers. Nothing is executed.

Run:  python3 tests/test_search.py
"""
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import backend  # noqa: E402
import search  # noqa: E402
from pm import arch, brew, debian, flatpak, nix, others, registry, rpmdb, snap  # noqa: E402
from pm.base import best_matches, rank  # noqa: E402

MACHINE = os.uname().machine


class Base(unittest.TestCase):
    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def outputs(self, module, outputs):
        """Simulate commands: {start of the command line: output or exception}."""
        self.commands = []

        def fake(cmd, *_args, **_kwargs):
            line = " ".join(cmd)
            self.commands.append(line)
            out = next((out for start, out in outputs.items() if line.startswith(start)), "")
            if isinstance(out, Exception):
                raise out
            return out
        for name in ("query", "run"):
            if hasattr(module, name):
                self.patch(module, name, fake)

    def find(self, manager, *words, system=None):
        self.found = manager.search(list(words), system or {})
        self.assertTrue(all(r["kind"] == "available" and r["source"] == manager.id for r in self.found))
        return [(r["pkg"], r["version"]) for r in self.found]

    def command(self, n=0, **system):
        """The command that installs search result `n`."""
        self.patch(backend, "SYSTEM", dict({"root": False, "pkexec": "/usr/bin/pkexec"}, **system))
        steps = backend.build_get_steps(SimpleNamespace(**self.found[n]))
        return " ".join(steps[0].argv)


class Ranking(unittest.TestCase):
    def test_order(self):
        rows = [("gimp-help", ""), ("libgimp", ""), ("foo", "Plugin for GIMP"), ("gimp", ""), ("gimp-devel", ""), ("bar", "")]
        self.assertEqual([r[0] for r in best_matches(["gimp"], rows)], ["gimp", "gimp-help", "gimp-devel", "libgimp", "foo"])

    def test_words(self):
        self.assertEqual(rank(["visual", "studio", "code"], "", "Visual Studio Code"), 0)
        self.assertEqual(rank(["video", "editor"], "A video and audio editor", "foo"), 4)
        self.assertIsNone(rank(["video", "editor"], "A video player", "foo"))
        self.assertIsNone(rank(["gimp"], "", "Downloader", "io.big.importer"))

    def test_debug_packages_and_duplicates(self):
        self.assertEqual(best_matches(["vlc"], [("vlc", "a"), ("vlc", "b"), ("vlc-debuginfo", ""), ("vlc-dbg", "")]), [("vlc", "a")])


class Searching(Base):
    def test_dnf(self):
        self.outputs(rpmdb, {"dnf": f"steam|i686|0|1.0|3|5|fusion|Launcher\nvlc|src|1|3.0|2|9|main|Player\nvlc|i686|1|3.0|2|9|main|Player\n"
                                    f"vlc|{MACHINE}|1|3.0|2|190|main|Player|with a bar\n"})
        self.assertEqual(self.find(rpmdb.Dnf(), "vlc"), [(f"vlc.{MACHINE}", "1:3.0-2")])
        self.assertEqual((self.found[0]["size"], self.found[0]["summary"]), (190, "Player|with a bar"))
        self.assertEqual(self.command(), "pkexec dnf install -y vlc")
        self.assertEqual(self.find(rpmdb.Dnf(), "steam"), [("steam.i686", "1.0-3")])  # exists as 32-bit only

    def test_zypper(self):
        plain = ('<?xml version="1.0"?>\n<stream><search-result><solvable-list><solvable status="not-installed" name="htop" '
                 'summary="Viewer" kind="package"/></solvable-list></search-result></stream>')
        detail = plain.replace('summary="Viewer"', f'edition="3.5-1" arch="{MACHINE}" repository="Oss"')
        base = "zypper --non-interactive --no-refresh --xmlout search -t package"
        self.outputs(rpmdb, {base + " -s": detail, base: plain})
        self.assertEqual(self.find(rpmdb.Zypper(), "htop"), [(f"htop.{MACHINE}", "3.5-1")])
        self.assertIn("pkexec zypper --non-interactive install", self.command(id="opensuse-tumbleweed"))
        self.assertIn("transactional-update --non-interactive pkg install htop", self.command(id="opensuse-microos"))

    def test_rpm_ostree(self):
        self.patch(rpmdb, "which", lambda *names: None)
        self.outputs(rpmdb, {"rpm -qa": "firefox\nbash\n",
                             "rpm-ostree search": "\n===== Name Matched =====\nfirefox : Browser\nfirefox-x : Other\n"})
        self.assertEqual([p for p, _v in self.find(rpmdb.RpmOstree(), "firefox")], ["firefox", "firefox-x"])
        self.assertEqual([r["extra"]["in_system"] for r in self.found], [True, False])
        self.assertEqual(self.command(1), "pkexec rpm-ostree install --idempotent firefox-x")
        self.assertFalse(rpmdb.RpmOstree().can_search({"layering_locked": True}))

    def test_apt(self):
        self.outputs(debian, {"apt-cache search": "htop - interactive processes viewer\nhtop-local - not in a repository\n",
                              "apt-cache show": "Package: htop\nVersion: 3.4-5\nFilename: pool/h.deb\nSize: 171412\nDescription: x\n more"
                                                "\n\nPackage: htop-local\nVersion: 1\n"})
        self.assertEqual(self.find(debian.Apt(), "htop"), [("htop", "3.4-5")])
        self.assertTrue(self.command().startswith("pkexec sh -c apt-get -q update; "))
        self.assertIn("install --no-remove", self.command())

    def test_pacman(self):
        self.outputs(arch, {"pacman -Ss": "extra/htop 3.5-1 [installed]\n    Viewer\nextra/vlc 3.0-5 (group)\n    Player\n"})
        self.assertEqual(self.find(arch.Pacman(), "player"), [("vlc", "3.0-5")])
        self.assertEqual(self.command(), "pkexec pacman -S --needed --noconfirm vlc")
        self.assertFalse(arch.Pacman().can_search({"id": "steamos"}))
        self.assertTrue(arch.Pacman().install_hint("error: failed retrieving file 'x' from y : 404"))

    def test_aur(self):
        hit = {"Name": "spotify", "Version": "1-1", "Description": "Music", "PackageBase": "spotify", "NumVotes": 5, "OutOfDate": 1}
        more = dict(hit, Name="spotify-x", PackageBase="spotify-x", NumVotes=99)
        self.patch(arch.Aur, "_ask", staticmethod(lambda path: {"results": [more, hit]}))
        self.assertEqual(self.find(arch.Aur(), "spotify"), [("spotify", "1-1"), ("spotify-x", "1-1")])
        self.assertEqual(self.command(aur_helper="yay"), "yay -Sa --noconfirm --needed --sudo pkexec spotify")  # never as root
        self.assertIn("--skipreview", self.command(aur_helper="paru"))
        self.assertTrue(arch.Aur().can_search({"id": "arch", "aur_helper": "paru"}))
        for system in ({"aur_helper": ""}, {"aur_helper": "trizen"}, {"aur_helper": "yay", "root": True}):
            self.assertFalse(arch.Aur().can_search(system))

    def test_aur_too_many(self):
        asked = []

        def ask(path):
            asked.append(path)
            return {"error": "Too many package results.", "results": []} if path.startswith("search") else {"results": []}
        self.patch(arch.Aur, "_ask", staticmethod(ask))
        self.assertEqual(self.find(arch.Aur(), "py"), [])
        self.assertEqual(asked[-1], "info?arg[]=py")

    def test_flatpak(self):
        self.patch(flatpak, "mtime", lambda path: 9e12)
        row = "\t".join
        self.outputs(flatpak, {
            "flatpak remotes": "flathub\tF\thttps://dl.flathub.org/repo/\tsystem\t-\nflathub\tF\tx\tuser\t-\nown\t-\tx\tuser,no-gpg-verify\t-\n",
            "flatpak remote-ls --app --system": row(["org.vlc.VLC", "VLC", "Player", "3.0", "beta", "58,1 MB", "flathub", ""]) + "\n"
            + row(["org.vlc.VLC", "VLC", "Player", "3.0", "stable", "58,1 MB", "flathub", ""]) + "\n"
            + row(["org.vlc.Old", "VLC old", "Player", "1", "stable", "1 MB", "flathub", "eol=gone"]) + "\n"
            + row(["org.vlc.BaseApp", "VLC base", "", "1", "stable", "1 MB", "flathub", ""]),
            "flatpak remote-ls --app --user": row(["x.vlc.Own", "VLC own", "", "", "stable", "1 MB", "own", ""]) + "\n"
            + row(["org.vlc.VLC", "VLC", "Player", "3.0", "stable", "1 MB", "flathub", ""])})
        self.assertEqual(self.find(flatpak.Flatpak(), "vlc"), [("org.vlc.VLC", "3.0"), ("org.vlc.VLC", "3.0"), ("x.vlc.Own", "stable")])
        self.assertEqual([r["extra"]["branch"] for r in self.found], ["stable", "beta", "stable"])
        self.assertEqual(len({r["key"] for r in self.found}), 3)
        self.assertEqual(self.command(), "flatpak install -y --system flathub org.vlc.VLC//stable")
        self.assertEqual(self.command(2), "flatpak install -y --user own x.vlc.Own//stable")

    def test_snap(self):
        self.outputs(snap, {"snap find": "Name  Version  Publisher  Notes  Summary\nvlc  3.0  videolan✓  -  The player\n"
                                         "code  1.9  vscode✓  classic  Code editing. Redefined.\n"})
        self.assertEqual(self.find(snap.Snap(), "x"), [("vlc", "3.0"), ("code", "1.9")])
        self.assertEqual(self.found[0]["extra"]["publisher"], "videolan")
        self.assertEqual(self.command(), "pkexec snap install vlc")
        self.assertEqual(self.command(1), "pkexec snap install --classic code")

    def test_brew(self):
        info = {"formulae": [{"name": "gh", "desc": "GitHub tool", "versions": {"stable": "2.1"}, "tap": "homebrew/core"},
                             {"name": "gh-mac", "requirements": [{"name": "macos", "version": None}]}]}
        self.outputs(brew, {"env HOMEBREW_NO_AUTO_UPDATE=1 brew search": "gh\ngh-mac\n",
                            "env HOMEBREW_NO_AUTO_UPDATE=1 brew info": json.dumps(info)})
        self.assertEqual(self.find(brew.Brew(), "gh"), [("gh", "2.1")])
        self.assertTrue(self.command().endswith("brew install --formula gh"))

    def test_nix(self):
        self.outputs(nix, {"nix --extra": json.dumps({"legacyPackages.x86_64-linux.hello": {"description": "Hi", "version": "2.1"}}),
                           "nix-env": "cowsay     cowsay-3.8.4     Program with a cow\nvlc  vlc-3.0\n"})
        self.assertEqual(self.find(nix.Nix(), "hello"), [("hello", "2.1")])
        self.assertTrue(self.command().endswith("profile install nixpkgs#hello"))
        self.assertEqual(self.find(nix.Nix(), "cow", system={"nix_env": True}), [("cowsay", "3.8.4")])
        self.assertEqual(self.command(nix_env=True), "nix-env -f <nixpkgs> -iA cowsay")

    def test_guix(self):
        self.outputs(nix, {"guix search": "name: hello\nversion: 2.12\noutputs:\n+ out: everything\nsynopsis: Hello, world\n\n"})
        self.assertEqual(self.find(nix.Guix(), "hello"), [("hello", "2.12")])

    def test_small_systems(self):
        self.outputs(others, {"apk search": "htop-3.5.3-r0 - Process viewer\ngtk+3.0-dev-3.24-r1 - x\n",
                              "xbps-query": "[*] htop-3.5.3_1     Process viewer\n[-] xbps-x-1.0_2 y\n",
                              "eopkg": "Repository : Solus\n\nhtop      - Process viewer \n"})
        self.assertEqual(self.find(others.Apk(), "htop"), [("htop", "3.5.3-r0")])
        self.assertEqual(self.command(), "pkexec apk add --update-cache htop")
        self.assertEqual(self.find(others.Apk(), "gtk+3.0"), [("gtk+3.0-dev", "3.24-r1")])
        self.assertEqual(self.find(others.Xbps(), "htop"), [("htop", "3.5.3_1")])
        self.assertEqual(self.command(), "pkexec xbps-install -Sy htop")
        self.assertEqual(self.find(others.Eopkg(), "htop"), [("htop", "")])
        self.assertEqual(self.command(), "pkexec eopkg install -y htop")

    def test_portage(self):
        files = {"app-editors/nano-9.3": "amd64 ~arm64", "app-editors/nano-10.0": "~amd64", "app-editors/nano-9.10_rc1": "amd64",
                 "app-misc/nano": "amd64", "net-misc/nanoarm-1": "arm64"}
        self.patch(others.Portage, "_repositories", staticmethod(lambda: ["/r"]))
        self.patch(others.glob, "iglob", lambda _p: ["/r/" + f for f in files])
        self.patch(others, "read_text", lambda p: f"DESCRIPTION=Editor\nKEYWORDS={files[p[3:]]}\n")
        self.outputs(others, {"portageq": "amd64"})
        self.assertEqual(self.find(others.Portage(), "nano"), [("app-editors/nano", "9.10_rc1")])
        self.outputs(others, {"portageq": "amd64 ~amd64"})
        self.assertEqual(self.find(others.Portage(), "nano"), [("app-editors/nano", "10.0")])
        self.assertEqual(self.command(), "pkexec emerge --ask=n --noreplace app-editors/nano")

    def test_gentoo_versions(self):
        ordered = ["1.9", "1.10_alpha", "1.10_rc1", "1.10", "1.10-r1", "1.10.1", "2"]
        self.assertEqual(sorted(reversed(ordered), key=others._version_key), ordered)

    def test_slackware(self):
        text = {"pkglist": "extra nano 6.0 x86_64 1 nano-6.0-x86_64-1 ./x txz\npatches nano 6.1 x86_64 2 nano-6.1-x86_64-2 ./p txz\n",
                "PACKAGES.TXT": "PACKAGE DESCRIPTION:\nnano: nano (Editor)\nnano:\n"}
        self.patch(others, "read_text", lambda p: text[os.path.basename(p)])
        self.assertEqual(self.find(others.Slackware(), "nano"), [("nano-6.1-x86_64-2", "6.1-2")])
        self.assertTrue(self.command().endswith("install nano-6.1-x86_64-2"))
        self.assertFalse(others.Slackware().can_search({}))


class Backend(Base):
    def test_unsafe_names_are_refused(self):
        self.patch(backend, "SYSTEM", {"root": False, "aur_helper": "yay"})
        for m in registry.MANAGERS:
            for name in ("--config=/x", "a b", "a;b", "../x", "$(x)"):
                p = SimpleNamespace(source=m.id, pkg=name, name=name, extra={
                    "installation": "user", "origin": "flathub", "branch": "stable", "package": name, "attr": name, "base": name})
                with self.assertRaises(ValueError, msg=f"{m.id} {name}"):
                    backend.build_get_steps(p)

    def test_only_sources_of_this_system(self):
        self.patch(backend, "AVAILABLE", ["pacman", "aur", "flatpak", "appimage", "npm"])
        self.patch(backend, "SYSTEM", {"id": "arch", "aur_helper": "yay"})
        self.assertEqual([m.id for m in backend.search_managers()], ["pacman", "aur", "flatpak"])
        backend.SYSTEM.update(id="steamos")
        self.assertEqual([m.id for m in backend.search_managers()], ["flatpak"])

    def test_errors_are_reported(self):
        self.outputs(snap, {"snap find": RuntimeError("no network")})
        self.assertEqual(search.search("snap", {}, ["x"]), {"results": [], "error": "no network"})


class Sources(Base):
    LIST = ("flathub\tFlathub\thttps://dl.flathub.org/repo/\tsystem\t/etc/flathub.filter\n"
            "own\t-\thttps://x.org/r\tuser,no-gpg-verify\t-\n")

    def test_list(self):
        self.assertEqual(flatpak.Flatpak.parse_remotes(self.LIST), [
            {"name": "flathub", "title": "Flathub", "url": "https://dl.flathub.org/repo/", "installation": "system", "filtered": True,
             "unsigned": False},
            {"name": "own", "title": "", "url": "https://x.org/r", "installation": "user", "filtered": False, "unsigned": True}])

    def test_names(self):
        for url, name in (("https://dl.flathub.org/repo/flathub.flatpakrepo", "flathub"),
                          ("https://x.org/a.b%20c.flatpakrepo", "a-b-20c"),
                          ("https://flatpak.elementary.io/repo.flatpakrepo", "flatpak-elementary-io"),
                          ("http://x.org/a.flatpakrepo", None), ("https://x.org/a.flatpakref", None), ("", None),
                          ("https://x.org/a.flatpakrepo --no-gpg-verify", None), ("--from=https://x.org/a.flatpakrepo", None)):
            self.assertEqual(backend.source_name(url), name, url)

    def test_add_and_remove(self):
        ran = []

        def fake(argv, timeout=None, input=None):
            ran.append(" ".join(argv))
            return SimpleNamespace(returncode=0, stdout=self.LIST if argv[1] == "remotes" else "", stderr="")
        self.patch(backend, "run_on_host", fake)
        self.patch(backend, "SYSTEM", {})
        backend.add_flatpak_source("new", "https://x.org/new.flatpakrepo")
        self.assertIn("flatpak remote-add --user new https://x.org/new.flatpakrepo", ran)
        self.assertTrue(backend.SYSTEM["flathub"])
        with self.assertRaises(RuntimeError):
            backend.add_flatpak_source("own", "https://x.org/own.flatpakrepo")  # would silently keep the old address
        with self.assertRaises(ValueError):
            backend.add_flatpak_source("--x", "https://x.org/own.flatpakrepo")
        backend.remove_flatpak_source("own", "user")
        self.assertIn("flatpak remote-delete --user -- own", ran)


if __name__ == "__main__":
    unittest.main()
