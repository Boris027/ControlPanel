#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: what takes up disk space and can be deleted without losing anything that is still needed.

Runs like scanner.py and prints {"items": [item], "errors": [text]}. It only measures. Each item is
{"id", "size" (bytes that would be freed), "entries" (what it consists of, see entry()), "more" (entries left out), "root",
"commands": [argv]}. Unused dependencies aren't measured here: the scan of the installed programs finds them (see scanner.py).

Rules: only things that are made again when needed (caches, thumbnails), that nothing uses (old kernels, old versions of Snaps and of Nix), that are
only useful for finding faults (logs, crash reports), or that the user already threw away (the trash). Never settings or data of
programs, not even of uninstalled ones: they may hold passwords, mail or saved games. Something that can't be measured isn't offered.
"""
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

from pm.base import HOME, ask, crashed_program, run, which
from pm.rpmdb import rpm_transaction

JOURNAL_KEEP = 200 * 1000 * 1000  # bytes of the system log that stay
KERNELS_KEEP = 2                  # versions of each kernel that stay, besides the one that runs
NIX_KEEP = 2                      # older versions of a Nix profile that stay, besides the current one
CRASHES = (("/var/lib/systemd/coredump", "core.*"), ("/var/crash", "*.crash"))
JOURNALS = ("/var/log/journal", "/run/log/journal")
ENTRIES = 300                     # as many as the window lists
CACHES = (  # tool, folder of the downloaded packages, their endings, command that deletes them
    (("dnf", "dnf5"), ("/var/cache/libdnf5", "/var/cache/dnf"), (".rpm",), ["dnf", "clean", "packages"]),
    (("zypper",), ("/var/cache/zypp/packages",), (".rpm",), ["zypper", "--non-interactive", "clean"]),
    (("eopkg",), ("/var/cache/eopkg/packages",), (".eopkg",), ["eopkg", "delete-cache"]),
    # xbps-remove -O would keep some of them, so the size shown would be wrong.
    (("xbps-install",), ("/var/cache/xbps",), (".xbps", ".sig", ".sig2"),
     ["find", "/var/cache/xbps", "-xdev", "-type", "f", "(", "-name", "*.xbps", "-o", "-name", "*.sig", "-o", "-name", "*.sig2", ")", "-delete"]),
    (("apt-get",), ("/var/cache/apt/archives",), (".deb",), ["apt-get", "clean"]),
)


def disk_size(path):
    """Bytes that a file takes on the disk. A file with other names (hard links) frees nothing."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    return st.st_blocks * 512 if st.st_nlink == 1 else 0


def files_in(folder):
    """Every file below a folder, without following links. What can't be read is left out."""
    for base, _dirs, names in os.walk(folder):
        for name in names:
            yield os.path.join(base, name)


def printable(text):
    """File names can have bytes that are no text, which the window couldn't show."""
    return text.encode("utf-8", "replace").decode("utf-8")


def entry(name, size, count=0, date=0, where=""):
    """One line of the list that a click shows. count: files behind it; date: of the newest one; where: the original folder."""
    return {"name": printable(name), "size": size, "count": count, "date": int(date), "where": printable(where)}


def item(iid, size, commands, root=False, entries=()):
    entries = list(entries)
    return {"id": iid, "size": size, "entries": entries[:ENTRIES], "more": max(0, len(entries) - ENTRIES), "root": root,
            "commands": commands}


def by_size(entries):
    return sorted(entries, key=lambda e: (-e["size"], e["name"].casefold()))


def grouped(files):
    """[(name, path)] -> one entry per name, the largest first."""
    groups = {}
    for name, path in files:
        e = groups.setdefault(name, entry(name, 0))
        e["size"] += disk_size(path)
        e["count"] += 1
        e["date"] = max(e["date"], modified(path))
    return by_size(groups.values())


def modified(path):
    try:
        return int(os.lstat(path).st_mtime)
    except OSError:
        return 0


def short(path):
    return "~" + path[len(HOME):] if path == HOME or path.startswith(HOME + os.sep) else path


# ------------------------------------------------------------------- packages
def package_cache():
    found = []
    for tools, folders, endings, command in CACHES:
        if which(*tools):
            files = package_entries(f for d in folders for f in files_in(d) if f.endswith(endings))
            if sum(e["size"] for e in files):
                found.append((files, command))
    if which("pacman"):
        found += pacman_cache("/var/cache/pacman/pkg")
    files = by_size(e for group, _c in found for e in group)
    return item("packages", sum(e["size"] for e in files), [c for _f, c in found], root=True, entries=files) if found else None


def package_entries(paths):
    return [entry(os.path.basename(p), disk_size(p), date=modified(p)) for p in paths]


def pacman_cache(folder):
    """Only packages that aren't installed (any more) in that version: the others are needed to go back or to repair."""
    installed = {tuple(line.split()) for line in run(["pacman", "-Q"], timeout=60).splitlines() if len(line.split()) == 2}
    if not installed:
        return []
    old = []
    for path in files_in(folder):
        m = re.match(r"(.+)-([^-]+-[^-]+)-[^-]+\.pkg\.tar", os.path.basename(path))
        if m and (m.group(1), m.group(2)) not in installed:
            old.append(path)
    files = package_entries(old)
    return [(files, ["pacman", "-Sc", "--noconfirm"])] if files else []


# --------------------------------------------------------------- Snap and Nix
def snaps():
    """Snap keeps the previous version of everything. `snap list --all` marks those as disabled."""
    return old_snaps(run(["snap", "list", "--all"], timeout=60)) if which("snap") else None


def snap_size(path):
    try:
        return os.lstat(path).st_size  # snapd may have a second name for the file in its cache, which it clears itself
    except OSError:
        return 0


def old_snaps(text, folder="/var/lib/snapd/snaps"):
    rows = [line.split() for line in text.splitlines()[1:]]
    rows = [(r[0], r[1], r[2], "disabled" in r[-1].split(",")) for r in rows if len(r) >= 5 and re.fullmatch(r"[a-z0-9_-]+", r[0]) and r[2].isalnum()]
    used = {name for name, _v, _r, off in rows if not off}  # the others were switched off by the user, with their only version
    old = [(n, v, r) for n, v, r, off in rows if off and n in used]
    entries = by_size(entry(f"{n} {v} ({r})", snap_size(f"{folder}/{n}_{r}.snap")) for n, v, r in old)
    return item("snaps", sum(e["size"] for e in entries), [["snap", "remove", n, f"--revision={r}"] for n, _v, r in old], root=True,
                entries=entries) if old else None


def nix_generations(profile):
    """[(number, link)] of the versions of a profile that can go: neither the current one nor the two newest others."""
    folder, name = os.path.split(profile)
    found = sorted((int(m.group(1)), os.path.join(folder, m.group(0)))
                   for m in (re.fullmatch(re.escape(name) + r"-(\d+)-link", n) for n in os.listdir(folder)) if m)
    current = os.path.realpath(profile)
    current = {current, os.path.realpath("/run/booted-system")}
    others = [g for g in found if os.path.realpath(g[1]) not in current]
    return others[:-NIX_KEEP]


def nix_paths(tool, *args):
    return {line for line in run([tool, *args], timeout=300).splitlines() if line.startswith("/nix/store/")}


def nix():
    """Old versions of the system (NixOS) or of the user's own profile, and what nothing refers to any more."""
    store, env = which("nix-store"), which("nix-env")
    if not store or not env:
        return None
    nixos = os.path.exists("/etc/NIXOS")
    profile = "/nix/var/nix/profiles/system" if nixos else os.path.join(HOME, ".nix-profile")
    while not nixos and os.path.islink(profile) and not re.search(r"-\d+-link$", os.readlink(profile)):
        profile = os.path.join(os.path.dirname(profile), os.readlink(profile))  # to the folder that has the numbered links
    old = nix_generations(profile) if os.path.islink(profile) else []
    gone = nix_paths(store, "--gc", "--print-dead")
    if old:
        links = {link for _n, link in old}
        roots = [line.split(" -> ") for line in run([store, "--gc", "--print-roots"], timeout=120).splitlines()]
        kept = [r[1].split()[0] for r in roots if len(r) == 2 and r[0] not in links and r[1].startswith("/nix/store/")]
        gone |= nix_paths(store, "-qR", *(os.path.realpath(link) for link in links)) - nix_paths(store, "-qR", *dict.fromkeys(kept))
    size = sum(disk_size(f) for p in gone for f in ([p] if os.path.isfile(p) else files_in(p)))
    if not size:
        return None
    commands = [[env, "-p", profile, "--delete-generations", *(str(n) for n, _link in old)]] if old else []
    commands.append([store, "--gc"])
    if nixos and old:  # so that the boot menu doesn't offer them any more
        commands.append([profile + "/bin/switch-to-configuration", "boot"])
    return item("nix", size, commands, root=nixos, entries=[entry(os.path.basename(link), 0, date=modified(link)) for _n, link in reversed(old)])


def kernels_command(dnf5):
    keep = f"--limit={KERNELS_KEEP}" if dnf5 else f"--setopt=installonly_limit={KERNELS_KEEP}"
    return ["dnf", "remove", "--oldinstallonly", keep]


def old_kernels(text, running, command):
    """From the dry run of kernels_command(). None if there is nothing to remove, or anything but old kernels would go too."""
    gone = rpm_transaction(text)
    versions = {n["version"] for n in gone if n["name"].startswith("kernel")}
    if not versions or any(running.startswith(v) for v in versions):
        return None
    for n in gone:
        # A driver module built for one kernel has the version of that kernel in its name.
        if n["status"] != "remove" or not (n["version"] in versions or any(v in n["name"] for v in versions)):
            return None
    return item("kernels", sum(n["size"] for n in gone), [[*command, "-y"]], root=True,
                entries=by_size(entry(f"{n['name']} {n['version']}", n["size"]) for n in gone))


def kernels():
    if not which("dnf") or os.path.exists("/run/ostree-booted"):
        return None  # APT removes old kernels as unused packages, openSUSE by itself
    command = kernels_command("dnf5" in run(["dnf", "--version"], timeout=20))
    return old_kernels(ask([*command, "--assumeno"], timeout=120)[1], os.uname().release, command)


# ----------------------------------------------------------------- the system
def crashes():
    files, commands = [], []
    for folder, pattern in CRASHES:
        head, tail = pattern.split("*")
        found = [f for f in files_in(folder) if os.path.basename(f).startswith(head) and f.endswith(tail)]
        if found:
            files += found
            commands.append(["find", folder, "-xdev", "-type", "f", "-name", pattern, "-delete"])
    entries = grouped((crashed_program(os.path.basename(f)), f) for f in files)
    size = sum(e["size"] for e in entries)
    return item("crashes", size, commands, root=True, entries=entries) if size else None


def journal_size(text):
    """ "Archived and active journals take up 1.2G in the file system." -> bytes"""
    m = re.search(r"take up ([\d.]+)([BKMGT])", text)
    return int(float(m.group(1)) * 1024 ** "BKMGT".index(m.group(2))) if m else 0


def journal():
    if not which("journalctl"):
        return None
    size = journal_size(run(["journalctl", "--disk-usage"], timeout=60)) - JOURNAL_KEEP
    command = ["journalctl", "--rotate", f"--vacuum-size={JOURNAL_KEEP}"]
    files = [f for d in JOURNALS for f in files_in(d) if f.endswith((".journal", ".journal~"))] if size > 0 else []
    # The oldest first, which is the order they are deleted in. "system@000661ae-f962.journal~" is a part of "system".
    entries = sorted((entry(re.split(r"@|\.journal", os.path.basename(f))[0], disk_size(f), date=modified(f)) for f in files),
                     key=lambda e: e["date"])
    return item("journal", size, [command], root=True, entries=entries) if size > 0 else None


# ------------------------------------------------------------- the home folder
def emptied(iid, folders, listing):
    """An item for everything inside these folders, which stay. Links are deleted, never followed.
    listing() returns the entries; without them it can still be emptied."""
    folders = [f for f in folders if os.path.isdir(f) and not os.path.islink(f)]
    size = sum(disk_size(f) for d in folders for f in files_in(d))
    if not any(os.listdir(f) for f in folders if os.access(f, os.R_OK)):
        return None
    try:
        entries = listing()
    except OSError:
        entries = []
    # Folders without write permission can't be emptied, so they get it first.
    return item(iid, size, [["find", *folders, "-xdev", "-type", "d", "!", "-perm", "-u=rwx", "-exec", "chmod", "u+rwx", "{}", ";"],
                            ["find", *folders, "-xdev", "-mindepth", "1", "-delete"]], entries=entries)


def thumbnails():
    # Lists the folders of the previews, not of the pictures: that would look as if the pictures were deleted.
    folder = os.path.join(HOME, ".cache", "thumbnails")
    return emptied("thumbnails", [folder], lambda: grouped((short(os.path.dirname(f)), f) for f in files_in(folder)))


def trash():
    return trash_in("trash", os.path.join(HOME, ".local", "share", "Trash"))


def trash_in(iid, base, top=""):
    return emptied(iid, [os.path.join(base, d) for d in ("files", "info", "expunged")], lambda: trashed(base, top))


def other_disks(text):
    """Where the partitions of /proc/self/mountinfo are mounted that hold neither the system nor the home folder. No network folders."""
    mounts = []
    for line in text.splitlines():
        left, _sep, right = line.partition(" - ")
        left, right = left.split(), right.split()
        if len(left) > 4 and len(right) > 1 and right[1].startswith("/dev/") and not right[1].startswith("/dev/loop"):
            mounts.append((re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), left[4]), right[1]))
    ours = {source for folder, source in mounts if (HOME + "/").startswith(folder.rstrip("/") + "/")}
    found = {}
    for folder, source in mounts:
        if source not in ours and not re.match(r"/(boot|efi|sysroot|var|usr|nix)(/|$)", folder):
            found.setdefault(source, folder)  # the same partition may be mounted twice
    return sorted(found.values())


def trash_on(folder):
    """The user's own trash at the top of another disk, as file managers make it."""
    uid = str(os.getuid())
    for base in (os.path.join(folder, ".Trash-" + uid), os.path.join(folder, ".Trash", uid)):
        if os.path.isdir(base) and not os.path.islink(base) and not os.path.islink(os.path.dirname(base)) and os.access(base, os.W_OK):
            found = trash_in("trash:" + folder, base, folder)
            if found:
                yield found


def trashed(base, top=""):
    entries = []
    for name in os.listdir(os.path.join(base, "files")):
        path = os.path.join(base, "files", name)
        size = disk_size(path) + (0 if os.path.islink(path) else sum(disk_size(f) for f in files_in(path)))
        info = os.path.join(base, "info", name + ".trashinfo")
        where = ""
        try:
            with open(info, encoding="utf-8", errors="replace") as f:
                original = re.search(r"^Path=(.+)$", f.read(), re.M)
            if original:
                original = os.path.join(top, unquote(original.group(1)))  # on other disks it starts at their top
                name, where = os.path.basename(original) or name, short(os.path.dirname(original))
        except OSError:
            pass
        entries.append(entry(name, size, date=modified(info), where=where))
    return by_size(entries)


PARTS = (trash, crashes, journal, thumbnails, package_cache, kernels, snaps, nix)


def mounted():
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
            return other_disks(f.read())
    except OSError:
        return []


def main():
    items, errors = [], []
    with ThreadPoolExecutor(len(PARTS)) as pool:
        for part, job in [(p, pool.submit(p)) for p in PARTS]:
            try:
                found = job.result()
            except Exception as exc:  # one part that fails doesn't hide the others
                errors.append(f"{part.__name__}: {exc}")
                continue
            if found:
                items.append(found)
    for folder in mounted():
        try:
            items += trash_on(folder)
        except Exception as exc:
            errors.append(f"{folder}: {exc}")
    items.sort(key=lambda i: -i["size"])
    return {"items": items, "errors": errors}


if __name__ == "__main__":
    json.dump(main(), sys.stdout)
