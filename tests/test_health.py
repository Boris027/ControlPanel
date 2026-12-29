# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tests for health.py, firmware.py and the system report. Run:  python3 tests/test_health.py"""
import ast
import json
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
sys.path.insert(0, SRC)

import backend  # noqa: E402
import health  # noqa: E402
from pm.firmware import Firmware  # noqa: E402

GB = health.GB
DRIVE = """/org/freedesktop/UDisks2/block_devices/sda:
  org.freedesktop.UDisks2.Block:
    Id:    x
/org/freedesktop/UDisks2/drives/Good_1:
  org.freedesktop.UDisks2.Drive:
    Model:   Good
  org.freedesktop.UDisks2.Drive.Ata:
    SmartFailing:   {ata}
    SmartUpdated:   1798574747
/org/freedesktop/UDisks2/drives/Fast_2:
  org.freedesktop.UDisks2.Drive:
    Model:   Fast
  org.freedesktop.UDisks2.NVMe.Controller:
    SmartCriticalWarning:   {nvme}
    SmartUpdated:   1798574747
/org/freedesktop/UDisks2/drives/Stick:
  org.freedesktop.UDisks2.Drive:
    Model:   Stick
"""


class Health(unittest.TestCase):
    def test_fullness(self):
        for total, free, level in ((1000 * GB, 51 * GB, "ok"), (620 * GB, 28 * GB, "warning"), (100 * GB, 2 * GB, "bad"),
                                   (GB, GB // 2, "ok"), (100 * GB, 20 * GB, "ok"), (0, 0, "ok")):
            self.assertEqual(health.fullness(total, free), level, (total, free))

    def test_mounts(self):
        text = ("/dev/sda1 / btrfs rw 0 0\n/dev/sda1 /home btrfs rw 0 0\n/dev/loop3 /snap/x/1 squashfs ro 0 0\ntmpfs /tmp tmpfs rw 0 0\n"
                "/dev/sdb1 /mnt/my\\040disk ext4 rw 0 0\n")
        self.assertEqual([m[0] for m in health.mounts(text)], ["/", "/mnt/my disk"])

        text = "/dev/sda1 /sysroot xfs ro 0 0\n/dev/sda1 /var xfs rw 0 0\n/dev/sdc1 /run/media/a/STICK vfat rw 0 0\n/dev/sda2 /boot/efi vfat rw 0 0\n"
        self.assertEqual([m[0] for m in health.mounts(text)], ["/var"])

    def test_dkms(self):
        def fine(status, shipped):
            def ask(cmd, **_k):
                return (0, status) if cmd[0] == "dkms" else (0 if cmd[-1] in shipped else 1, "")
            with mock.patch.multiple(health, which=lambda n: n, ask=ask), mock.patch.object(os, "uname", lambda: SimpleNamespace(release="7.3-eac")):
                return health.dkms_is_fine()
        status = "nvidia/620.85, 7.3-normal, x86_64: installed\nvboxhost, 7.0, 7.3-eac, x86_64: installed\n"
        self.assertTrue(fine(status, {"nvidia"}))   # the distribution brings it for this kernel
        self.assertFalse(fine(status, set()))       # it is really missing
        self.assertFalse(fine("", {"nvidia"}))
        self.assertFalse(fine("nvidia/620.85: added\n", set()))

    def test_drives(self):
        self.assertEqual(health.drive_state(DRIVE.format(ata="false", nvme=""))["level"], "ok")
        self.assertEqual([i["name"] for i in health.drive_state(DRIVE.format(ata="true", nvme="spare"))["items"]], ["Good", "Fast"])
        self.assertIsNone(health.drive_state("/org/freedesktop/UDisks2/drives/Stick:\n    Model: Stick\n"))  # unknown isn't fine

    def test_services(self):
        text = "dkms.service loaded failed failed Builds modules\napp-x@1.service loaded failed failed X\n"
        self.assertEqual([i["name"] for i in health.failed_units(text, True)], ["dkms.service"])
        self.assertEqual(len(health.failed_units(text, False)), 2)

    def packages(self, tool, code, text):
        with mock.patch.multiple(health, which=lambda n: n if n == tool else None, ask=lambda *a, **k: (code, text)), \
                mock.patch.object(os.path, "isdir", lambda p: True):
            return health.packages()

    def test_packages(self):
        text = "error: missing 'libfoo' dependency for 'bar'\nerror: missing 'libbaz' dependency for 'bar'\n"
        self.assertEqual(self.packages("pacman", 2, text)["items"], [{"name": "bar"}])
        self.assertEqual(self.packages("pacman", 0, "No database errors have been found!\n")["level"], "ok")
        text = "The following packages are only half configured, probably due to problems\nconfiguring them the first time:\n nano   small editor\n"
        self.assertEqual(self.packages("dpkg", 0, text)["items"], [{"name": "nano"}])
        self.assertIsNone(self.packages("rpm", 0, ""))

    def test_crashes(self):
        now = time.time()
        with mock.patch.object(os, "listdir", lambda d: [f"core.app.1000.b.{i}.1.zst" for i in range(3)] + ["core.once.1.b.1.1"]), \
                mock.patch.object(os, "lstat", lambda p: SimpleNamespace(st_mtime=now)), mock.patch.object(health, "CRASHES", ("/x",)):
            self.assertEqual(health.crashes()["items"], [{"name": "app", "count": 3}])

    def test_every_check_has_a_text(self):
        with open(os.path.join(SRC, "ui", "health_ui.py"), encoding="utf-8") as f:
            table = next(n.value for n in ast.parse(f.read()).body if isinstance(n, ast.Assign) and n.targets[0].id == "CHECKS")
        self.assertEqual({k.value for k in table.keys} - {"updates"}, {p.__name__ for p in health.PARTS})


class FirmwareUpdates(unittest.TestCase):
    ANSWER = {"Devices": [{"Name": "System Firmware", "Vendor": "ACME", "DeviceId": "abc", "Version": "1.0", "Flags": ["updatable", "needs-reboot"],
                           "Releases": [{"Version": "1.2", "Size": 1000, "Summary": "Fixes"}, {"Version": "1.1"}]},
                          {"Name": "Mouse", "DeviceId": "def", "Version": "3", "Releases": [{"Version": "4"}]}, {"Name": "Nothing", "DeviceId": "x"}]}

    def found(self):
        return [SimpleNamespace(**u) for u in Firmware().parse(0, "Notice before\n" + json.dumps(self.ANSWER))]

    def test_found(self):
        a, b = self.found()
        self.assertEqual((a.name, a.extra["old"], a.version, a.size), ("ACME System Firmware", "1.0", "1.2", 1000))
        self.assertEqual(Firmware().needs_restart([a], ""), True)
        self.assertEqual(Firmware().needs_restart([b], ""), False)

    def test_nothing_is_no_error(self):
        for code, text in ((0, '{"Devices": []}'), (2, '{"Error": {"Message": "No updates available"}}'), (2, "No updates available"),
                           (1, "Failed to connect to daemon: no such file"), (1, '{"Error": {"Message": "No updatable devices"}}')):
            self.assertEqual(Firmware().parse(code, text), [], text)
        with self.assertRaises(RuntimeError):
            Firmware().parse(1, "something broke")

    def test_never_silent(self):
        with mock.patch.dict(backend.SYSTEM, {"root": False}):
            for items in (self.found(), self.found()[:1]):
                step, = backend.build_update_steps(items, self.found())
                self.assertFalse(backend.is_silent(step))
                self.assertIn("--no-reboot-check", " ".join(step.argv))
        self.assertTrue(Firmware.by_hand)


if __name__ == "__main__":
    unittest.main()
