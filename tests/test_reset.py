# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Deleting the data of a Flatpak that stays installed. Works in a temporary home folder with a stand-in "flatpak".

Run:  python3 tests/test_reset.py
"""
import os
import stat
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

TEMP = tempfile.TemporaryDirectory()
HOME = os.path.realpath(TEMP.name)
os.environ["HOME"] = HOME
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import backend  # noqa: E402


def app(pkg="org.example.App", **more):
    return SimpleNamespace(**{"key": "k", "source": "flatpak", "pkg": pkg, "name": "App", "kind": "app",
                              "extra": {"installation": "user"}, **more})


class Reset(unittest.TestCase):
    def setUp(self):
        self.data = os.path.join(HOME, ".var/app/org.example.App")
        self.other = os.path.join(HOME, ".var/app/org.example.App2")
        for folder in (self.data, self.other):
            os.makedirs(folder + "/config", exist_ok=True)
            with open(folder + "/config/settings", "w", encoding="utf-8") as f:
                f.write("x" * 5000)
        self.running("org.example.App2\n")
        p = mock.patch.object(backend, "SANDBOXED", False)  # also when the tests run inside a Flatpak
        p.start()
        self.addCleanup(p.stop)

    def running(self, names):
        tool = os.path.join(HOME, "bin", "flatpak")
        os.makedirs(os.path.dirname(tool), exist_ok=True)
        with open(tool, "w", encoding="utf-8") as f:
            f.write(f"#!/bin/sh\ncat <<E\n{names}E\n")
        os.chmod(tool, stat.S_IRWXU)
        p = mock.patch.dict(os.environ, PATH=os.path.dirname(tool) + ":" + os.environ["PATH"])
        p.start()
        self.addCleanup(p.stop)

    def test_deletes_only_this_program(self):
        info, running = backend.reset_info(app())
        self.assertEqual((info["path"], running), (self.data, False))
        self.assertTrue(backend.reset(app(), info["path"]))
        self.assertFalse(os.path.exists(self.data))
        self.assertTrue(os.path.exists(self.other + "/config/settings"))
        self.assertIsNone(backend.reset_info(app())[0])

    def test_not_while_it_is_open(self):
        self.running("org.example.App\norg.example.App\n")
        self.assertTrue(backend.reset_info(app())[1])
        self.assertFalse(backend.reset(app(), self.data))
        self.assertTrue(os.path.exists(self.data + "/config/settings"))

    def test_refuses_other_folders(self):
        for path in (self.other, HOME, HOME + "/.var/app", HOME + "/.ssh", "/", self.data + "/../org.example.App2",
                     self.data + "/config"):
            with self.assertRaises(ValueError, msg=path):
                backend.reset(app(), path)

    def test_does_not_follow_links(self):
        os.rename(self.data, HOME + "/elsewhere")
        os.symlink(HOME + "/elsewhere", self.data)
        self.assertIsNone(backend.reset_info(app())[0])
        with self.assertRaises(ValueError):
            backend.reset(app(), self.data)
        self.assertTrue(os.path.exists(HOME + "/elsewhere/config/settings"))
        os.remove(self.data)

    def test_read_only_folders_are_deleted_too(self):  # Go's module cache, for example
        inner = self.data + "/cache/mod/a"
        os.makedirs(inner)
        with open(inner + "/f", "w", encoding="utf-8") as f:
            f.write("x")
        os.chmod(inner, 0o500)
        os.chmod(os.path.dirname(inner), 0o000)
        self.assertTrue(backend.reset(app(), self.data))
        self.assertFalse(os.path.exists(self.data))

    def test_only_offered_for_flatpak_programs(self):
        self.assertTrue(backend.can_reset(app()))
        self.assertFalse(backend.can_reset(app(source="rpm")))
        self.assertFalse(backend.can_reset(app(kind="update")))
        self.assertFalse(backend.can_reset(app(extra={"runtime": True})))
        self.assertFalse(backend.can_reset(app("../x")))
        with mock.patch.dict(os.environ, FLATPAK_ID="org.example.App"):
            self.assertFalse(backend.can_reset(app()))


class Delete(unittest.TestCase):
    """The command that deletes leftover data (backend._DELETE)."""

    def setUp(self):
        p = mock.patch.object(backend, "SANDBOXED", False)
        p.start()
        self.addCleanup(p.stop)
        self.folder = os.path.join(HOME, ".config", "someapp")
        os.makedirs(self.folder + "/sub", exist_ok=True)
        with open(self.folder + "/sub/file", "w", encoding="utf-8") as f:
            f.write("x")

    def test_deletes(self):
        missing = os.path.join(HOME, ".local/share/gone")
        res = backend.run_step(backend.delete_step("x", [self.folder, missing]))
        self.assertTrue(res.ok, res.output)
        self.assertFalse(os.path.exists(self.folder))

    def test_never_through_a_link(self):
        # The folder holding it is swapped for a link after the check in the window: the host refuses.
        os.makedirs(HOME + "/real/someapp/sub")
        os.symlink(HOME + "/real", HOME + "/.cache")
        self.addCleanup(os.remove, HOME + "/.cache")
        res = backend.run_step(backend.Step("x", ["sh", "-c", backend._DELETE, "sh", HOME, HOME + "/.cache/someapp"]))
        self.assertFalse(res.ok)
        self.assertIn("link", res.output)
        self.assertTrue(os.path.isdir(HOME + "/real/someapp/sub"))

    def test_refuses_unsafe_paths(self):
        for path in (HOME, HOME + "/.config", "/etc", HOME + "/.ssh"):
            with self.assertRaises(ValueError, msg=path):
                backend.delete_step("x", [path])

    def test_asks_for_the_password_only_if_something_is_left(self):
        calls = []

        def run(argv, timeout=None, input=None):
            calls.append(argv[0])
            return SimpleNamespace(returncode=1 if argv[0] != "pkexec" else 0, stdout="", stderr="Permission denied")

        step = backend.delete_step("x", [self.folder])
        with mock.patch.object(backend, "run_on_host", run), mock.patch.dict(backend.SYSTEM, pkexec="/usr/bin/pkexec",
                                                                              root=False):
            res = backend.run_step(step)
        self.assertEqual((calls, res.ok), (["sh", "pkexec"], True))
        calls.clear()
        with mock.patch.object(backend, "run_on_host", run), mock.patch.dict(backend.SYSTEM, pkexec=None):
            self.assertFalse(backend.run_step(step).ok)
        self.assertEqual(calls, ["sh"])  # no pkexec: only the error


if __name__ == "__main__":
    unittest.main()
