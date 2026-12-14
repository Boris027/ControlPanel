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

    def test_only_offered_for_flatpak_programs(self):
        self.assertTrue(backend.can_reset(app()))
        self.assertFalse(backend.can_reset(app(source="rpm")))
        self.assertFalse(backend.can_reset(app(kind="update")))
        self.assertFalse(backend.can_reset(app(extra={"runtime": True})))
        self.assertFalse(backend.can_reset(app("../x")))
        with mock.patch.dict(os.environ, FLATPAK_ID="org.example.App"):
            self.assertFalse(backend.can_reset(app()))


if __name__ == "__main__":
    unittest.main()
