#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: does this system need attention? Prints {"checks": [check()]}. Only looks, and needs no password.

A check that isn't possible on a system is left out, so that nobody is told "fine" about something that wasn't looked at.
"""
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from pm.base import HOME, ask, crashed_program, read_text, run, which

GB = 1000 ** 3
CRASHES = ("/var/lib/systemd/coredump", "/var/crash")
CRASH_DAYS, CRASH_COUNT = 7, 3  # so often in so many days is worth a word
# Copies of what is counted already, and what may well be full: sticks and the small partition of the firmware
SKIP = ("/var/lib/docker", "/var/lib/containers", "/snap/", "/run/media/", "/media/", "/boot/efi", "/efi")
READ_ONLY = ("squashfs", "iso9660", "udf", "erofs", "cramfs", "composefs", "overlay")


def check(cid, level="ok", items=()):
    """level: ok, warning or bad. items: what was found, as dicts whose meaning depends on the check."""
    return {"id": cid, "level": level, "items": list(items)}


def worst(levels):
    return max(levels, key=("ok", "warning", "bad").index, default="ok")


def mounts(text):
    """[(folder, type, options)] of the real file systems, each disk once."""
    found, seen = [], set()
    for line in text.splitlines():
        cols = line.split()
        if len(cols) > 3 and "ro" in cols[3].split(","):
            continue  # nothing can be written there anyway, so it may be full
        if len(cols) > 3 and cols[0].startswith("/dev/") and not cols[0].startswith("/dev/loop") and cols[2] not in READ_ONLY:
            if cols[0] not in seen and not cols[1].startswith(SKIP):
                seen.add(cols[0])
                found.append((re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), cols[1]), cols[2], cols[3].split(",")))
    return found


def fullness(total, free):
    """A large disk may be 95 % full and still have plenty of room; a small one may not."""
    if not total or free >= 50 * GB:
        return "ok"
    part = free / total
    if part < 0.03 or (free < GB and total > 10 * GB):
        return "bad"
    return "warning" if part < 0.1 else "ok"


def disks():
    items, levels = [], []
    for folder, _kind, _options in mounts(read_text("/proc/self/mounts")):
        try:
            st = os.statvfs(folder)
        except OSError:
            continue
        total, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
        level = fullness(total, free)
        levels.append(level)
        if level != "ok":
            items.append({"name": folder, "free": free, "total": total})
    return check("disks", worst(levels), items) if levels else None


def read_only():
    """Linux stops writing to a file system that has errors."""
    try:
        flags = os.statvfs(HOME).f_flag
    except OSError:
        return None
    return check("read_only", "bad", [{"name": HOME}]) if flags & os.ST_RDONLY else None


def drives():
    """What the drives say about themselves, collected by UDisks (every desktop has it)."""
    return drive_state(run(["udisksctl", "dump"], timeout=30)) if which("udisksctl") else None


def drive_state(text):
    failing, known = [], False
    for block in re.split(r"^(?=/org/freedesktop/UDisks2/)", text, flags=re.M):
        if not block.startswith("/org/freedesktop/UDisks2/drives/"):
            continue
        f = {k: v.strip() for k, v in re.findall(r"^\s+(Model|SmartFailing|SmartCriticalWarning|SmartUpdated):(.*)$", block, re.M)}
        if f.get("SmartUpdated", "0") in ("0", ""):
            continue  # it doesn't tell, or wasn't asked yet
        known = True
        if f.get("SmartFailing") == "true" or f.get("SmartCriticalWarning"):
            failing.append({"name": f.get("Model") or block.split("/")[5].split(":")[0], "detail": f.get("SmartCriticalWarning", "")})
    return check("drives", "bad" if failing else "ok", failing) if known else None


def services():
    if os.path.isdir("/run/systemd/system") and which("systemctl"):
        items = []
        for scope in ([], ["--user"]):
            code, text = ask(["systemctl", *scope, "list-units", "--state=failed", "--plain", "--no-legend", "--no-pager"], timeout=30)
            if code == 0:
                items += failed_units(text, bool(scope))
        built = [i for i in items if i["name"] == "dkms.service" and not i["user"] and dkms_is_fine()]
        items = [i for i in items if i not in built]
        for i in items[:10]:
            i["log"] = ask(["systemctl", *(["--user"] if i["user"] else []), "status", "--no-pager", "--full", "--lines=15", i["name"]], timeout=30)[1]
        return dict(check("services", "warning" if items else "ok", items), dkms=bool(built))
    if which("rc-status"):
        names = [line.split()[0] for line in run(["rc-status", "--nocolor", "--crashed"], timeout=30).splitlines() if line.split()]
        return check("services", "warning" if names else "ok", [{"name": n, "detail": "", "user": False} for n in names])
    return None


def dkms_is_fine():
    """DKMS fails if it can't build a driver for the running kernel. If the distribution brings that driver itself, nothing is missing."""
    code, text = ask(["dkms", "status"], timeout=30) if which("dkms") else (1, "")
    names = {re.split(r"[/,]", line)[0].strip() for line in text.splitlines() if re.match(r"[\w.+-]+[/,]", line)}
    release = os.uname().release
    ready = {re.split(r"[/,]", line)[0].strip() for line in text.splitlines() if release in line and re.search(r": installed\b", line)}
    return code == 0 and bool(names) and all(n in ready or ask(["modinfo", "-k", release, n], timeout=30)[0] == 0 for n in names)


def failed_units(text, user):
    """Programs of the menu run as units called "app-…": that one ended with an error says nothing about the system."""
    found = []
    for line in text.splitlines():
        cols = line.split(None, 4)
        if len(cols) >= 4 and cols[2] == "failed" and not (user and cols[0].startswith("app-")):
            found.append({"name": cols[0], "detail": cols[4] if len(cols) > 4 else "", "user": user})
    return found


def restart():
    waiting = os.path.exists("/run/reboot-required") or os.path.islink("/system-update")
    modules = next((d for d in ("/run/booted-system/kernel-modules/lib/modules", "/lib/modules", "/usr/lib/modules") if os.path.isdir(d)), None)
    if modules and os.listdir(modules) and not os.path.isdir(os.path.join(modules, os.uname().release)):
        waiting = True  # the kernel that runs was replaced: devices that are plugged in now may not work
    return check("restart", "warning" if waiting else "ok") if modules or waiting else None


def packages():
    """Packages that were left half installed, or lack something they need. RPM has no quick way to tell."""
    if which("dpkg") and os.path.isdir("/var/lib/dpkg/info"):
        code, text = ask(["dpkg", "--audit"], timeout=60)
        names = re.findall(r"^ (\S+)", text, re.M)
    elif which("pacman"):
        code, text = ask(["pacman", "-Dk"], timeout=60)
        names = re.findall(r"^error: missing '[^']+' dependency for '([^']+)'", text, re.M)
    else:
        return None
    return check("packages", "warning" if names else "ok", [{"name": n} for n in dict.fromkeys(names)][:50]) if code >= 0 else None


def crashes():
    found, seen, since = {}, False, time.time() - CRASH_DAYS * 86400
    for folder in CRASHES:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        seen = True
        for name in names:
            if name.startswith("core.") or name.endswith(".crash"):
                try:
                    if os.lstat(os.path.join(folder, name)).st_mtime >= since:
                        program = crashed_program(name)
                        found[program] = found.get(program, 0) + 1
                except OSError:
                    pass
    often = sorted(((n, c) for n, c in found.items() if c >= CRASH_COUNT), key=lambda x: -x[1])[:10]
    return check("crashes", "warning" if often else "ok", [{"name": n, "count": c} for n, c in often]) if seen else None


PARTS = (disks, read_only, drives, services, restart, packages, crashes)


def main():
    def one(part):
        try:
            return part()
        except Exception as exc:  # one that fails doesn't hide the others
            print(f"{part.__name__}: {exc}", file=sys.stderr)
            return None
    with ThreadPoolExecutor(len(PARTS)) as pool:
        return {"checks": [c for c in pool.map(one, PARTS) if c]}


if __name__ == "__main__":
    json.dump(main(), sys.stdout)
