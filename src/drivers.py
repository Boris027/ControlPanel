#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: graphics cards, their drivers, and what can be done about them on this distribution.

Runs like scanner.py. backend.py prepends PAYLOAD_JSON = '{"mode": …}':
  scan                            {"facts", "cards", "actions", "notes"}: what is there, and what can safely be changed
  preview  {"action": action}     what the package manager would install and remove for it, without changing anything
  terminal {"command": [argv]}    open a terminal for a command that needs typing (enrolling a key for Secure Boot)
  manager                         start the distribution's own driver tool (Nobara Driver Manager)
Prints one JSON document; {"error": text} if it didn't work.

Rules: a driver is only ever installed with this distribution's own package manager, from packages that its configured
repositories offer (on Fedora also from RPM Fusion, where Fedora itself points for it). The kernel's own drivers
(amdgpu, i915, xe, nouveau), Mesa and firmware are never removed. Nobara's drivers are left to Nobara's own tool, and a driver
installed with NVIDIA's own installer is left alone. Text for people is marked with N_() and translated by the app; its
{placeholders} are filled from "fmt". plan() and describe() depend on nothing but the facts, so they are tested with the facts
of other systems (tests/test_drivers.py).
"""
import glob
import json
import os
import re
import subprocess
import sys

from pm.base import N_, read_text, run, which

SYS = "/sys"
VENDORS = {"10de": "nvidia", "1002": "amd", "8086": "intel"}
PCI_IDS = ("/usr/share/hwdata/pci.ids", "/usr/share/misc/pci.ids", "/usr/share/pci.ids", "/run/current-system/sw/share/pci.ids")
EFI_SECURE_BOOT = "/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
VULKAN_DIRS = ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d", "/usr/local/share/vulkan/icd.d")
VULKAN_ICD = {"nvidia": ("nvidia", "nouveau"), "amd": ("radeon", "amd"), "intel": ("intel",)}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+:~-]*\Z")  # what a package name may look like before it goes into a command
RPMFUSION = "https://mirrors.rpmfusion.org/{0}/fedora/rpmfusion-{0}-release-$(rpm -E %fedora).noarch.rpm"
# Never removed, whatever a package manager wants to take along: without them there is no picture, or no system.
ESSENTIAL = re.compile(r"(mesa\S*|libgl1-mesa\S*|libegl\S*mesa\S*|Mesa\S*|kernel|kernel-core|kernel-modules\S*|linux|linux-image\S*|"
                       r"linux-generic\S*|linux-lts|linux-zen|linux-firmware\S*|firmware-linux\S*|kernel-firmware\S*|\S*gpu-firmware|"
                       r"xorg-x11-server\S*|xserver-xorg|xserver-xorg-core|xorg-server|xwayland|gnome-shell|mutter|plasma-workspace|"
                       r"kwin\S*|gdm\S*|sddm|lightdm|systemd|glibc|libc6|dracut|initramfs-tools|mkinitcpio|grub2?\S*|shim\S*|"
                       r"libdrm\S*|libglvnd\S*|vulkan-loader|libvulkan1|ubuntu-desktop\S*|kubuntu-desktop|task-\S+)\Z")


# ------------------------------------------------------------------ hardware
def read(path):
    return read_text(path).strip()


def pci_names(wanted):
    """{(vendor, device): (vendor name, device name)} from the pci.ids database (as in sysinfo.py)."""
    path = next((p for p in PCI_IDS if os.path.exists(p)), None)
    names, vendor, vendor_text = {}, None, ""
    vendors = {v for v, _d in wanted}
    if path:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("C "):
                    break
                if line[0] in "#\n" or line.startswith("\t\t"):
                    continue
                if line[0] != "\t":
                    vendor, vendor_text = line[:4], line[4:].strip()
                elif vendor in vendors and (vendor, line[1:5]) in wanted:
                    names[(vendor, line[1:5])] = (vendor_text, line[5:].strip())
    return names


def card_name(raw):
    """ "TU104 [GeForce RTX 2080 Rev. A]" -> "GeForce RTX 2080"."""
    marketing = re.search(r"\[(.+)\]$", raw)
    return re.sub(r"\s+Rev\. \w+$", "", marketing.group(1)) if marketing else raw


def nvidia_generation(device):
    """What the drivers of today can do for an NVIDIA chip, from its PCI device id (they are handed out in order):
    "turing" (2018 and later: the current driver, with the open or the proprietary kernel module), "maxwell" (Maxwell,
    Pascal, Volta: only the 580 series, the last one for them, with the proprietary module) or "kepler" (older: no current
    driver, Nouveau is what works)."""
    try:
        n = int(device, 16)
    except ValueError:
        return ""
    return "turing" if n >= 0x1E00 else "maxwell" if n >= 0x1340 else "kepler"


def gpus():
    found = []
    for path in sorted(glob.glob(f"{SYS}/bus/pci/devices/*")):
        if not read(f"{path}/class").startswith("0x03"):
            continue
        vid, did = (read(f"{path}/{k}")[2:].lower() for k in ("vendor", "device"))
        driver = f"{path}/driver"
        found.append({"slot": os.path.basename(path), "vendor": VENDORS.get(vid, "other"), "vendor_id": vid, "device_id": did,
                      "driver": os.path.basename(os.path.realpath(driver)) if os.path.islink(driver) else "",
                      "boot_vga": read(f"{path}/boot_vga") == "1"})
    names = pci_names({(g["vendor_id"], g["device_id"]) for g in found})
    for g in found:
        vendor, raw = names.get((g["vendor_id"], g["device_id"]), ("", ""))
        g["name"] = card_name(raw) or f"{g['vendor_id']}:{g['device_id']}"
        g["vendor_name"] = vendor
        g["generation"] = nvidia_generation(g["device_id"]) if g["vendor"] == "nvidia" else ""
    return found


def secure_boot():
    """True, False, or None if it can't be told."""
    if not os.path.isdir(f"{SYS}/firmware/efi"):
        return False  # started without UEFI: there is no Secure Boot
    try:
        with open(SYS + EFI_SECURE_BOOT, "rb") as f:
            data = f.read()
        return len(data) >= 5 and data[4] == 1  # 4 bytes of attributes, then the value
    except OSError:
        text = run(["mokutil", "--sb-state"], timeout=10)
        return True if "enabled" in text else False if "disabled" in text else None


def modinfo(text):
    """{"built": version, "flavour": open/proprietary, "signer": name} from the output of modinfo."""
    fields = {}
    for line in text.splitlines():
        key, _sep, value = line.partition(":")
        if key in ("version", "license", "signer", "filename") and key not in fields:
            fields[key] = value.strip()
    if not fields.get("filename"):
        return {}
    lic = fields.get("license", "")
    return {"built": fields.get("version", ""), "flavour": "open" if "GPL" in lic else "proprietary" if lic else "",
            "signer": fields.get("signer", "")}


def nvidia_module(kernel):
    """NVIDIA's kernel module as it is on the disk for this kernel, and the one that is loaded."""
    info = modinfo(run(["modinfo", "-k", kernel, "nvidia"], timeout=20))
    if os.path.isdir(f"{SYS}/module/nvidia"):
        info["loaded"] = read(f"{SYS}/module/nvidia/version")
        text = read_text("/proc/driver/nvidia/version")
        info["loaded_flavour"] = "open" if "Open Kernel Module" in text else "proprietary" if text else ""
    return info


def nouveau_blocked():
    """Is the open-source NVIDIA driver switched off (by the proprietary driver's packages)?"""
    if re.search(r"(modprobe\.blacklist|rd\.driver\.blacklist)=\S*nouveau|nouveau\.modeset=0", read_text("/proc/cmdline")):
        return True
    for path in glob.glob("/etc/modprobe.d/*.conf") + glob.glob("/usr/lib/modprobe.d/*.conf") + glob.glob("/lib/modprobe.d/*.conf"):
        if re.search(r"^\s*blacklist\s+nouveau\b", read_text(path), re.M):
            return True
    return False


def vulkan_icds():
    """ "radeon_icd.x86_64.json" -> "radeon"."""
    return sorted({os.path.basename(p).split("_icd")[0].split(".")[0] for d in VULKAN_DIRS for p in glob.glob(f"{d}/*.json")})


def mesa_version():
    for cmd in (["rpm", "-q", "--qf", "%{VERSION}\n", "mesa-dri-drivers"], ["rpm", "-q", "--qf", "%{VERSION}\n", "Mesa-dri"],
                ["dpkg-query", "-W", "-f", "${Version}\n", "libgl1-mesa-dri"], ["pacman", "-Q", "mesa"], ["xbps-query", "-p", "pkgver", "mesa"]):
        if which(cmd[0]):
            text = run(cmd, timeout=10)
            m = None if "not installed" in text else re.search(r"(\d+\.\d+[.\d]*)", text)
            if m:
                return m.group(1).rstrip(".")
    return ""


def natural(text):
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", text)]


def flavour(kernel):
    """ "6.12.5-200.fc41.x86_64" and "6.13.1-100.fc41.x86_64" are the same kind of kernel, "6.12.5-200.rt.fc41" is another."""
    return re.sub(r"\d+", "", kernel)


def newest_kernel(kernel):
    """The newest installed kernel of the same kind as `kernel` (by its version), "" if it can't be told."""
    found = [os.path.basename(os.path.dirname(p)) for d in ("/lib/modules", "/usr/lib/modules") for p in glob.glob(f"{d}/*/modules.dep")]
    found = [k for k in found if flavour(k) == flavour(kernel)]
    return max(found, key=natural) if found else ""


# ------------------------------------------------------- the distribution's way
def method(system):
    """How drivers are installed here."""
    ids = [system.get("id", "")] + list(system.get("like", []))
    if system.get("id") == "nobara":
        return "nobara"
    if system.get("immutable") or system.get("id") == "steamos":
        return "image"
    if which("ubuntu-drivers") and which("apt-get"):
        return "ubuntu"
    if system.get("family") == "debian" and which("apt-get"):
        return "debian"
    if "fedora" in ids and which("dnf", "dnf5"):
        return "fedora"
    if system.get("family") == "suse" and which("zypper"):
        return "suse"
    if system.get("family") == "arch" and which("pacman"):
        return "arch"
    if system.get("family") == "void" and which("xbps-install"):
        return "void"
    return "other"


# What may be a driver package, to know which of them are installed.
DRIVER_PACKAGES = re.compile(
    r"(akmod-nvidia\S*|kmod-nvidia\S*|dkms-nvidia|xorg-x11-drv-nvidia\S*|nvidia-\S+|libnvidia-\S+|linux-modules-nvidia-\S+|"
    r"linux-objects-nvidia-\S+|linux-signatures-nvidia-\S+|xserver-xorg-video-nvidia\S*|nvidia|nvidia-open|lib32-nvidia-utils|"
    r"lib32-opencl-nvidia|opencl-nvidia|firmware-nvidia-gsp)\Z")
# Never removed with the driver: firmware that the open-source driver needs, and tools that other things need.
KEEP = re.compile(r"(nvidia-gpu-firmware|kernel-firmware-nvidia\S*|linux-firmware\S*|nvidia-prime\S*|nvidia-container-\S+|"
                  r"nvidia-vaapi-driver|libnvidia-container\S*)\Z")
# The driver itself (not only some of its tools): installed if any of these is.
DRIVER_CORE = re.compile(r"(akmod-nvidia\S*|kmod-nvidia\S*|dkms-nvidia|xorg-x11-drv-nvidia|xorg-x11-drv-nvidia-\d+xx|nvidia-driver\S*|"
                         r"nvidia-dkms|nvidia-open|nvidia-open-dkms|nvidia|nvidia-lts|nvidia-utils|nvidia-kernel-dkms|"
                         r"nvidia-open-kernel-dkms|nvidia-video-G0\d|nvidia-open-driver\S*|nvidia-gl-G0\d|linux-modules-nvidia-\S+)\Z")


def installed_packages(how):
    if how in ("fedora", "nobara", "suse"):
        text = run(["rpm", "-qa", "--qf", "%{NAME} %{VERSION}\n"], timeout=60)
    elif how in ("ubuntu", "debian"):
        rows = (line.split("\t") for line in run(["dpkg-query", "-W", "-f", "${Package}\t${Version}\t${db:Status-Abbrev}\n"],
                                                  timeout=60).splitlines())
        text = "\n".join(f"{r[0]} {r[1]}" for r in rows if len(r) == 3 and r[2].startswith("ii"))
    elif how == "arch":
        text = run(["pacman", "-Q"], timeout=60)
    elif how == "void":
        text = "\n".join(re.sub(r"^ii (\S+)-([^-\s]+_\d+)\s.*", r"\1 \2", line) for line in run(["xbps-query", "-l"], timeout=60).splitlines())
    else:
        return {}
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and (DRIVER_PACKAGES.match(parts[0]) or parts[0] in ALL_CANDIDATES):
            out[parts[0]] = parts[1]
    return out


# Packages that plan() may offer, per method; it only offers those that the repositories really have.
CANDIDATES = {
    "fedora": ["akmod-nvidia", "xorg-x11-drv-nvidia-cuda", "akmod-nvidia-580xx", "xorg-x11-drv-nvidia-580xx-cuda",
               "mesa-vulkan-drivers", "amd-gpu-firmware", "intel-gpu-firmware"],
    "debian": ["nvidia-driver", "nvidia-kernel-dkms", "nvidia-open-kernel-dkms", "firmware-misc-nonfree", "mesa-vulkan-drivers",
               "firmware-amd-graphics"],
    "ubuntu": ["mesa-vulkan-drivers", "linux-firmware"],
    "arch": ["nvidia-open-dkms", "nvidia-dkms", "nvidia-utils", "lib32-nvidia-utils", "vulkan-radeon", "vulkan-intel",
             "linux-firmware", "linux-firmware-amdgpu", "linux-firmware-intel"],
    "suse": ["openSUSE-repos-Tumbleweed-NVIDIA", "openSUSE-repos-Slowroll-NVIDIA", "openSUSE-repos-Leap-NVIDIA",
             "libvulkan_radeon", "libvulkan_intel"],
    "void": ["nvidia", "void-repo-nonfree", "mesa-vulkan-radeon", "mesa-vulkan-intel", "linux-headers"],
}
ALL_CANDIDATES = {p for names in CANDIDATES.values() for p in names}


def available_packages(how, names):
    """{name: version} of the packages that the configured repositories offer (from their cached lists, without root)."""
    names = [n for n in names if NAME.match(n)]
    out = {}
    if not names:
        return out
    if how == "fedora":
        for line in run(["dnf", "repoquery", "-C", "--qf", "%{name} %{version}\n", "--latest-limit", "1", *names], timeout=120).splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] in names:
                out[parts[0]] = parts[1]
    elif how in ("ubuntu", "debian"):
        text = run(["apt-cache", "policy", *names], timeout=60)
        for name, cand in re.findall(r"^(\S+):\n(?:  .*\n)*?  Candidate: (\S+)", text + "\n", re.M):
            if cand != "(none)":
                out[name] = cand
    elif how == "arch":
        for block in run(["pacman", "-Si", *names], timeout=60).split("\n\n"):
            name, version = re.search(r"^Name\s*: (\S+)", block, re.M), re.search(r"^Version\s*: (\S+)", block, re.M)
            if name and version:
                out.setdefault(name.group(1), version.group(1))
    elif how == "suse":
        for line in run(["zypper", "--non-interactive", "--no-refresh", "search", "-x", "-s", *names], timeout=120).splitlines():
            cols = [c.strip() for c in line.split("|")]
            if len(cols) >= 6 and cols[1] in names:
                out.setdefault(cols[1], cols[3])
    elif how == "void":
        for name in names:
            version = run(["xbps-query", "-R", "-p", "pkgver", name], timeout=30).strip()
            if version:
                out[name] = version[len(name) + 1:]
    return out


def parse_ubuntu_drivers(listing, devices):
    """[{package, modules, recommended}] for NVIDIA, from `ubuntu-drivers list` and `ubuntu-drivers devices`."""
    recommended = set(re.findall(r"^driver\s*:\s*(\S+).*\brecommended\b", devices, re.M))
    out = []
    for line in listing.splitlines():
        m = re.match(r"(nvidia-driver-[^\s,]+),?\s*(?:\(kernel modules provided by ([^\s)]+)\))?\s*$", line.strip())
        if m and NAME.match(m.group(1)) and (not m.group(2) or NAME.match(m.group(2))):
            out.append({"package": m.group(1), "modules": m.group(2) or "", "recommended": m.group(1) in recommended})
    return out


def parse_repolist(text):
    """RPM Fusion's state from `dnf repolist --all` (columns: id, name…, enabled/disabled)."""
    repos = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1] in ("enabled", "disabled"):
            repos[parts[0]] = parts[-1] == "enabled"
    return {"rpmfusion": any(on for r, on in repos.items() if r.startswith("rpmfusion-nonfree")),
            "nvidia_repo": "rpmfusion-nonfree-nvidia-driver" in repos}


def repositories(how):
    """What matters about the configured repositories."""
    if how == "fedora":
        return dict(parse_repolist(run(["dnf", "repolist", "--all"], timeout=60)), dnf5="dnf5" in run(["dnf", "--version"], timeout=20))
    if how == "suse":
        alias = re.search(r"^\s*\d+\s*\|\s*([^|\s]+)\s*\|.*download\.nvidia\.com", run(["zypper", "--non-interactive", "lr", "-u"], timeout=60),
                          re.M)
        return {"nvidia_repo": alias.group(1) if alias else ""}
    if how == "arch":
        return {"kernels": [k for k in re.findall(r"^(linux(?:-[a-z0-9]+)?) ", run(["pacman", "-Q"], timeout=60), re.M)
                            if not re.search(r"-(headers|firmware|api|docs|tools)", k)]}
    if how == "nobara":
        return {"branch": read("/etc/nobara/nvidia-branch"), "manager": bool(which("nobara-driver-manager"))}
    return {}


def collect(system):
    kernel = os.uname().release
    how = method(system)
    found = gpus()
    facts = {"method": how, "distro": system.get("pretty") or system.get("name", ""), "kernel": kernel, "secure_boot": secure_boot(),
             "kernel_ok": any(os.path.isdir(f"{d}/{kernel}") for d in ("/lib/modules", "/usr/lib/modules")),
             "newest_kernel": newest_kernel(kernel), "gpus": found, "vulkan": vulkan_icds(), "mesa": mesa_version(),
             "packages": installed_packages(how), "repos": repositories(how), "available": {}, "ubuntu_drivers": [],
             "nouveau_blocked": False, "nvidia": {}, "runfile": False}
    if any(g["vendor"] == "nvidia" for g in found):
        facts["nvidia"] = nvidia_module(kernel)
        facts["nouveau_blocked"] = nouveau_blocked()
        facts["runfile"] = bool(which("nvidia-uninstall")) or os.path.exists("/var/lib/nvidia/log")
        if how == "ubuntu":
            facts["ubuntu_drivers"] = parse_ubuntu_drivers(run(["ubuntu-drivers", "list"], timeout=180),
                                                           run(["ubuntu-drivers", "devices"], timeout=180))
    wanted = list(CANDIDATES.get(how, []))
    if how == "arch":
        wanted += [k + "-headers" for k in facts["repos"].get("kernels", [])]
    if how == "debian":
        wanted.append("linux-headers-" + kernel)
    facts["available"] = available_packages(how, wanted)
    return facts


# ------------------------------------------------------------- understanding
def driver_installed(facts):
    """Is NVIDIA's driver installed with packages?"""
    return any(DRIVER_CORE.match(p) for p in facts.get("packages", {}))


def by_installer(facts):
    """Was NVIDIA's driver installed with NVIDIA's own installer (not with packages)?"""
    return bool(facts.get("runfile")) and not driver_installed(facts)


def status(gpu, facts):
    """{"state": ok/restart/problem/off, "text", "fmt"} of one card."""
    nv = facts.get("nvidia", {})
    driver = gpu["driver"]

    def say(state, text, **fmt):
        return {"state": state, "text": text, "fmt": fmt}

    if driver == "vfio-pci":
        return say("off", N_("Reserved for virtual machines"))
    if gpu["vendor"] != "nvidia":
        return say("ok", N_("Working")) if driver else say("problem", N_("No driver is in use. Its firmware may be missing"))
    if driver == "nvidia":
        if nv.get("built") and nv.get("loaded") and nv["built"] != nv["loaded"]:
            return say("restart", N_("Restart to use version {version}"), version=nv["built"])
        return say("ok", N_("Working"))
    if nv.get("built") and driver_installed(facts):
        if facts.get("secure_boot") and not nv.get("signer"):
            return say("problem", N_("NVIDIA’s driver isn’t loaded: its kernel module isn’t signed for Secure Boot"))
        if facts.get("secure_boot"):
            return say("restart", N_("NVIDIA’s driver is installed: restart to use it. If it still isn’t used, Secure Boot "
                                     "doesn’t know its key yet"))
        return say("restart", N_("NVIDIA’s driver is installed: restart to use it"))
    if driver_installed(facts) and not nv.get("built"):
        return say("problem", N_("NVIDIA’s driver is installed, but its kernel module isn’t built for this kernel"))
    if driver == "nouveau":
        return say("ok", N_("Working"))
    if facts.get("nouveau_blocked"):
        return say("problem", N_("No driver is in use: the open-source driver is switched off"))
    return say("problem", N_("No driver is in use"))


KERNEL_DRIVERS = {"nouveau": "Nouveau", "amdgpu": "AMDGPU", "radeon": "Radeon", "i915": "Intel i915", "xe": "Intel Xe"}


def summary(gpu, facts):
    """The driver of a card, in words: {"name", "detail", "version", "origin", "fmt"}."""
    nv = facts.get("nvidia", {})
    d = gpu["driver"]
    how = facts["method"]
    fmt = {"distro": facts.get("distro", ""), "branch": ""}
    if d == "nvidia":
        flavour = nv.get("loaded_flavour") or nv.get("flavour")
        detail = {"open": N_("NVIDIA’s open kernel module"), "proprietary": N_("NVIDIA’s proprietary kernel module")}.get(flavour, "")
        if how == "nobara":
            branch = facts.get("repos", {}).get("branch", "")
            fmt["branch"] = {"production": "Production", "new-feature": "New Feature"}.get(branch, branch)
            origin = N_("Installed by Nobara ({branch} drivers)") if fmt["branch"] else N_("Installed by Nobara")
        elif by_installer(facts):
            origin = N_("Installed with NVIDIA’s own installer")
        elif any(p.startswith("akmod-nvidia") for p in facts.get("packages", {})):
            origin = N_("Installed from RPM Fusion")
        else:
            origin = N_("Installed from the repositories of {distro}")
        return {"name": "NVIDIA", "detail": detail, "version": nv.get("loaded", ""), "origin": origin, "fmt": fmt}
    if d in KERNEL_DRIVERS:
        return {"name": KERNEL_DRIVERS[d], "detail": N_("Open source, with Mesa"), "version": facts.get("mesa", ""),
                "origin": N_("Part of the Linux kernel"), "fmt": fmt}
    if d == "vfio-pci":
        return {"name": "VFIO", "detail": "", "version": "", "origin": N_("Part of the Linux kernel"), "fmt": fmt}
    return {"name": d, "detail": "", "version": "", "origin": "", "fmt": fmt}


def has_vulkan(gpu, facts):
    return any(i.startswith(VULKAN_ICD.get(gpu["vendor"], ("-",))) for i in facts.get("vulkan", []))


def describe(facts):
    """Every card with its status and driver, and notes about the whole system."""
    cards = [dict(g, status=status(g, facts), summary=summary(g, facts), vulkan=has_vulkan(g, facts)) for g in facts.get("gpus", [])]
    return cards, notes(facts)


def note(text, kind="info", **fmt):
    return {"text": text, "kind": kind, "fmt": fmt}


def notes(facts):
    """What people should know before they change anything, and what to do where Control Panel can't change drivers."""
    how = facts["method"]
    out = []
    nvidia = [g for g in facts.get("gpus", []) if g["vendor"] == "nvidia"]
    pk, av = facts.get("packages", {}), facts.get("available", {})
    if not facts.get("kernel_ok", True):
        out.append(note(N_("The kernel that runs now was replaced by an update. Restart the computer before you change drivers."), "warning"))
    elif how == "fedora" and facts.get("newest_kernel") and facts["newest_kernel"] != facts.get("kernel"):
        out.append(note(N_("A newer kernel is installed. Restart into it before you install or change a driver, so that the driver is "
                           "built for the kernel that runs."), "warning"))
    if how == "nobara" and nvidia:
        if any(p.startswith("akmod-nvidia") for p in pk):
            out.append(note(N_("RPM Fusion’s NVIDIA driver (akmod-nvidia) is installed next to Nobara’s. The two get in each other’s "
                               "way: remove akmod-nvidia, and keep Nobara’s driver."), "warning"))
        if not facts.get("repos", {}).get("manager"):
            out.append(note(N_("Nobara’s drivers are installed with Nobara Driver Manager, which isn’t installed. Install the package "
                               "nobara-driver-manager to get it."), "warning"))
    if by_installer(facts) and nvidia:
        out.append(note(N_("NVIDIA’s driver was installed with NVIDIA’s own installer. Control Panel doesn’t change it, so that packages "
                           "don’t get mixed with it. Run “sudo nvidia-uninstall” first to use the driver of your distribution."),
                        "warning"))
    if how == "image":
        out.append(note(N_("Drivers are part of the image of this system. Use its own way to get them: on Bazzite and other Universal "
                           "Blue systems an image with NVIDIA’s driver, on Fedora Atomic RPM Fusion with rpm-ostree.")))
    elif how == "other":
        out.append(note(N_("Control Panel shows the drivers of this distribution, but doesn’t install them. Use its own tools for that.")))
    if any(g.get("generation") == "kepler" for g in nvidia):
        out.append(note(N_("This NVIDIA card is too old for NVIDIA’s current drivers. The open-source driver Nouveau, which is part of the "
                           "kernel, is the one that works with it.")))
    if how == "arch" and any(g.get("generation") == "maxwell" for g in nvidia) and not driver_installed(facts) and \
            int(re.match(r"\d*", av.get("nvidia-dkms", "")).group() or 0) >= 590:
        out.append(note(N_("Arch’s NVIDIA driver no longer supports this card. The 580 series, the last one for it, is in the AUR as "
                           "nvidia-580xx-dkms.")))
    if how == "debian" and nvidia and not driver_installed(facts):
        if "nvidia-driver" not in av:
            out.append(note(N_("NVIDIA’s driver is in Debian’s non-free component, which isn’t switched on. Add “contrib non-free "
                               "non-free-firmware” to your software sources, then reload them.")))
        elif "linux-headers-" + facts.get("kernel", "") not in av:
            out.append(note(N_("The kernel headers for the kernel that runs aren’t available, so the driver can’t be built. Update the "
                               "system and restart first.")))
    if how == "suse" and nvidia and not driver_installed(facts) and not facts.get("repos", {}).get("nvidia_repo") and not any(
            p.startswith("openSUSE-repos-") for p in av):
        out.append(note(N_("Add NVIDIA’s repository for openSUSE first, in YaST or with the package openSUSE-repos-…-NVIDIA.")))
    return out


# ------------------------------------------------------------------- planning
def action(aid, gpu, title, explain, script="", args=(), preview=None, restart=False, warnings=(), packages=(), removes=(),
           kind="change", root=True, fmt=None):
    """One thing that can be done. `script` runs with sh, as administrator if `root`, with `args` as "$@"; `preview` is a dry
    run (argv, how its output reads) that needs no administrator rights."""
    for a in args:
        if not isinstance(a, str) or "\n" in a:
            raise ValueError(f"Unexpected argument: {a!r}")
    return {"id": aid, "gpu": gpu, "title": title, "explain": explain, "script": script, "args": list(args), "preview": preview,
            "restart": restart, "warnings": [w for w in warnings if w], "packages": list(packages), "removes": list(removes),
            "kind": kind, "root": root, "fmt": fmt or {}}


def _installed(facts, pattern):
    return sorted(p for p in facts.get("packages", {}) if re.match(pattern + r"\Z", p) and not KEEP.match(p))


SECURE_BOOT = N_("Secure Boot is on. The driver’s kernel module is signed with a key of this computer, which Secure Boot has to learn "
                 "once: afterwards, “Enroll the key for Secure Boot” appears here.")
DISPLAY = N_("This card shows your screen. If something goes wrong, the screen may stay black until you choose an older kernel or "
             "the recovery mode when the computer starts.")
INSTALL = {"fedora": 'dnf install -y "$@"', "ubuntu": 'env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"',
           "debian": 'env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"', "arch": 'pacman -S --needed --noconfirm "$@"',
           "suse": 'zypper --non-interactive install "$@"', "void": 'xbps-install -Sy "$@"'}
REMOVE = {"fedora": 'dnf remove -y "$@"', "ubuntu": 'env DEBIAN_FRONTEND=noninteractive apt-get purge -y "$@"',
          "debian": 'env DEBIAN_FRONTEND=noninteractive apt-get purge -y "$@"', "arch": 'pacman -Rns --noconfirm "$@"',
          "suse": 'zypper --non-interactive remove "$@"', "void": 'xbps-remove -Ry "$@"'}
# Rebuilding the initial ramdisk after the driver changed, with whatever tool the system uses.
INITRAMFS = ("if command -v dracut >/dev/null 2>&1; then dracut -f --regenerate-all; "
             "elif command -v mkinitcpio >/dev/null 2>&1; then mkinitcpio -P; "
             "elif command -v update-initramfs >/dev/null 2>&1; then update-initramfs -u -k all; fi")
# Fedora: akmods builds the kernel module; it must be ready before the restart, or there is no driver after it.
AKMODS = ('akmods --force --kernels "$(uname -r)"; if ! modinfo -k "$(uname -r)" nvidia >/dev/null 2>&1; then '
          'echo "The kernel module of the driver could not be built."; tail -n 40 /var/cache/akmods/nvidia/*.failed.log 2>/dev/null; '
          'exit 1; fi')


def _preview(how, verb, names):
    if how == "fedora":
        return ["dnf", verb, "--assumeno", *names], "dnf"
    if how in ("ubuntu", "debian"):
        return ["apt-get", "-s", "purge" if verb == "remove" else verb, *names], "apt"
    if how == "arch":
        return ["pacman", "-Rnsp" if verb == "remove" else "-Sp", *([] if verb == "remove" else ["--needed"]),
                "--print-format", "%n %v", *names], "pacman"
    return None


def _install(aid, slot, how, names, title, explain, restart=False, warnings=(), then="", fmt=None):
    names = [n for n in names if NAME.match(n)]
    return action(aid, slot, title, explain, INSTALL[how] + (" && " + then if then else ""), names, preview=_preview(how, "install", names),
                  restart=restart, warnings=warnings, packages=names, fmt=fmt)


def _remove(slot, how, names, gpu, then=""):
    names = [n for n in names if NAME.match(n)]
    return action("remove", slot, N_("Uninstall NVIDIA’s driver"),
                  N_("After a restart, the open-source driver Nouveau, which is part of the kernel, takes over. It is fine for the "
                     "desktop, but much slower in games."), REMOVE[how] + (" && { " + then + "; }" if then else ""), names,
                  preview=_preview(how, "remove", names), restart=True, warnings=[DISPLAY if gpu.get("boot_vga") else ""],
                  removes=names, kind="remove")


def plan(facts):
    """Every action that is possible and safe here. Pure: depends on nothing but `facts`."""
    out = []
    how = facts["method"]
    av = facts.get("available", {})
    if not facts.get("kernel_ok", True):
        return out  # nothing can be built or loaded for the kernel that runs until a restart
    for gpu in facts.get("gpus", []):
        if gpu["vendor"] == "nvidia":
            out += _plan_nvidia(gpu, facts, how, av)
        elif gpu["vendor"] in ("amd", "intel"):
            out += _plan_open(gpu, facts, how, av)
    nv = facts.get("nvidia", {})
    key = {"fedora": "/etc/pki/akmods/certs/public_key.der", "debian": "/var/lib/dkms/mok.pub", "arch": "/var/lib/dkms/mok.pub",
           "void": "/var/lib/dkms/mok.pub"}.get(how)
    if facts.get("secure_boot") and key and nv.get("built") and not nv.get("loaded") and driver_installed(facts):
        out.append(action("enroll", "", N_("Enroll the key for Secure Boot"),
                          N_("Secure Boot only loads kernel modules whose key it knows. A terminal opens: choose a password there. "
                             "When the computer restarts, choose “Enroll MOK” on the blue screen and type the same password."),
                          args=["sudo", "mokutil", "--import", key], kind="terminal", root=False, restart=True))
    return out


def _plan_open(gpu, facts, how, av):
    """AMD and Intel: their drivers are part of the kernel and of Mesa. Only what is missing can be added, nothing is removed."""
    out = []
    if how not in INSTALL:
        return out
    slot, vendor, pk = gpu["slot"], gpu["vendor"], facts.get("packages", {})
    vulkan = {"fedora": "mesa-vulkan-drivers", "debian": "mesa-vulkan-drivers", "ubuntu": "mesa-vulkan-drivers",
              "arch": {"amd": "vulkan-radeon", "intel": "vulkan-intel"}[vendor],
              "suse": {"amd": "libvulkan_radeon", "intel": "libvulkan_intel"}[vendor],
              "void": {"amd": "mesa-vulkan-radeon", "intel": "mesa-vulkan-intel"}[vendor]}[how]
    if not has_vulkan(gpu, facts) and vulkan in av and vulkan not in pk:
        out.append(_install("vulkan", slot, how, [vulkan], N_("Add Vulkan support"),
                            N_("Games and many programs draw with Vulkan. Its driver for this card is part of Mesa, and it isn’t installed.")))
    if not gpu["driver"]:
        firmware = {"fedora": {"amd": "amd-gpu-firmware", "intel": "intel-gpu-firmware"}, "debian": {"amd": "firmware-amd-graphics"},
                    "ubuntu": {"amd": "linux-firmware", "intel": "linux-firmware"},
                    "arch": {"amd": "linux-firmware-amdgpu", "intel": "linux-firmware-intel"}}.get(how, {}).get(vendor)
        if how == "arch" and firmware not in av:
            firmware = "linux-firmware"
        if firmware and firmware in av and firmware not in pk:
            out.append(_install("firmware", slot, how, [firmware], N_("Install the firmware"),
                                N_("The card has no driver in use. Its driver is part of the kernel, but it needs firmware files."),
                                restart=True))
    return out


def _plan_nvidia(gpu, facts, how, av):
    slot, gen = gpu["slot"], gpu.get("generation", "")
    if how == "nobara":
        if not facts.get("repos", {}).get("manager"):
            return []
        return [action("nobara", slot, N_("Open Nobara Driver Manager"),
                       N_("Nobara has its own NVIDIA drivers, signed for Secure Boot, in its own repositories. Install them, switch "
                          "between Production and New Feature or remove them with Nobara Driver Manager, so that nothing gets "
                          "installed twice. Their updates come with the system’s updates."), kind="launch", root=False)]
    if how not in INSTALL or gen == "kepler" or by_installer(facts):
        return []
    return {"fedora": _plan_fedora, "ubuntu": _plan_ubuntu, "debian": _plan_debian, "arch": _plan_arch, "suse": _plan_suse,
            "void": _plan_void}[how](gpu, facts, av, slot, gen)


def _switch(aid, slot, script, args, display, packages=(), removes=(), preview=None):
    title, explain = {
        "switch-open": (N_("Switch to NVIDIA’s open kernel module"),
                        N_("NVIDIA recommends its open kernel module for this card. Only the part in the kernel changes, the rest of "
                           "the driver stays the same.")),
        "switch-proprietary": (N_("Switch to NVIDIA’s proprietary kernel module"),
                               N_("The older kernel module that isn’t open source. Only needed if something doesn’t work with the "
                                  "open one.")),
    }[aid]
    return action(aid, slot, title, explain, script, args, preview=preview, restart=True, warnings=[display], packages=packages,
                  removes=removes)


def _plan_fedora(gpu, facts, av, slot, gen):
    out = []
    repo, pk, nv = facts.get("repos", {}), facts.get("packages", {}), facts.get("nvidia", {})
    display = DISPLAY if gpu.get("boot_vga") else ""
    newer = bool(facts.get("newest_kernel")) and facts["newest_kernel"] != facts.get("kernel")
    if not driver_installed(facts):
        if newer:
            return out  # akmods would build for the wrong kernel: see notes()
        main, cuda = ("akmod-nvidia", "xorg-x11-drv-nvidia-cuda") if gen != "maxwell" else ("akmod-nvidia-580xx",
                                                                                          "xorg-x11-drv-nvidia-580xx-cuda")
        sb = SECURE_BOOT if facts.get("secure_boot") else ""
        if repo.get("rpmfusion") and main in av:
            out.append(_install("install", slot, "fedora", [main, cuda] if cuda in av else [main], N_("Install NVIDIA’s driver"),
                                N_("NVIDIA’s driver from RPM Fusion, with CUDA. Its kernel module is built for your kernel now, which "
                                   "takes a few minutes."), restart=True, warnings=[sb], then=AKMODS))
        elif not repo.get("rpmfusion") and gen == "turing":
            if repo.get("nvidia_repo"):
                enable = ("dnf config-manager setopt rpmfusion-nonfree-nvidia-driver.enabled=1" if repo.get("dnf5")
                          else "dnf config-manager --set-enabled rpmfusion-nonfree-nvidia-driver")
                text = N_("Fedora has NVIDIA’s driver in a repository of RPM Fusion that is switched off. It is switched on, then "
                          "the driver is installed and its kernel module is built for your kernel, which takes a few minutes.")
            else:
                enable = 'dnf install -y "{0}" "{1}"'.format(RPMFUSION.format("free"), RPMFUSION.format("nonfree"))
                text = N_("NVIDIA’s driver for Fedora is in RPM Fusion, the repository that Fedora points to for it. It is added, "
                          "then the driver is installed and its kernel module is built for your kernel, which takes a few minutes.")
            out.append(action("install", slot, N_("Install NVIDIA’s driver"), text,
                              f"{enable} && dnf install -y akmod-nvidia xorg-x11-drv-nvidia-cuda && {AKMODS}", [],
                              restart=True, warnings=[sb], packages=["akmod-nvidia", "xorg-x11-drv-nvidia-cuda"]))
        return out
    akmod = any(p.startswith("akmod-nvidia") for p in pk)
    if akmod and not nv.get("built") and not newer:
        out.append(action("rebuild", slot, N_("Build the kernel module"),
                          N_("The driver is installed, but its kernel module isn’t built for the kernel that runs now."), AKMODS,
                          restart=True))
    if akmod and gen == "turing" and nv.get("built") and not newer:
        macro = "/etc/rpm/macros.nvidia-kmod"
        check = ('akmods --force --rebuild --kernels "$(uname -r)"; modinfo -k "$(uname -r)" -F license nvidia | grep -q "{0}" || '
                 '{{ echo "The kernel module could not be rebuilt."; tail -n 40 /var/cache/akmods/nvidia/*.failed.log 2>/dev/null; exit 1; }}')
        if nv.get("flavour") == "proprietary":
            out.append(_switch("switch-open", slot, f'echo "%_with_kmod_nvidia_open 1" > {macro} && ' + check.format("GPL"), [], display))
        elif nv.get("flavour") == "open":
            out.append(_switch("switch-proprietary", slot, f"rm -f {macro} && " + check.format("NVIDIA"), [], display))
    names = _installed(facts, r"(akmod-nvidia\S*|kmod-nvidia\S*|xorg-x11-drv-nvidia\S*|nvidia-\S+|libnvidia-\S+)")
    if names:
        out.append(_remove(slot, "fedora", names, gpu, then="rm -f /etc/rpm/macros.nvidia-kmod; if command -v grubby >/dev/null 2>&1; "
                           "then grubby --update-kernel=ALL --remove-args='rd.driver.blacklist=nouveau modprobe.blacklist=nouveau "
                           "nvidia-drm.modeset=1'; fi; " + INITRAMFS))
    return out


def _ubuntu_install(aid, slot, d, title, explain, warnings=(), fmt=None):
    names = [d["package"]] + ([d["modules"]] if d["modules"] else [])
    return _install(aid, slot, "ubuntu", names, title, explain, restart=True, warnings=warnings, fmt=fmt)


def _plan_ubuntu(gpu, facts, av, slot, gen):
    out = []
    pk = facts.get("packages", {})
    display = DISPLAY if gpu.get("boot_vga") else ""
    offered = [d for d in facts.get("ubuntu_drivers", []) if not d["package"].endswith("-server")]
    current = next((d for d in offered if d["package"] in pk), None)
    best = next((d for d in offered if d["recommended"]), offered[0] if offered else None)
    if not driver_installed(facts) and best:
        out.append(_ubuntu_install("install", slot, best, N_("Install NVIDIA’s driver"),
                                   N_("The driver that Ubuntu recommends for this card ({package}), with kernel modules that are "
                                      "signed for Secure Boot."), fmt={"package": best["package"]}))
    if current:
        base = re.sub(r"-open$", "", current["package"])
        twin = next((d for d in offered if d is not current and re.sub(r"-open$", "", d["package"]) == base), None)
        if twin:
            names = [twin["package"]] + ([twin["modules"]] if twin["modules"] else [])
            out.append(_switch("switch-open" if twin["package"].endswith("-open") else "switch-proprietary", slot, INSTALL["ubuntu"],
                               names, display, packages=names, removes=[current["package"]],
                               preview=_preview("ubuntu", "install", names)))
        if best and re.sub(r"-open$", "", best["package"]) != base:
            out.append(_ubuntu_install("switch-version", slot, best, N_("Switch to {package}"),
                                       N_("The driver version that Ubuntu recommends for this card now."), [display],
                                       fmt={"package": best["package"]}))
    if driver_installed(facts):
        names = _installed(facts, r"(nvidia-\S+|libnvidia-\S+|linux-modules-nvidia-\S+|linux-objects-nvidia-\S+|"
                                  r"linux-signatures-nvidia-\S+|xserver-xorg-video-nvidia\S*)")
        if names:
            out.append(_remove(slot, "ubuntu", names, gpu, then=INITRAMFS))
    return out


def _plan_debian(gpu, facts, av, slot, gen):
    out = []
    pk = facts.get("packages", {})
    display = DISPLAY if gpu.get("boot_vga") else ""
    headers = "linux-headers-" + facts.get("kernel", "")
    if not driver_installed(facts):
        if "nvidia-driver" in av and headers in av:
            names = ["nvidia-driver"] + (["nvidia-open-kernel-dkms"] if gen == "turing" and "nvidia-open-kernel-dkms" in av else []) + \
                [n for n in ("firmware-misc-nonfree", headers) if n in av]
            out.append(_install("install", slot, "debian", names, N_("Install NVIDIA’s driver"),
                                N_("NVIDIA’s driver from Debian’s non-free component. Its kernel module is built for your kernel "
                                   "with DKMS, which takes a few minutes."), restart=True,
                                warnings=[SECURE_BOOT if facts.get("secure_boot") else ""], then=INITRAMFS))
        return out
    for have, want, aid in (("nvidia-kernel-dkms", "nvidia-open-kernel-dkms", "switch-open"),
                            ("nvidia-open-kernel-dkms", "nvidia-kernel-dkms", "switch-proprietary")):
        if have in pk and want in av and (gen == "turing" or aid == "switch-proprietary"):
            out.append(_switch(aid, slot, INSTALL["debian"] + " && " + INITRAMFS, [want], display, packages=[want], removes=[have],
                               preview=_preview("debian", "install", [want])))
            break
    names = _installed(facts, r"(nvidia-\S+|libnvidia-\S+|xserver-xorg-video-nvidia\S*|firmware-nvidia-gsp)")
    if names:
        out.append(_remove(slot, "debian", names, gpu, then=INITRAMFS))
    return out


def _plan_arch(gpu, facts, av, slot, gen):
    out = []
    pk = facts.get("packages", {})
    display = DISPLAY if gpu.get("boot_vga") else ""
    headers = [k + "-headers" for k in facts.get("repos", {}).get("kernels", []) if k + "-headers" in av]
    module = "nvidia-open-dkms" if gen == "turing" else "nvidia-dkms"
    major = int(re.match(r"\d*", av.get(module, "")).group() or 0)
    if not driver_installed(facts):
        if module in av and "nvidia-utils" in av and headers and not (gen == "maxwell" and major >= 590):
            names = [module, "nvidia-utils", *headers] + (["lib32-nvidia-utils"] if "lib32-nvidia-utils" in av else [])
            out.append(_install("install", slot, "arch", names, N_("Install NVIDIA’s driver"),
                                N_("NVIDIA’s driver from Arch’s repositories. Its kernel module is built with DKMS for every installed "
                                   "kernel, which takes a few minutes."), restart=True,
                                warnings=[SECURE_BOOT if facts.get("secure_boot") else ""], then=INITRAMFS))
        return out
    if gen == "turing":
        for have, want in (("nvidia-dkms", "nvidia-open-dkms"), ("nvidia-open-dkms", "nvidia-dkms"), ("nvidia", "nvidia-open"),
                           ("nvidia-open", "nvidia")):
            if have in pk and want in av:
                # --ask=4: pacman answers its question about replacing the conflicting package with yes.
                out.append(_switch("switch-open" if "open" in want else "switch-proprietary", slot,
                                   'pacman -S --noconfirm --ask=4 "$@" && ' + INITRAMFS, [want], display, packages=[want], removes=[have]))
                break
    names = _installed(facts, r"(nvidia|nvidia-open|nvidia-dkms|nvidia-open-dkms|nvidia-lts|nvidia-utils|lib32-nvidia-utils|"
                              r"nvidia-settings|opencl-nvidia|lib32-opencl-nvidia)")
    if names:
        out.append(_remove(slot, "arch", names, gpu, then=INITRAMFS))
    return out


def _plan_suse(gpu, facts, av, slot, gen):
    out = []
    sb = SECURE_BOOT if facts.get("secure_boot") else ""
    repo = facts.get("repos", {}).get("nvidia_repo", "")
    if not driver_installed(facts):
        if repo and NAME.match(repo):
            out.append(action("install", slot, N_("Install NVIDIA’s driver"),
                              N_("openSUSE installs the packages of NVIDIA’s repository that fit this card."),
                              'zypper --non-interactive install-new-recommends --repo "$1"', [repo], restart=True, warnings=[sb]))
        else:
            helper = next((p for p in CANDIDATES["suse"][:3] if p in av), "")
            if helper:
                out.append(action("install", slot, N_("Install NVIDIA’s driver"),
                                  N_("NVIDIA’s repository is added with openSUSE’s own package for it, then the packages of it that fit "
                                     "this card are installed."),
                                  'zypper --non-interactive install "$1" && zypper --non-interactive --gpg-auto-import-keys refresh && '
                                  'A=$(zypper --non-interactive lr -u | awk -F"|" \'/download\\.nvidia\\.com/ {gsub(/ /,"",$2); print $2; exit}\') '
                                  '&& [ -n "$A" ] && zypper --non-interactive install-new-recommends --repo "$A"', [helper],
                                  restart=True, warnings=[sb], packages=[helper]))
        return out
    names = _installed(facts, r"(nvidia-\S+|libnvidia-\S+)")
    if names:
        out.append(_remove(slot, "suse", names, gpu, then=INITRAMFS))
    return out


def _plan_void(gpu, facts, av, slot, gen):
    out = []
    sb = SECURE_BOOT if facts.get("secure_boot") else ""
    if not driver_installed(facts):
        if gen != "turing":
            return out  # Void's nvidia package is the current series only
        if "nvidia" in av:
            out.append(_install("install", slot, "void", ["nvidia"] + (["linux-headers"] if "linux-headers" in av else []),
                                N_("Install NVIDIA’s driver"), N_("NVIDIA’s driver from Void’s non-free repository."), restart=True,
                                warnings=[sb]))
        elif "void-repo-nonfree" in av:
            out.append(action("install", slot, N_("Install NVIDIA’s driver"),
                              N_("Void’s non-free repository is switched on, then NVIDIA’s driver is installed from it."),
                              "xbps-install -Sy void-repo-nonfree && xbps-install -Sy nvidia linux-headers", [], restart=True,
                              warnings=[sb], packages=["void-repo-nonfree", "nvidia", "linux-headers"]))
        return out
    names = _installed(facts, r"(nvidia\S*)")
    if names:
        out.append(_remove(slot, "void", names, gpu))
    return out


# ------------------------------------------------------------------- previews
def parse_preview(kind, text, removing=False):
    """{"install": [(name, version)], "remove": [(name, version)]} from a dry run."""
    out = {"install": [], "remove": []}
    if kind == "dnf":
        from pm.rpmdb import rpm_transaction
        for n in rpm_transaction(text):
            (out["remove"] if n["status"] == "remove" else out["install"]).append((n["name"], n["version"]))
    elif kind == "apt":
        for verb, name, version in re.findall(r"^(Inst|Remv|Purg) (\S+)(?: \[[^\]]*\])?(?: \((\S+))?", text, re.M):
            (out["install"] if verb == "Inst" else out["remove"]).append((name, version))
    elif kind == "pacman":
        for line in text.splitlines():
            parts = line.split()
            if len(parts) == 2 and NAME.match(parts[0]):
                out["remove" if removing else "install"].append((parts[0], parts[1]))
    return out


def blocked(result):
    """The essential packages that a change would remove."""
    return sorted({n for n, _v in result["remove"] if ESSENTIAL.match(n)})


ALLOWED = {"dnf": {"install", "remove", "--assumeno"}, "apt-get": {"-s", "install", "purge"},
           "pacman": {"-Sp", "-Rnsp", "--needed", "--print-format", "%n %v"}}


def preview(act):
    argv, kind = act["preview"]
    allowed = ALLOWED.get(argv[0], set())
    dry = {"dnf": argv[2:3] == ["--assumeno"], "apt-get": argv[1:2] == ["-s"], "pacman": argv[1:2] in (["-Sp"], ["-Rnsp"])}
    if not allowed or not dry[argv[0]] or any(a not in allowed and not (NAME.match(a) and a in act["args"]) for a in argv[1:]):
        raise ValueError("Unexpected dry run")
    proc = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=300, stdin=subprocess.DEVNULL)
    text = proc.stdout + proc.stderr
    result = parse_preview(kind, proc.stdout if kind == "pacman" else text, removing=act["kind"] == "remove")
    ok = proc.returncode == 0 or (kind == "dnf" and bool(result["install"] or result["remove"]))
    return dict(result, ok=ok, blocked=blocked(result), output=text[-4000:])


def main(p):
    if p["mode"] == "terminal":
        from pm.terminals import open_terminal
        cmd = p["command"]
        if cmd[:3] != ["sudo", "mokutil", "--import"] or len(cmd) != 4 or not re.match(r"/[\w./-]+\Z", cmd[3]):
            raise ValueError("Unexpected command")
        return open_terminal(["sh", "-c", '"$@"; printf "\\n%s " "Press Enter to close."; read -r _', "sh", *cmd])
    if p["mode"] == "manager":
        tool = which("nobara-driver-manager")
        if not tool:
            raise RuntimeError("Nobara Driver Manager isn’t installed.")
        subprocess.Popen([tool], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return {}
    if p["mode"] == "preview":
        return preview(p["action"])
    from pm.base import distro_info
    facts = collect(distro_info())
    cards, said = describe(facts)
    return {"facts": facts, "cards": cards, "actions": plan(facts), "notes": said}


if __name__ == "__main__":
    try:
        answer = main(json.loads(PAYLOAD_JSON))  # noqa: F821
    except Exception as exc:  # shown to the user
        answer = {"error": str(exc) or type(exc).__name__}
    json.dump(answer, sys.stdout)
