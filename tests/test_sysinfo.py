# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tests for the system information, against a small made-up /sys and /proc.

Run:  python3 tests/test_sysinfo.py
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import live  # noqa: E402
import sysinfo  # noqa: E402


class Machine(unittest.TestCase):
    """Base: self.sys and self.proc stand in for the real directories."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sys, self.proc = os.path.join(tmp.name, "sys"), os.path.join(tmp.name, "proc")
        self.ids = os.path.join(tmp.name, "pci.ids")
        self.output = {}
        for module in (sysinfo, live):
            for name, value in (("SYS", self.sys), ("PROC", self.proc)):
                self.patch(module, name, value)
        self.patch(sysinfo, "PCI_IDS", (self.ids,))
        self.patch(sysinfo, "run", lambda cmd, timeout=120: self.output.get(cmd[0], ""))

    def patch(self, module, name, value):
        p = mock.patch.object(module, name, value)
        p.start()
        self.addCleanup(p.stop)

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def pci(self, slot, cls, vendor, device, driver="", **files):
        base = f"{self.sys}/bus/pci/devices/{slot}"
        for name, text in dict(files, **{"class": cls, "vendor": vendor, "device": device}).items():
            self.write(f"{base}/{name}", text + "\n")
        if driver:
            os.makedirs(f"{self.sys}/bus/pci/drivers/{driver}", exist_ok=True)
            os.symlink(f"{self.sys}/bus/pci/drivers/{driver}", f"{base}/driver")


class Collector(Machine):
    def test_vendor_names(self):
        for long, short in (("Gigabyte Technology Co., Ltd.", "Gigabyte"), ("NVIDIA Corporation", "NVIDIA"),
                            ("Advanced Micro Devices, Inc. [AMD/ATI]", "AMD"), ("Intel Corp.", "Intel"),
                            ("ASUSTeK COMPUTER INC.", "ASUSTeK"), ("LENOVO", "LENOVO"), ("", "")):
            self.assertEqual(sysinfo.vendor_name(long), short)

    def test_board_ignores_placeholders(self):
        for name, text in (("sys_vendor", "Default string"), ("product_name", "To Be Filled By O.E.M."),
                           ("board_vendor", "Gigabyte Technology Co., Ltd."), ("board_name", "B550"),
                           ("board_version", "x.x"), ("bios_date", "09/02/2024"), ("chassis_type", "3")):
            self.write(f"{self.sys}/class/dmi/id/{name}", text + "\n")
        c = sysinfo.computer()
        self.assertEqual((c["vendor"], c["model"], c["board_version"]), ("", "", ""))
        self.assertEqual((c["board_vendor"], c["board"], c["bios_date"], c["kind"]),
                         ("Gigabyte", "B550", "2024-09-02", "desktop"))
        self.output["systemd-detect-virt"] = "kvm\n"
        self.assertEqual(sysinfo.computer()["kind"], "vm")

    def test_devices_and_drivers(self):
        self.write(self.ids, "# comment\n10de  NVIDIA Corporation\n\t1e87  TU104 [GeForce RTX 2080 Rev. A]\n"
                             "\t\t1043 8666  A board\n8086  Intel Corporation\n\t2725  Wi-Fi 6E AX210 [Typhoon Peak]\n"
                             "C 03  Display controller\n")
        self.pci("0000:07:00.0", "0x030000", "0x10de", "0x1e87", "nvidia")
        self.pci("0000:05:00.0", "0x028000", "0x8086", "0x2725")
        self.pci("0000:00:00.0", "0x060000", "0x8086", "0x0001")  # a bridge: not interesting
        self.write(f"{self.sys}/module/nvidia/version", "580.10\n")
        self.write(f"{self.sys}/module/nvidia/taint", "POE\n")
        wifi, gpu = sysinfo.pci_devices()
        self.assertEqual((wifi["kind"], wifi["vendor"], wifi["name"], wifi["driver"]),
                         ("wifi", "Intel", "Wi-Fi 6E AX210", ""))
        self.assertEqual((gpu["name"], gpu["driver"], gpu["driver_version"], gpu["proprietary"]),
                         ("GeForce RTX 2080", "nvidia", "580.10", True))
        self.assertFalse(gpu["in_kernel"])
        self.output["nvidia-smi"] = "00000000:07:00.0, NVIDIA GeForce RTX 2080, 580.10, 8192\n"
        info = sysinfo.graphics([wifi, gpu], sysinfo.nvidia(), "25.1")
        self.assertEqual([(g["vram"], g["mesa"]) for g in info], [(8 * 1024**3, "")])

    def test_memory_modules(self):
        self.write(f"{self.proc}/meminfo", "MemTotal:       32000000 kB\n")
        self.output["udevadm"] = ("MEMORY_ARRAY_NUM_DEVICES=4\nMEMORY_DEVICE_1_SIZE=17179869184\n"
                                  "MEMORY_DEVICE_1_TYPE=DDR4\nMEMORY_DEVICE_1_SPEED_MTS=3600\n"
                                  "MEMORY_DEVICE_1_CONFIGURED_SPEED_MTS=3200\nMEMORY_DEVICE_1_MANUFACTURER=Unknown\n")
        m = sysinfo.memory()
        self.assertEqual((m["total"], m["slots"], len(m["modules"])), (32000000 * 1024, 4, 1))
        self.assertEqual((m["modules"][0]["speed"], m["modules"][0]["vendor"]), (3200, ""))

    def test_memory_slots_numbered_per_channel(self):
        self.output["udevadm"] = "MEMORY_ARRAY_NUM_DEVICES=2\n" + "".join(
            f"MEMORY_DEVICE_{i}_SIZE=8\nMEMORY_DEVICE_{i}_LOCATOR=DIMM 0\nMEMORY_DEVICE_{i}_BANK_LOCATOR=CHANNEL {c}\n"
            for i, c in enumerate("AB"))
        self.assertEqual([m["slot"] for m in sysinfo.memory()["modules"]], ["CHANNEL A · DIMM 0", "CHANNEL B · DIMM 0"])

    def test_one_line_per_partition(self):
        self.write(f"{self.proc}/self/mounts", "/dev/sda2 /home btrfs rw 0 0\n/dev/sda2 / btrfs rw 0 0\n"
                                               "tmpfs /tmp tmpfs rw 0 0\n/dev/loop0 /snap/x squashfs ro 0 0\n")
        self.assertEqual([(f["mount"], f["type"]) for f in sysinfo.filesystems()], [("/", "btrfs")])

    def test_a_failing_part_leaves_the_rest(self):
        with mock.patch.object(sysinfo, "processor", side_effect=ValueError("odd")):
            info = sysinfo.collect({})
        self.assertIsNone(info["cpu"])
        self.assertEqual(info["errors"], {"cpu": "ValueError: odd"})
        self.assertEqual(info["gpus"], [])

    def test_empty_machine(self):
        self.assertEqual(sysinfo.collect({})["errors"], {})


class Readings(Machine):
    def test_cpu_load(self):
        self.write(f"{self.proc}/stat", "cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 1 1 1\n")
        readings = live.Live()
        self.assertIsNone(readings.cpu())
        self.write(f"{self.proc}/stat", "cpu  150 0 100 900 50 0 0 0 0 0\ncpu0 1 1 1 1\n")
        self.assertEqual(readings.cpu(), 25)

    def test_memory_in_use(self):
        self.write(f"{self.proc}/meminfo", "MemTotal: 1000 kB\nMemFree: 1 kB\nMemAvailable: 400 kB\n")
        self.assertEqual(live.Live.memory(), {"total": 1000 * 1024, "used": 600 * 1024})

    def test_amd_card(self):
        self.pci("0000:07:00.0", "0x030000", "0x1002", "0x73bf", gpu_busy_percent="42", mem_info_vram_used="1024")
        self.write(f"{self.sys}/bus/pci/devices/0000:07:00.0/hwmon/hwmon3/temp1_input", "51000\n")
        self.write(f"{self.sys}/bus/pci/devices/0000:07:00.0/power/runtime_status", "suspended\n")
        readings = live.Live(["0000:07:00.0"])
        self.assertEqual(readings.gpu("0000:07:00.0"), {"load": 42, "temperature": 51, "vram_used": 1024})
        self.assertFalse(readings.awake("0000:07:00.0"))

    def test_nvidia(self):
        out = live.parse_nvidia("00000000:07:00.0, 12, 45, 1024\n00000000:08:00.0, [N/A], 40, [N/A]\nFailed\n")
        self.assertEqual(out["0000:07:00.0"], {"load": 12, "temperature": 45, "vram_used": 1024**3})
        self.assertEqual(out["0000:08:00.0"], {"load": None, "temperature": 40, "vram_used": None})
        self.assertEqual(len(out), 2)


if __name__ == "__main__":
    unittest.main()
