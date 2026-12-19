#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: describe this computer (system, hardware, drivers) as one JSON document.

Reads /sys and /proc, which needs no administrator rights, and a few optional tools (nvidia-smi, udevadm…).
Anything that can't be found out is left empty and the UI doesn't show it. Serial numbers, MAC and IP addresses
are deliberately not collected. backend.py prepends PAYLOAD_JSON = '{"desktop": …, "session": …}'.
"""
import glob
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from pm.base import distro_info, find_icon, read_text, run, to_int

SYS = "/sys"
PROC = "/proc"
PCI_IDS = ("/usr/share/hwdata/pci.ids", "/usr/share/misc/pci.ids", "/usr/share/pci.ids",
           "/run/current-system/sw/share/pci.ids")

# What firmware contains when the manufacturer didn't fill it in.
_JUNK = re.compile(r"default string|to be filled.*|system (product name|manufacturer|version)|not (applicable|specified)"
                   r"|n/?a|none|unknown|invalid|undefined|o\.?e\.?m\.?|type1.*|x\.x|[0. ]*|1234567\d*|\W+", re.I)


def read(path):
    """Contents of a small /sys or /proc file; '' if it's missing, unreadable or a placeholder."""
    text = read_text(path).strip("\0 \n\t")
    return "" if _JUNK.fullmatch(text) and not re.fullmatch(r"\d+", text) else text


def number(path):
    return to_int(read_text(path).strip())


def link_name(path):
    """Name of what a symlink points to ('' if there is none)."""
    return os.path.basename(os.path.realpath(path)) if os.path.exists(path) else ""


def vendor_name(name):
    """"Gigabyte Technology Co., Ltd." -> "Gigabyte", "Advanced Micro Devices, Inc. [AMD/ATI]" -> "AMD"."""
    if "AMD" in name or name.startswith("Advanced Micro"):
        return "AMD"
    suffix = r"[\s,]+(co|inc|ltd|llc|corp|corporation|gmbh|technology|technologies|international|computer|computers|" \
             r"electronics|semiconductor|limited|company|b\.?v|s\.?a)\b\.?,?$"
    while re.search(suffix, name, re.I):
        name = re.sub(suffix, "", name, flags=re.I)
    return name.strip(" ,.")


# ------------------------------------------------------------------- system
def operating_system(payload):
    d = distro_info()
    logo = re.search(r'^LOGO="?([\w.-]+)', read_text("/etc/os-release") or read_text("/usr/lib/os-release"), re.M)
    icon = None
    for name in filter(None, (logo and logo.group(1), d["id"], d["id"] + "-logo", "distributor-logo-" + d["id"])):
        icon = icon or find_icon(name)
    uname = os.uname()
    birth = max(to_int(run(["stat", "-c", "%W", p], timeout=5).strip()) for p in ("/", "/sysroot"))
    boot, secure = "BIOS", None
    if os.path.isdir(f"{SYS}/firmware/efi"):
        boot = "UEFI"
        try:
            var = glob.glob(f"{SYS}/firmware/efi/efivars/SecureBoot-*")
            with open(var[0], "rb") as f:
                secure = f.read()[-1] == 1
        except (OSError, IndexError):
            pass
    elif not os.path.isdir(f"{SYS}/firmware"):
        boot = ""
    return {"name": d["pretty"], "id": d["id"], "immutable": d["immutable"], "icon": icon, "hostname": uname.nodename,
            "kernel": uname.release, "arch": uname.machine, "installed": birth, "boot": boot, "secure_boot": secure,
            "session": payload.get("session") or os.environ.get("XDG_SESSION_TYPE", ""),
            "desktop": desktop(payload.get("desktop") or os.environ.get("XDG_CURRENT_DESKTOP", ""))}


def desktop(current):
    """"KDE" -> "KDE Plasma 6.5.2"."""
    known = {"KDE": ("KDE Plasma", "plasmashell"), "GNOME": ("GNOME", "gnome-shell"), "X-CINNAMON": ("Cinnamon", "cinnamon"),
             "XFCE": ("Xfce", "xfce4-about"), "MATE": ("MATE", "mate-about"), "BUDGIE": ("Budgie", "budgie-desktop"),
             "HYPRLAND": ("Hyprland", "Hyprland"), "SWAY": ("Sway", "sway"), "COSMIC": ("COSMIC", None),
             "LXQT": ("LXQt", "lxqt-about"), "UNITY": ("Unity", None), "NIRI": ("niri", "niri")}
    for part in reversed(current.split(":")):  # "ubuntu:GNOME", "Budgie:GNOME"
        if part.upper() in known:
            name, tool = known[part.upper()]
            version = re.search(r"\d+(?:\.\d+)+|\b\d{2}\b", run([tool, "--version"], timeout=8)) if tool else None
            return f"{name} {version.group(0)}" if version else name
    return current


def computer():
    dmi = {k: read(f"{SYS}/class/dmi/id/{k}") for k in
           ("sys_vendor", "product_name", "product_version", "chassis_type", "board_vendor", "board_name",
            "board_version", "bios_vendor", "bios_version", "bios_date")}
    model = dmi["product_name"]
    if dmi["sys_vendor"].upper() == "LENOVO" and dmi["product_version"]:
        model = dmi["product_version"]  # product_name is just a type number such as 20XW004AGE
    virtual = run(["systemd-detect-virt", "--vm"], timeout=5).strip()
    chassis = to_int(dmi["chassis_type"])
    kind = ("vm" if virtual not in ("", "none") else "laptop" if chassis in (8, 9, 10, 14, 31, 32) else
            "tablet" if chassis == 30 else "server" if chassis in (17, 23, 28) else "desktop")
    date = re.fullmatch(r"(\d\d)/(\d\d)/(\d{4})", dmi["bios_date"])
    return {"vendor": vendor_name(dmi["sys_vendor"]), "model": model or read(f"{PROC}/device-tree/model"), "kind": kind,
            "board_vendor": vendor_name(dmi["board_vendor"]), "board": dmi["board_name"],
            "board_version": dmi["board_version"], "bios_vendor": vendor_name(dmi["bios_vendor"]),
            "bios_version": dmi["bios_version"],
            "bios_date": "{2}-{0}-{1}".format(*date.groups()) if date else dmi["bios_date"]}


def processor():
    info = read_text(f"{PROC}/cpuinfo")
    name = re.search(r"^(?:model name|Model|cpu model)\s*:\s*(.+)$", info, re.M)
    name = name.group(1) if name else ""
    if not name:
        found = re.search(r"^Model name:\s*(.+)$", run(["lscpu"], timeout=5), re.M)
        name = found.group(1) if found else ""
    name = re.sub(r"\((?:R|TM)\)|\bCPU\b|@.*|\b\S+-Core Processor\b|\bProcessor\b|with Radeon.*", "", name)
    cpus = glob.glob(f"{SYS}/devices/system/cpu/cpu[0-9]*")
    cores = {read_text(f"{c}/topology/thread_siblings_list").strip() for c in cpus} - {""}
    l3 = {read_text(f"{i}/shared_cpu_list"): number_kib(read(f"{i}/size")) for c in cpus
          for i in glob.glob(f"{c}/cache/index*") if read_text(f"{i}/level").strip() == "3"}
    return {"name": " ".join(name.split()), "cores": len(cores), "threads": len(cpus) or os.cpu_count() or 0,
            "max_mhz": max([number(f"{c}/cpufreq/cpuinfo_max_freq") for c in cpus] or [0]) // 1000,
            "l3": sum(l3.values()), "arch": os.uname().machine,
            "virtualization": bool(re.search(r"^flags\s*:.*\b(?:vmx|svm)\b", info, re.M))}


def number_kib(text):
    """"32768K" -> bytes"""
    m = re.fullmatch(r"(\d+)([KM])", text)
    return int(m.group(1)) * (1024 if m.group(2) == "K" else 1024**2) if m else 0


def memory():
    total = re.search(r"^MemTotal:\s+(\d+)", read_text(f"{PROC}/meminfo"), re.M)
    # systemd reads the memory slots at boot, as root, and lets everybody see the result.
    props = dict(line.split("=", 1) for line in
                 run(["udevadm", "info", "-q", "property", "-p", "/devices/virtual/dmi/id"], timeout=10).splitlines()
                 if "=" in line)
    modules = []
    for i in range(to_int(props.get("MEMORY_ARRAY_NUM_DEVICES")) or 16):
        def prop(key, i=i):
            value = props.get(f"MEMORY_DEVICE_{i}_{key}", "").strip()
            return "" if _JUNK.fullmatch(value) and not value.isdigit() else value
        if to_int(prop("SIZE")):
            modules.append({"size": to_int(prop("SIZE")), "type": prop("TYPE"), "slot": prop("LOCATOR"), "bank": prop("BANK_LOCATOR"),
                            "speed": to_int(prop("CONFIGURED_SPEED_MTS") or prop("SPEED_MTS")),
                            "vendor": vendor_name(prop("MANUFACTURER")), "part": prop("PART_NUMBER")})
    if len({m["slot"] for m in modules}) < len(modules):  # some boards number the slots per channel
        for m in modules:
            m["slot"] = " · ".join(filter(None, (m["bank"], m["slot"])))
    return {"total": int(total.group(1)) * 1024 if total else 0, "modules": modules,
            "slots": to_int(props.get("MEMORY_ARRAY_NUM_DEVICES"))}


# ---------------------------------------------------------- devices and drivers
def pci_names(wanted):
    """{(vendor, device): (vendor name, device name)} from the pci.ids database."""
    path = next((p for p in PCI_IDS if os.path.exists(p)), None)
    names, vendor, vendor_text = {}, None, ""
    vendors = {v for v, _d in wanted}
    if path:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("C "):  # device classes: the end of the list
                    break
                if line[0] in "#\n" or line.startswith("\t\t"):
                    continue
                if line[0] != "\t":
                    vendor, vendor_text = line[:4], line[4:].strip()
                    if vendor in vendors:
                        names[(vendor, None)] = (vendor_text, "")
                elif vendor in vendors and (vendor, line[1:5]) in wanted:
                    names[(vendor, line[1:5])] = (vendor_text, line[5:].strip())
    return names


def driver_of(device):
    """Kernel driver of a /sys device: name, version if it has its own, whether it comes with the kernel, licence."""
    driver = link_name(f"{device}/driver")
    module = link_name(f"{device}/driver/module") or driver
    taint = read_text(f"{SYS}/module/{module}/taint") if driver else ""  # P: proprietary, O: built separately
    return {"driver": driver, "driver_version": read(f"{SYS}/module/{module}/version") if driver else "",
            "in_kernel": bool(driver) and os.path.isdir(f"{SYS}/module") and not set("PO") & set(taint),
            "proprietary": "P" in taint}


def pci_devices():
    kinds = {"01": "storage", "02": "network", "03": "graphics", "04": "audio", "0c03": "usb"}
    found = []
    for path in sorted(glob.glob(f"{SYS}/bus/pci/devices/*")):
        cls = read_text(f"{path}/class").strip()[2:]
        kind = kinds.get(cls[:4]) or kinds.get(cls[:2])
        if kind:
            ids = tuple(read_text(f"{path}/{k}").strip()[2:] for k in ("vendor", "device"))
            found.append((path, "wifi" if cls[:4] == "0280" else kind, ids))
    names = pci_names({ids for _p, _k, ids in found})
    out = []
    for path, kind, ids in found:
        vendor, name = names.get(ids) or (names.get((ids[0], None), ("", ""))[0], "")
        if not name:  # no database: udev has its own copy
            text = run(["udevadm", "info", "-q", "property", "-p", path], timeout=5)
            vendor = vendor or "".join(re.findall(r"^ID_VENDOR_FROM_DATABASE=(.*)$", text, re.M)[:1])
            name = "".join(re.findall(r"^ID_MODEL_FROM_DATABASE=(.*)$", text, re.M)[:1])
        if kind == "graphics":
            marketing = re.search(r"\[(.+)\]$", name)  # "TU104 [GeForce RTX 2080 Rev. A]"
            name = re.sub(r"\s+Rev\. \w+$", "", marketing.group(1)) if marketing else name
        else:
            name = re.sub(r"\s*\[[^\]]*\]$", "", name)  # code names: "Wi-Fi 6E AX210 [Typhoon Peak]"
        out.append(dict(driver_of(path), kind=kind, slot=os.path.basename(path), vendor=vendor_name(vendor),
                        name=name or f"{ids[0]}:{ids[1]}"))
    return out


def bluetooth():
    out = []
    for path in sorted(glob.glob(f"{SYS}/class/bluetooth/hci*")):
        if ":" in os.path.basename(path):
            continue  # a connected device, not an adapter
        usb = os.path.dirname(os.path.realpath(f"{path}/device"))
        out.append(dict(driver_of(f"{path}/device"), kind="bluetooth", slot=os.path.basename(path),
                        vendor=vendor_name(read(f"{usb}/manufacturer")), name=read(f"{usb}/product") or "Bluetooth"))
    return out


def nvidia():
    """{PCI slot: facts} from the proprietary driver's own tool."""
    out = {}
    text = run(["nvidia-smi", "--query-gpu=pci.bus_id,name,driver_version,memory.total",
                "--format=csv,noheader,nounits"], timeout=15) if os.path.isdir(f"{SYS}/module/nvidia") else ""
    for line in text.splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) == 4:
            out[cols[0].lower()[-12:]] = {"name": re.sub(r"^NVIDIA ", "", cols[1]), "driver_version": cols[2],
                                          "vram": to_int(cols[3]) * 1024**2}
    return out


def mesa_version():
    """Version of Mesa, the OpenGL/Vulkan half of the open-source graphics drivers."""
    for cmd in (["rpm", "-q", "--qf", "%{VERSION}\n", "mesa-dri-drivers"], ["rpm", "-q", "--qf", "%{VERSION}\n", "Mesa-dri"],
                ["dpkg-query", "-W", "-f", "${Version}\n", "libgl1-mesa-dri"], ["pacman", "-Q", "mesa"],
                ["glxinfo", "-B"], ["eglinfo", "-B"]):
        text = run(cmd, timeout=10)
        m = re.search(r"Mesa (\d+\.\d+[.\d]*)", text) if cmd[0].endswith("info") else \
            None if "not installed" in text else re.search(r"(\d+\.\d+[.\d]*)", text)
        if m:
            return m.group(1).rstrip(".")
    return ""


def graphics(devices, nvidia_facts, mesa):
    out = []
    for d in devices:
        if d["kind"] == "graphics":
            vram = number(f"{SYS}/bus/pci/devices/{d['slot']}/mem_info_vram_total")
            gpu = dict(d, vram=vram, mesa="" if d["driver"] == "nvidia" else mesa)
            gpu.update({k: v for k, v in nvidia_facts.get(d["slot"], {}).items() if v})
            out.append(gpu)
    return out


def network(devices):
    by_slot = {d["slot"]: d for d in devices}
    out = []
    for path in sorted(glob.glob(f"{SYS}/class/net/*")):
        if not os.path.exists(f"{path}/device"):
            continue  # virtual: lo, bridges, VPNs…
        real = os.path.realpath(f"{path}/device")
        dev = by_slot.get(os.path.basename(real))
        wifi = os.path.isdir(f"{path}/wireless") or os.path.exists(f"{path}/phy80211")
        out.append({"interface": os.path.basename(path), "wifi": wifi, "up": read(f"{path}/operstate") == "up",
                    "name": " ".join(filter(None, (dev["vendor"], dev["name"]))) if dev
                    else read(f"{os.path.dirname(real)}/product"),
                    "driver": link_name(f"{path}/device/driver"), "speed": max(0, number(f"{path}/speed"))})
    return out


# ------------------------------------------------------------------ storage
def disks():
    out = []
    for path in sorted(glob.glob(f"{SYS}/block/*")):
        name = os.path.basename(path)
        size = number(f"{path}/size") * 512
        if not size or re.match(r"(loop|ram|zram|dm-|md|sr|fd|nbd|zd)\d", name):
            continue
        usb = "/usb" in os.path.realpath(path)
        kind = ("usb" if usb else "nvme" if name.startswith("nvme") else "card" if name.startswith("mmcblk") else
                "hdd" if read_text(f"{path}/queue/rotational").strip() == "1" else "ssd")
        out.append({"device": name, "model": " ".join((read(f"{path}/device/model") or read(f"{path}/device/name")).split()),
                    "size": size, "kind": kind})
    return out


def filesystems():
    """Mounted file systems on real disks. One line per partition, even with many btrfs subvolumes."""
    best = {}
    for line in read_text(f"{PROC}/self/mounts").splitlines():
        cols = line.split(" ")
        if len(cols) < 4:
            continue
        source, mount, fstype = cols[0], re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1), 8)), cols[1]), cols[2]
        if not (source.startswith("/dev/") or fstype == "zfs") or source.startswith("/dev/loop") \
                or fstype in ("squashfs", "iso9660", "erofs", "devtmpfs") or fstype.startswith("fuse."):
            continue
        rank = ({"/": 0, "/home": 1, "/var/home": 1, "/var": 2, "/sysroot": 3}.get(mount, 4), len(mount))
        if source not in best or rank < best[source][0]:
            best[source] = (rank, mount, fstype)
    out = []
    for rank, mount, fstype in sorted(best.values()):
        try:
            st = os.statvfs(mount)
        except OSError:
            continue
        if st.f_blocks:
            # "used" and "free" as df shows them: space reserved for root belongs to neither.
            used, free = (st.f_blocks - st.f_bfree) * st.f_frsize, st.f_bavail * st.f_frsize
            out.append({"mount": "/" if mount == "/sysroot" else mount, "type": fstype, "used": used,
                        "free": free, "total": st.f_blocks * st.f_frsize})
    return out


def batteries():
    out = []
    for path in sorted(glob.glob(f"{SYS}/class/power_supply/*")):
        if read(f"{path}/type") != "Battery" or read(f"{path}/scope") == "Device":
            continue  # scope "Device": the battery of a mouse, headset…
        full = design = 0
        for unit in ("energy", "charge"):
            full = full or number(f"{path}/{unit}_full")
            design = design or number(f"{path}/{unit}_full_design")
        out.append({"name": " ".join(filter(None, (read(f"{path}/manufacturer"), read(f"{path}/model_name")))),
                    "percent": number(f"{path}/capacity"), "status": read_text(f"{path}/status").strip(),
                    "health": min(100, round(100 * full / design)) if full and design else 0,
                    "cycles": number(f"{path}/cycle_count")})
    return out


def collect(payload):
    """Everything, in parallel. A part that fails is None and listed in "errors"; the others are still shown."""
    with ThreadPoolExecutor(max_workers=12) as pool:
        jobs = {"os": pool.submit(operating_system, payload), "computer": pool.submit(computer),
                "cpu": pool.submit(processor), "memory": pool.submit(memory), "disks": pool.submit(disks),
                "filesystems": pool.submit(filesystems), "batteries": pool.submit(batteries),
                "pci": pool.submit(pci_devices), "bluetooth": pool.submit(bluetooth),
                "nvidia": pool.submit(nvidia), "mesa": pool.submit(mesa_version)}
        info, errors = {}, {}

        def attempt(key, work):
            try:
                info[key] = work()
            except Exception as exc:
                info[key] = None
                errors[key] = f"{type(exc).__name__}: {exc}"
        for key, job in jobs.items():
            attempt(key, job.result)
    pci = info.pop("pci") or []
    nvidia_facts, mesa = info.pop("nvidia") or {}, info.pop("mesa") or ""
    attempt("gpus", lambda: graphics(pci, nvidia_facts, mesa))
    attempt("network", lambda: network(pci))
    for d in pci:
        if not d["driver_version"] and d["slot"] in nvidia_facts:
            d["driver_version"] = nvidia_facts[d["slot"]]["driver_version"]
    info["devices"] = pci + (info.pop("bluetooth") or [])
    info["errors"] = errors
    return info


if __name__ == "__main__":
    json.dump(collect(json.loads(PAYLOAD_JSON)), sys.stdout)  # noqa: F821
