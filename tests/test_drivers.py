# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tests for the driver manager: what it offers on each distribution, from made-up facts, and how it reads its tools.

Run:  python3 tests/test_drivers.py
"""
import ast
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import drivers  # noqa: E402

RTX = {"slot": "0000:01:00.0", "vendor": "nvidia", "vendor_id": "10de", "device_id": "2684", "driver": "nouveau", "boot_vga": True,
       "name": "GeForce RTX 4090", "vendor_name": "NVIDIA Corporation", "generation": "turing"}
GTX = dict(RTX, device_id="1b80", name="GeForce GTX 1080", generation="maxwell")
KEPLER = dict(RTX, device_id="1180", name="GeForce GTX 680", generation="kepler")
RADEON = {"slot": "0000:03:00.0", "vendor": "amd", "vendor_id": "1002", "device_id": "744c", "driver": "amdgpu", "boot_vga": True,
          "name": "Radeon RX 7900 XTX", "vendor_name": "AMD", "generation": ""}
INTEL = {"slot": "0000:00:02.0", "vendor": "intel", "vendor_id": "8086", "device_id": "a780", "driver": "i915", "boot_vga": False,
         "name": "Raptor Lake-S GT1", "vendor_name": "Intel", "generation": ""}


def facts(how, gpus=(RTX,), **more):
    out = {"method": how, "distro": "Some Linux 1", "kernel": "6.12.5-200.fc41.x86_64", "secure_boot": False, "kernel_ok": True,
           "newest_kernel": "6.12.5-200.fc41.x86_64", "gpus": [dict(g) for g in gpus], "vulkan": ["intel", "lvp", "radeon", "nouveau"],
           "mesa": "24.3.1", "packages": {}, "repos": {}, "available": {}, "ubuntu_drivers": [], "nouveau_blocked": False, "nvidia": {},
           "runfile": False}
    out.update(more)
    return out


def ids(actions):
    return [a["id"] for a in actions]


def by_id(actions, aid):
    return next(a for a in actions if a["id"] == aid)


class Hardware(unittest.TestCase):
    def test_generation_by_device_id(self):
        self.assertEqual(drivers.nvidia_generation("1e87"), "turing")   # RTX 2080
        self.assertEqual(drivers.nvidia_generation("2684"), "turing")   # RTX 4090
        self.assertEqual(drivers.nvidia_generation("1b80"), "maxwell")  # GTX 1080 (Pascal)
        self.assertEqual(drivers.nvidia_generation("1380"), "maxwell")  # GTX 750 Ti
        self.assertEqual(drivers.nvidia_generation("1180"), "kepler")   # GTX 680
        self.assertEqual(drivers.nvidia_generation("zz"), "")

    def test_card_name(self):
        self.assertEqual(drivers.card_name("TU104 [GeForce RTX 2080 Rev. A]"), "GeForce RTX 2080")
        self.assertEqual(drivers.card_name("Navi 31 [Radeon RX 7900 XT/7900 XTX/7900 GRE/7900M]"), "Radeon RX 7900 XT/7900 XTX/7900 GRE/7900M")
        self.assertEqual(drivers.card_name("Some device"), "Some device")

    def test_modinfo(self):
        text = ("filename:       /lib/modules/6.12/extra/nvidia.ko.xz\nversion:        570.86.16\nlicense:        Dual MIT/GPL\n"
                "signer:         akmods local key\n")
        self.assertEqual(drivers.modinfo(text), {"built": "570.86.16", "flavour": "open", "signer": "akmods local key"})
        self.assertEqual(drivers.modinfo("filename: /x/nvidia.ko\nversion: 550.1\nlicense: NVIDIA\n")["flavour"], "proprietary")
        self.assertEqual(drivers.modinfo(""), {})

    def test_gpus_from_sys(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = os.path.join(tmp, "bus", "pci", "devices", "0000:07:00.0")
            os.makedirs(dev)
            os.makedirs(os.path.join(tmp, "bus", "pci", "drivers", "nvidia"))
            for name, value in (("class", "0x030000"), ("vendor", "0x10de"), ("device", "0x1e87"), ("boot_vga", "1")):
                with open(os.path.join(dev, name), "w") as f:
                    f.write(value + "\n")
            os.symlink(os.path.join(tmp, "bus", "pci", "drivers", "nvidia"), os.path.join(dev, "driver"))
            other = os.path.join(tmp, "bus", "pci", "devices", "0000:00:1f.3")
            os.makedirs(other)
            with open(os.path.join(other, "class"), "w") as f:
                f.write("0x040300\n")  # sound: not a graphics card
            ids_path = os.path.join(tmp, "pci.ids")
            with open(ids_path, "w") as f:
                f.write("10de  NVIDIA Corporation\n\t1e87  TU104 [GeForce RTX 2080 Rev. A]\n")
            with mock.patch.object(drivers, "SYS", tmp), mock.patch.object(drivers, "PCI_IDS", (ids_path,)):
                found = drivers.gpus()
        self.assertEqual(len(found), 1)
        self.assertEqual({k: found[0][k] for k in ("vendor", "driver", "boot_vga", "name", "generation")},
                         {"vendor": "nvidia", "driver": "nvidia", "boot_vga": True, "name": "GeForce RTX 2080", "generation": "turing"})

    def test_kernel_flavours(self):
        self.assertEqual(drivers.flavour("6.12.5-200.fc41.x86_64"), drivers.flavour("6.13.10-100.fc41.x86_64"))
        self.assertNotEqual(drivers.flavour("7.3.8-201.eac.nobara.fc44.x86_64"), drivers.flavour("7.3.8-201.nobara.fc44.x86_64"))
        self.assertEqual(max(["6.12.5-200.fc41", "6.12.10-200.fc41", "6.9.1-100.fc41"], key=drivers.natural), "6.12.10-200.fc41")


class Fedora(unittest.TestCase):
    def test_repolist(self):
        text = ("repo id                          repo name                                    status\n"
                "fedora                           Fedora 43 - x86_64                           enabled\n"
                "rpmfusion-nonfree-nvidia-driver  RPM Fusion for Fedora 43 - Nonfree - NVIDIA  disabled\n")
        self.assertEqual(drivers.parse_repolist(text), {"rpmfusion": False, "nvidia_repo": True})
        text += "rpmfusion-nonfree-updates        RPM Fusion for Fedora 43 - Nonfree - Updates enabled\n"
        self.assertEqual(drivers.parse_repolist(text), {"rpmfusion": True, "nvidia_repo": True})

    def test_install_from_rpmfusion(self):
        f = facts("fedora", repos={"rpmfusion": True}, available={"akmod-nvidia": "570.86", "xorg-x11-drv-nvidia-cuda": "570.86"})
        act = by_id(drivers.plan(f), "install")
        self.assertEqual(act["args"], ["akmod-nvidia", "xorg-x11-drv-nvidia-cuda"])
        self.assertIn("akmods --force", act["script"])
        self.assertEqual(act["preview"][0][:3], ["dnf", "install", "--assumeno"])
        self.assertTrue(act["restart"])

    def test_adds_rpmfusion_first(self):
        act = by_id(drivers.plan(facts("fedora", repos={"rpmfusion": False, "nvidia_repo": True, "dnf5": True})), "install")
        self.assertIn("setopt rpmfusion-nonfree-nvidia-driver.enabled=1", act["script"])
        act = by_id(drivers.plan(facts("fedora", repos={"rpmfusion": False})), "install")
        self.assertIn("rpmfusion-nonfree-release", act["script"])

    def test_old_cards(self):
        f = facts("fedora", gpus=[GTX], repos={"rpmfusion": True}, available={"akmod-nvidia": "575.1", "akmod-nvidia-580xx": "580.1"})
        self.assertEqual(by_id(drivers.plan(f), "install")["args"], ["akmod-nvidia-580xx"])
        self.assertEqual(drivers.plan(facts("fedora", gpus=[KEPLER], repos={"rpmfusion": True}, available={"akmod-nvidia": "1"})), [])

    def test_secure_boot_warns_and_offers_the_key(self):
        f = facts("fedora", secure_boot=True, repos={"rpmfusion": True}, available={"akmod-nvidia": "570"})
        self.assertIn(drivers.SECURE_BOOT, by_id(drivers.plan(f), "install")["warnings"])
        f = facts("fedora", secure_boot=True, packages={"akmod-nvidia": "570", "xorg-x11-drv-nvidia": "570"},
                  nvidia={"built": "570", "flavour": "open", "signer": "akmods"})
        enroll = by_id(drivers.plan(f), "enroll")
        self.assertEqual(enroll["args"], ["sudo", "mokutil", "--import", "/etc/pki/akmods/certs/public_key.der"])
        self.assertFalse(enroll["root"])

    def test_switch_and_remove(self):
        pk = {"akmod-nvidia": "570", "xorg-x11-drv-nvidia": "570", "xorg-x11-drv-nvidia-cuda": "570", "nvidia-gpu-firmware": "2025",
              "nvidia-settings": "570"}
        plan = drivers.plan(facts("fedora", gpus=[dict(RTX, driver="nvidia")], packages=pk,
                                  nvidia={"built": "570", "loaded": "570", "flavour": "proprietary"}))
        self.assertEqual(ids(plan), ["switch-open", "remove"])
        self.assertIn("%_with_kmod_nvidia_open 1", plan[0]["script"])
        remove = by_id(plan, "remove")
        self.assertNotIn("nvidia-gpu-firmware", remove["args"])  # Nouveau needs it
        self.assertIn("akmod-nvidia", remove["args"])
        self.assertEqual(remove["kind"], "remove")
        self.assertIn(drivers.DISPLAY, remove["warnings"])
        plan = drivers.plan(facts("fedora", gpus=[dict(RTX, driver="nvidia")], packages=pk, nvidia={"built": "570", "flavour": "open"}))
        self.assertIn("switch-proprietary", ids(plan))

    def test_waits_for_newer_kernel(self):
        f = facts("fedora", newest_kernel="6.13.1-100.fc41.x86_64", repos={"rpmfusion": True}, available={"akmod-nvidia": "570"})
        self.assertEqual(drivers.plan(f), [])
        self.assertEqual(drivers.notes(f)[0]["kind"], "warning")

    def test_nothing_without_the_running_kernel(self):
        f = facts("fedora", kernel_ok=False, repos={"rpmfusion": True}, available={"akmod-nvidia": "570"})
        self.assertEqual(drivers.plan(f), [])
        self.assertTrue(drivers.notes(f))


class Nobara(unittest.TestCase):
    PK = {"nvidia-driver": "620", "dkms-nvidia": "620", "kmod-nvidia-prod-signed-7.3": "620", "nvidia-gpu-firmware": "2026"}

    def test_left_to_nobaras_tool(self):
        f = facts("nobara", gpus=[dict(RTX, driver="nvidia")], packages=self.PK, repos={"branch": "production", "manager": True},
                  nvidia={"built": "620.85.02", "loaded": "620.85.02", "flavour": "open", "loaded_flavour": "open", "signer": "Nobara EAC CA"},
                  available={"akmod-nvidia": "620"})
        self.assertEqual(ids(drivers.plan(f)), ["nobara"])
        self.assertEqual(drivers.plan(f)[0]["kind"], "launch")
        cards, notes = drivers.describe(f)
        self.assertEqual(cards[0]["status"]["state"], "ok")
        sm = cards[0]["summary"]
        self.assertEqual(sm["origin"].format(**sm["fmt"]), "Installed by Nobara (Production drivers)")
        self.assertEqual(notes, [])

    def test_no_amd_vulkan_packages_on_nobara(self):
        self.assertEqual(drivers.plan(facts("nobara", gpus=[RADEON], vulkan=[], available={"mesa-vulkan-drivers": "1"})), [])

    def test_warns_about_rpmfusion_next_to_it(self):
        f = facts("nobara", packages=dict(self.PK, **{"akmod-nvidia": "570"}), repos={"manager": True})
        self.assertIn("akmod-nvidia", drivers.notes(f)[0]["text"])

    def test_without_its_tool(self):
        f = facts("nobara", repos={"manager": False})
        self.assertEqual(drivers.plan(f), [])
        self.assertIn("nobara-driver-manager", drivers.notes(f)[0]["text"])


class Ubuntu(unittest.TestCase):
    LIST = ("nvidia-driver-570, (kernel modules provided by linux-modules-nvidia-570-generic-hwe-24.04)\n"
            "nvidia-driver-570-open, (kernel modules provided by linux-modules-nvidia-570-open-generic-hwe-24.04)\n"
            "nvidia-driver-570-server, (kernel modules provided by linux-modules-nvidia-570-server-generic-hwe-24.04)\n"
            "nvidia-driver-550\n")
    DEVICES = ("== /sys/devices/pci0000:00/0000:00:01.0/0000:01:00.0 ==\nmodalias : pci:v000010DEd00002684sv\nvendor   : NVIDIA Corporation\n"
               "driver   : nvidia-driver-570-open - distro non-free recommended\ndriver   : nvidia-driver-570 - distro non-free\n"
               "driver   : xserver-xorg-video-nouveau - distro free builtin\n")

    def test_parse_ubuntu_drivers(self):
        found = drivers.parse_ubuntu_drivers(self.LIST, self.DEVICES)
        self.assertEqual(found[1], {"package": "nvidia-driver-570-open", "modules": "linux-modules-nvidia-570-open-generic-hwe-24.04",
                                    "recommended": True})
        self.assertEqual(found[3], {"package": "nvidia-driver-550", "modules": "", "recommended": False})

    def test_install_recommended(self):
        f = facts("ubuntu", ubuntu_drivers=drivers.parse_ubuntu_drivers(self.LIST, self.DEVICES))
        act = by_id(drivers.plan(f), "install")
        self.assertEqual(act["args"], ["nvidia-driver-570-open", "linux-modules-nvidia-570-open-generic-hwe-24.04"])
        self.assertEqual(act["preview"][0][:3], ["apt-get", "-s", "install"])
        self.assertEqual(act["fmt"], {"package": "nvidia-driver-570-open"})

    def test_switch_between_open_and_proprietary(self):
        f = facts("ubuntu", gpus=[dict(RTX, driver="nvidia")], ubuntu_drivers=drivers.parse_ubuntu_drivers(self.LIST, self.DEVICES),
                  packages={"nvidia-driver-570": "570", "libnvidia-gl-570": "570", "linux-modules-nvidia-570-generic-hwe-24.04": "6.8"})
        plan = drivers.plan(f)
        self.assertEqual(ids(plan), ["switch-open", "remove"])
        self.assertEqual(plan[0]["removes"], ["nvidia-driver-570"])
        self.assertIn("linux-modules-nvidia-570-generic-hwe-24.04", plan[1]["args"])

    def test_newer_recommended_version(self):
        f = facts("ubuntu", gpus=[dict(RTX, driver="nvidia")], ubuntu_drivers=drivers.parse_ubuntu_drivers(self.LIST, self.DEVICES),
                  packages={"nvidia-driver-550": "550"})
        self.assertIn("switch-version", ids(drivers.plan(f)))


class Debian(unittest.TestCase):
    def test_install_needs_headers(self):
        av = {"nvidia-driver": "535", "nvidia-open-kernel-dkms": "535", "firmware-misc-nonfree": "1",
              "linux-headers-6.12.5-200.fc41.x86_64": "6.12"}
        act = by_id(drivers.plan(facts("debian", available=av)), "install")
        self.assertEqual(act["args"], ["nvidia-driver", "nvidia-open-kernel-dkms", "firmware-misc-nonfree",
                                       "linux-headers-6.12.5-200.fc41.x86_64"])
        del av["linux-headers-6.12.5-200.fc41.x86_64"]
        f = facts("debian", available=av)
        self.assertEqual(drivers.plan(f), [])
        self.assertIn("headers", drivers.notes(f)[0]["text"])

    def test_non_free_missing(self):
        f = facts("debian", available={"mesa-vulkan-drivers": "1"})
        self.assertEqual(drivers.plan(f), [])
        self.assertIn("non-free", drivers.notes(f)[0]["text"])


class Arch(unittest.TestCase):
    AV = {"nvidia-open-dkms": "570.86-1", "nvidia-dkms": "570.86-1", "nvidia-utils": "570.86-1", "lib32-nvidia-utils": "570.86-1",
          "linux-headers": "6.12-1", "linux-lts-headers": "6.6-1"}

    def test_install_for_every_kernel(self):
        f = facts("arch", repos={"kernels": ["linux", "linux-lts"]}, available=self.AV)
        act = by_id(drivers.plan(f), "install")
        self.assertEqual(act["args"], ["nvidia-open-dkms", "nvidia-utils", "linux-headers", "linux-lts-headers", "lib32-nvidia-utils"])
        self.assertIn("mkinitcpio -P", act["script"])

    def test_old_card_no_longer_supported(self):
        av = dict(self.AV, **{"nvidia-dkms": "590.1-1"})
        f = facts("arch", gpus=[GTX], repos={"kernels": ["linux"]}, available=av)
        self.assertEqual(drivers.plan(f), [])
        self.assertIn("nvidia-580xx-dkms", drivers.notes(f)[0]["text"])

    def test_switch(self):
        f = facts("arch", gpus=[dict(RTX, driver="nvidia")], repos={"kernels": ["linux"]}, available=self.AV,
                  packages={"nvidia-dkms": "570", "nvidia-utils": "570"}, nvidia={"built": "570", "loaded": "570"})
        plan = drivers.plan(f)
        self.assertEqual(ids(plan), ["switch-open", "remove"])
        self.assertIn("--ask=4", plan[0]["script"])
        self.assertEqual(plan[1]["args"], ["nvidia-dkms", "nvidia-utils"])


class Others(unittest.TestCase):
    def test_suse_with_and_without_the_repository(self):
        act = by_id(drivers.plan(facts("suse", repos={"nvidia_repo": "NVIDIA"})), "install")
        self.assertEqual(act["args"], ["NVIDIA"])
        act = by_id(drivers.plan(facts("suse", repos={"nvidia_repo": ""}, available={"openSUSE-repos-Tumbleweed-NVIDIA": "1"})), "install")
        self.assertEqual(act["args"], ["openSUSE-repos-Tumbleweed-NVIDIA"])
        f = facts("suse", repos={"nvidia_repo": ""})
        self.assertEqual(drivers.plan(f), [])
        self.assertTrue(drivers.notes(f))

    def test_void(self):
        self.assertEqual(by_id(drivers.plan(facts("void", available={"nvidia": "570"})), "install")["args"], ["nvidia"])
        self.assertIn("void-repo-nonfree", by_id(drivers.plan(facts("void", available={"void-repo-nonfree": "9"})), "install")["script"])

    def test_images_and_unknown_systems_only_explain(self):
        for how in ("image", "other"):
            f = facts(how, available={"akmod-nvidia": "570"})
            self.assertEqual(drivers.plan(f), [])
            self.assertTrue(drivers.notes(f))

    def test_nvidias_own_installer_is_left_alone(self):
        f = facts("fedora", gpus=[dict(RTX, driver="nvidia")], runfile=True, repos={"rpmfusion": True}, available={"akmod-nvidia": "1"},
                  nvidia={"built": "570", "loaded": "570"})
        self.assertEqual(drivers.plan(f), [])
        self.assertIn("nvidia-uninstall", drivers.notes(f)[0]["text"])
        self.assertEqual(drivers.describe(f)[0][0]["summary"]["origin"], "Installed with NVIDIA’s own installer")


class OpenSourceDrivers(unittest.TestCase):
    def test_never_removed(self):
        for how in ("fedora", "ubuntu", "debian", "arch", "suse", "void"):
            plan = drivers.plan(facts(how, gpus=[RADEON, INTEL], packages={"mesa-vulkan-drivers": "1", "vulkan-radeon": "1"}))
            self.assertFalse([a for a in plan if a["kind"] == "remove"], how)

    def test_vulkan_only_if_missing_and_available(self):
        f = facts("arch", gpus=[RADEON], vulkan=["lvp"], available={"vulkan-radeon": "24.3"})
        self.assertEqual(by_id(drivers.plan(f), "vulkan")["args"], ["vulkan-radeon"])
        self.assertEqual(drivers.plan(facts("arch", gpus=[RADEON], available={"vulkan-radeon": "24.3"})), [])  # it is there
        self.assertEqual(drivers.plan(facts("arch", gpus=[RADEON], vulkan=["lvp"])), [])                    # not offered

    def test_firmware_when_no_driver_is_in_use(self):
        f = facts("fedora", gpus=[dict(RADEON, driver="")], available={"amd-gpu-firmware": "2025"})
        self.assertEqual(by_id(drivers.plan(f), "firmware")["args"], ["amd-gpu-firmware"])
        self.assertEqual(drivers.describe(f)[0][0]["status"]["state"], "problem")

    def test_described_as_part_of_the_kernel(self):
        cards, _notes = drivers.describe(facts("fedora", gpus=[RADEON, INTEL]))
        self.assertEqual([c["summary"]["name"] for c in cards], ["AMDGPU", "Intel i915"])
        self.assertEqual(cards[0]["summary"]["origin"], "Part of the Linux kernel")
        self.assertEqual(cards[0]["summary"]["version"], "24.3.1")
        self.assertTrue(all(c["vulkan"] for c in cards))


class Status(unittest.TestCase):
    def test_states(self):
        pk = {"akmod-nvidia": "570", "xorg-x11-drv-nvidia": "570"}
        on = dict(RTX, driver="nvidia")
        self.assertEqual(drivers.status(on, facts("fedora", nvidia={"built": "575", "loaded": "570"}))["state"], "restart")
        self.assertEqual(drivers.status(RTX, facts("fedora", packages=pk, nvidia={"built": "570"}))["state"], "restart")
        self.assertEqual(drivers.status(RTX, facts("fedora", packages=pk, secure_boot=True, nvidia={"built": "570"}))["state"], "problem")
        self.assertEqual(drivers.status(RTX, facts("fedora", packages=pk))["state"], "problem")  # not built
        self.assertEqual(drivers.status(RTX, facts("fedora"))["state"], "ok")                    # Nouveau
        self.assertEqual(drivers.status(dict(RTX, driver=""), facts("fedora", nouveau_blocked=True))["state"], "problem")
        self.assertEqual(drivers.status(dict(RTX, driver="vfio-pci"), facts("fedora"))["state"], "off")


class Previews(unittest.TestCase):
    def test_apt(self):
        text = ("Inst libnvidia-gl-570 (570.86.16-0ubuntu1 Ubuntu:24.04/noble-updates [amd64])\n"
                "Remv xserver-xorg-video-nouveau [1:1.0.17-2build1]\nPurg nvidia-driver-550 [550.1] (Ubuntu)\n"
                "Conf libnvidia-gl-570 (570.86.16-0ubuntu1 Ubuntu:24.04/noble-updates [amd64])\n")
        r = drivers.parse_preview("apt", text)
        self.assertEqual(r["install"], [("libnvidia-gl-570", "570.86.16-0ubuntu1")])
        self.assertEqual([n for n, _v in r["remove"]], ["xserver-xorg-video-nouveau", "nvidia-driver-550"])

    def test_pacman(self):
        self.assertEqual(drivers.parse_preview("pacman", "nvidia-utils 570.86-1\ndkms 3.1-1\n")["install"][1], ("dkms", "3.1-1"))
        self.assertEqual(drivers.parse_preview("pacman", "nvidia-dkms 570.86-1\n", removing=True)["remove"], [("nvidia-dkms", "570.86-1")])

    def test_essential_packages_block(self):
        r = {"install": [], "remove": [("mesa-dri-drivers", "24"), ("nvidia-settings", "570"), ("gnome-shell", "47"),
                                       ("linux-firmware", "2025"), ("nvidia-gpu-firmware", "2025")]}
        self.assertEqual(drivers.blocked(r), ["gnome-shell", "linux-firmware", "mesa-dri-drivers", "nvidia-gpu-firmware"])

    def test_only_dry_runs(self):
        for argv in (["dnf", "remove", "-y", "nvidia-settings"], ["apt-get", "purge", "x"], ["sh", "-c", "x"],
                     ["pacman", "-Rns", "--noconfirm", "x"], ["dnf", "install", "--assumeno", "not-in-args"]):
            with self.assertRaises(ValueError):
                drivers.preview({"preview": [argv, "dnf"], "args": ["x", "nvidia-settings"], "kind": "remove"})


class Safety(unittest.TestCase):
    def test_every_action_is_well_formed(self):
        """For every system above: package names are safe, scripts get them as "$@", removals keep firmware."""
        everything = []
        for case in (Fedora, Ubuntu, Debian, Arch, Others, OpenSourceDrivers):
            for name in dir(case):
                if name.startswith("test_"):
                    everything.append((case, name))
        seen = []
        real_plan = drivers.plan

        def spy(f):
            out = real_plan(f)
            seen.extend(out)
            return out

        with mock.patch.object(drivers, "plan", spy):
            for case, name in everything:
                getattr(case(name), name)()
        self.assertGreater(len(seen), 20)
        for act in seen:
            for a in act["args"]:
                self.assertTrue(drivers.NAME.match(a) or act["kind"] == "terminal", a)
            for n in act["removes"]:
                self.assertFalse(drivers.KEEP.match(n) or drivers.ESSENTIAL.match(n), n)
            self.assertTrue(act["root"] or act["kind"] in ("terminal", "launch"))
            self.assertNotIn("\n", act["script"])

    def test_host_code_runs_on_python_3_7(self):
        path = os.path.join(os.path.dirname(drivers.__file__), "drivers.py")
        ast.parse(open(path, encoding="utf-8").read(), feature_version=(3, 7))

    def test_texts_have_no_unknown_placeholders(self):
        """Every {name} in a text for people is filled from its "fmt"."""
        source = open(drivers.__file__, encoding="utf-8").read()
        for text in re.findall(r'N_\("((?:[^"\\]|\\.)*)"', source):
            for name in re.findall(r"\{(\w+)\}", text):
                self.assertIn(name, ("version", "branch", "distro", "package"), text)


if __name__ == "__main__":
    unittest.main()
