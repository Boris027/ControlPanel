# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tests for autostart.py. Everything happens in a temporary folder.

Run:  python3 tests/test_autostart.py
"""
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import autostart  # noqa: E402
from pm.base import parse_desktop  # noqa: E402

APP = "[Desktop Entry]\nType=Application\nName=Mail\nName[de]=Post\nExec=mail %U\nDBusActivatable=true\n[Desktop Action new]\nName=New\nExec=mail --new\n"


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, mode)
    return path


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = folder.name
        self.mine = f"{self.tmp}/config/autostart"
        env = {"XDG_CONFIG_DIRS": f"{self.tmp}/etc", "XDG_DATA_HOME": f"{self.tmp}/data", "XDG_DATA_DIRS": f"{self.tmp}/share"}
        for patch in (mock.patch.dict(os.environ, env),
                      mock.patch.multiple(autostart, AUTOSTART=self.mine, UNITS=f"{self.tmp}/units", HELPERS=f"{self.tmp}/helpers",
                                          DESKTOP="KDE", HOME=self.tmp, has_systemd=lambda: False, has_elogind=lambda: True)):
            patch.start()
            self.addCleanup(patch.stop)

    def do(self, mode, **request):
        return {e["id"]: e for e in autostart.main(dict(request, mode=mode))["entries"]}


class Programs(Case):
    def test_add_switch_and_remove(self):
        write(f"{self.tmp}/share/applications/mail.desktop", APP)
        self.assertEqual([a["id"] for a in autostart.main({"mode": "launchers"})["apps"]], ["mail.desktop"])
        self.assertTrue(self.do("app", id="mail.desktop")["mail.desktop"]["on"])
        text = read(f"{self.mine}/mail.desktop")
        self.assertIn("Name[de]=Post", text)
        self.assertNotIn("DBusActivatable", text)
        self.assertEqual(autostart.main({"mode": "launchers"})["apps"], [])  # it is in the list already
        self.assertFalse(self.do("switch", id="mail.desktop", on=False)["mail.desktop"]["on"])
        self.assertEqual(parse_desktop(f"{self.mine}/mail.desktop")["Hidden"], "true")
        self.assertTrue(self.do("switch", id="mail.desktop", on=True)["mail.desktop"]["on"])
        self.assertEqual(self.do("remove", id="mail.desktop"), {})

    def test_what_the_distribution_starts(self):
        source = write(f"{self.tmp}/etc/autostart/notice.desktop", "[Desktop Entry]\nName=Notice\nExec=notice\n")
        for name, line in (("panel", "X-KDE-autostart-phase=0"), ("gnome", "OnlyShowIn=GNOME;"), ("hidden", "NoDisplay=true")):
            write(f"{self.tmp}/etc/autostart/{name}.desktop", f"[Desktop Entry]\nName={name}\nExec={name}\n{line}\n")
        found = self.do("list")
        self.assertEqual(list(found), ["notice.desktop"])  # not what the desktop consists of
        self.assertTrue(found["notice.desktop"]["system"])
        self.assertFalse(self.do("switch", id="notice.desktop", on=False)["notice.desktop"]["on"])
        self.assertNotIn("Hidden", read(source))
        self.assertTrue(self.do("switch", id="notice.desktop", on=True)["notice.desktop"]["on"])
        self.assertEqual(os.listdir(self.mine), [])  # nothing of ours is left

    def test_switched_off_elsewhere(self):
        write(f"{self.tmp}/etc/autostart/notice.desktop", "[Desktop Entry]\nName=Notice\nExec=notice\n")
        write(f"{self.mine}/notice.desktop", "[Desktop Entry]\nHidden=true\n")
        found = self.do("list")["notice.desktop"]
        self.assertEqual((found["name"], found["on"]), ("Notice", False))
        self.assertTrue(self.do("switch", id="notice.desktop", on=True)["notice.desktop"]["on"])

    def test_own_tray_icon_has_its_own_switch(self):
        write(f"{self.mine}/{autostart.OWN}", APP)
        self.assertEqual(self.do("list"), {})

    def test_ids_stay_in_the_folder(self):
        for eid in ("../x.desktop", "helper:../x", "/etc/passwd"):
            with self.assertRaises(ValueError):
                autostart.main({"mode": "remove", "id": eid})


class Scripts(Case):
    NAME = "my \"odd\" $HOME `x` 100% \\ it's.sh"

    def test_exec_line(self):
        """Undone the way desktops do it: escapes of the value, then quotes, then field codes."""
        line = autostart.exec_line(["/bin/sh", f"/tmp/{self.NAME}"])
        value = line.replace("\\\\", "\\")
        self.assertEqual([a.replace("%%", "%") for a in shlex.split(value.replace("\\$", "$").replace("\\`", "`"))], ["/bin/sh", f"/tmp/{self.NAME}"])

    def test_login(self):
        script = write(f"{self.tmp}/{self.NAME}", "echo hello\n")
        (eid, found), = self.do("script", when="login", path=script).items()
        self.assertEqual((found["kind"], found["detail"], found["missing"]), ("login", script, False))
        self.assertEqual(len(self.do("script", when="login", path=script)), 2)  # a second one gets another name
        os.remove(script)
        self.assertTrue(self.do("list")[eid]["missing"])
        self.assertEqual(len(self.do("remove", id=eid)), 1)

    def test_command(self):
        python = write(f"{self.tmp}/a.py", f"#!{sys.executable} -B\nprint(1)\n")
        self.assertEqual(autostart.command(python), [sys.executable, "-B", python])  # without permission to be executed
        self.assertEqual(autostart.command(write(f"{self.tmp}/b", "echo\n")), ["/bin/sh", f"{self.tmp}/b"])
        self.assertEqual(autostart.command(write(f"{self.tmp}/c", "#!/bin/sh\n", 0o755)), [f"{self.tmp}/c"])

    def test_refused(self):
        for path in ("relative", f"{self.tmp}/none", f"{self.tmp}/a\nb", self.tmp):
            with self.assertRaises(ValueError):
                autostart.main({"mode": "script", "when": "login", "path": path})

    def run_helper(self, state, on=True):
        script = write(f"{self.tmp}/{self.NAME}", f"touch '{self.tmp}/ran'\n")
        (eid, found), = self.do("script", when="logout", path=script).items()
        self.assertEqual((found["kind"], found["on"], found["detail"]), ("logout", True, script))
        if not on:
            self.assertFalse(self.do("switch", id=eid, on=False)[eid]["on"])
        write(f"{self.tmp}/bin/loginctl", f"#!/bin/sh\n{state}\n", 0o755)
        env = dict(os.environ, PATH=f"{self.tmp}/bin:" + os.environ["PATH"], XDG_SESSION_ID="1")
        process = subprocess.Popen(["/bin/sh", f"{self.tmp}/helpers/{eid.replace('helper:', 'logout-')}.sh"], env=env)
        return eid, process

    def test_logout_without_systemd(self):
        eid, process = self.run_helper("echo State=closing")
        self.assertEqual(process.wait(20), 0)
        self.assertTrue(os.path.exists(f"{self.tmp}/ran"))
        self.assertEqual(self.do("remove", id=eid), {})
        self.assertEqual(os.listdir(f"{self.tmp}/helpers"), [])

    def test_logout_that_kills_the_helper(self):
        _eid, process = self.run_helper("echo State=active")
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(1)
        self.assertFalse(os.path.exists(f"{self.tmp}/ran"))
        process.terminate()
        process.wait(20)
        self.assertTrue(os.path.exists(f"{self.tmp}/ran"))

    def test_switched_off_in_the_meantime(self):
        _eid, process = self.run_helper("echo State=closing", on=False)
        process.wait(20)
        self.assertFalse(os.path.exists(f"{self.tmp}/ran"))

    def test_logout_with_systemd(self):
        calls = []
        script = write(f"{self.tmp}/{self.NAME}", "echo\n")
        with mock.patch.multiple(autostart, has_systemd=lambda: True, systemctl=lambda *a: calls.append(a) or (0, "")):
            (eid, _found), = self.do("script", when="logout", path=script).items()
            file = f"{self.tmp}/units/{autostart.PREFIX}logout-{eid[5:]}.service"
            self.assertIn("PartOf=graphical-session.target", read(file))
            self.assertIn("ExecStop=", read(file))
            self.assertIn(("enable", "--now", os.path.basename(file)), calls)
            calls.clear()
            self.do("remove", id=eid)
            self.assertEqual([c[0] for c in calls], ["disable", "daemon-reload", "stop", "daemon-reload"])
            self.assertEqual(os.listdir(f"{self.tmp}/units"), [])


if __name__ == "__main__":
    unittest.main()
