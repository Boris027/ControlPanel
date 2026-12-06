#!/usr/bin/env python3
"""Host-side scanner.

This script runs on the *host* system (through `flatpak-spawn --host` when the
app is sandboxed). It inventories every installed program (Flatpak, RPM, Snap,
AppImage) and prints a single JSON document on stdout. Icons are embedded as
base64 so the sandboxed UI needs no filesystem permissions.
"""
import base64
import glob
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
import sys

HOME = os.path.expanduser("~")
ENV = dict(os.environ, LC_ALL="C", LANG="C")
MAX_ICON = 160 * 1024
SIZE_UNITS = {"bytes": 1, "kB": 1000, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4}


def run(cmd, timeout=120):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, env=ENV, timeout=timeout)
        return p.stdout
    except Exception:
        return ""


def parse_size(text):
    parts = text.replace(",", ".").split()
    if len(parts) != 2:
        return 0
    try:
        return int(float(parts[0]) * SIZE_UNITS.get(parts[1], 1))
    except ValueError:
        return 0


# --------------------------------------------------------------------- icons
ICON_DIRS = [
    f"{HOME}/.local/share/icons",
    f"{HOME}/.local/share/flatpak/exports/share/icons",
    "/var/lib/flatpak/exports/share/icons",
    "/usr/share/icons",
]
SIZES = ["scalable", "256x256", "128x128", "512x512", "96x96", "64x64", "48x48", "192x192", "72x72", "32x32"]
THEMES = ["hicolor", "Adwaita", "breeze", "Papirus"]
_icon_cache = {}


def _read_icon(path):
    try:
        if os.path.getsize(path) > MAX_ICON:
            return None
        with open(path, "rb") as f:
            data = f.read()
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        if ext not in ("png", "svg", "xpm"):
            return None
        if ext == "xpm":
            return None
        return {"ext": ext, "data": base64.b64encode(data).decode()}
    except OSError:
        return None


def find_icon(name):
    if not name:
        return None
    if name in _icon_cache:
        return _icon_cache[name]
    result = None
    if os.path.isabs(name):
        result = _read_icon(name) if os.path.exists(name) else None
    else:
        base = os.path.splitext(name)[0] if name.endswith((".png", ".svg")) else name
        for size in SIZES:
            for d in ICON_DIRS:
                for theme in THEMES:
                    for ext in ("svg", "png"):
                        p = f"{d}/{theme}/{size}/apps/{base}.{ext}"
                        if os.path.exists(p):
                            result = _read_icon(p)
                            if result:
                                break
                    if result:
                        break
                if result:
                    break
            if result:
                break
        if not result:
            for ext in ("png", "svg"):
                p = f"/usr/share/pixmaps/{base}.{ext}"
                if os.path.exists(p):
                    result = _read_icon(p)
                    if result:
                        break
    _icon_cache[name] = result
    return result


# ------------------------------------------------------------ desktop files
def parse_desktop(path):
    entry = {}
    try:
        in_main = False
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    in_main = line == "[Desktop Entry]"
                    continue
                if in_main and "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    if k not in entry:  # first (unlocalised) wins
                        entry[k.strip()] = v.strip()
    except OSError:
        pass
    return entry


# ------------------------------------------------------------------- flatpak
def scan_flatpak():
    if not shutil.which("flatpak"):
        return []
    out = run(["flatpak", "list", "--app",
               "--columns=application,name,version,branch,origin,installation,size,description"])
    items = []
    for line in out.splitlines():
        cols = line.split("\t")
        if len(cols) < 7:
            continue
        app_id, name, version, branch, origin, inst, size = cols[:7]
        desc = cols[7] if len(cols) > 7 else ""
        root = f"{HOME}/.local/share/flatpak" if inst == "user" else "/var/lib/flatpak"
        exports = f"{root}/exports/share/icons"
        icon = None
        for size_dir in SIZES:
            for ext in ("svg", "png"):
                p = f"{exports}/hicolor/{size_dir}/apps/{app_id}.{ext}"
                if os.path.exists(p):
                    icon = _read_icon(p)
                    if icon:
                        break
            if icon:
                break
        try:
            date = os.stat(f"{root}/app/{app_id}").st_mtime
        except OSError:
            date = 0
        items.append({
            "source": "flatpak", "key": f"flatpak:{inst}:{app_id}", "pkg": app_id,
            "name": name or app_id, "summary": desc, "version": version or branch,
            "size": parse_size(size), "date": date, "icon": icon, "kind": "app",
            "protected": False,
            "extra": {"installation": inst, "origin": origin, "branch": branch},
        })
    return items


# ----------------------------------------------------------------------- rpm
def protected_rpms():
    names = {"dnf", "dnf5", "rpm", "glibc", "bash", "systemd", "kernel-core", "sudo", "polkit",
             "flatpak", "coreutils", "filesystem", "setup", "shadow-utils", "util-linux", "python3",
             "dbus", "dbus-broker", "NetworkManager", "grub2-common", "dracut", "libgcc"}
    for conf in glob.glob("/etc/dnf/protected.d/*.conf") + glob.glob("/etc/yum/protected.d/*.conf"):
        try:
            with open(conf) as f:
                names.update(l.strip() for l in f if l.strip() and not l.startswith("#"))
        except OSError:
            pass
    running = os.uname().release
    out = run(["rpm", "-qf", f"/lib/modules/{running}/vmlinuz", "--qf", "%{NAME}\n"]).strip()
    if out and " " not in out:
        names.add(out)
    return names


def scan_rpm():
    if not shutil.which("rpm"):
        return []
    # Which package owns each launcher (.desktop) file -> "app" packages.
    desktops = sorted(glob.glob("/usr/share/applications/**/*.desktop", recursive=True))
    owners = {}

    def owner_of(path):
        out = run(["rpm", "-qf", "--qf", "%{NAME}.%{ARCH}\n", path]).split("\n")[0].strip()
        return path, ("" if " " in out else out)

    with ThreadPoolExecutor(max_workers=8) as pool:
        for path, owner in pool.map(owner_of, desktops):
            if not owner:
                continue
            entry = parse_desktop(path)
            if entry.get("Type", "Application") != "Application" or entry.get("NoDisplay") == "true":
                continue
            owners.setdefault(owner, entry)
    protected = protected_rpms()
    fmt = "%{NAME}\t%{ARCH}\t%{EPOCH}:%{VERSION}-%{RELEASE}\t%{SIZE}\t%{INSTALLTIME}\t%{SUMMARY}\n"
    items = []
    for line in run(["rpm", "-qa", "--qf", fmt]).splitlines():
        cols = line.split("\t")
        if len(cols) < 6 or cols[0] == "gpg-pubkey":
            continue
        name, arch, ver, size, date, summary = cols[:6]
        ver = ver.replace("(none):", "")
        entry = owners.get(f"{name}.{arch}")
        item = {
            "source": "rpm", "key": f"rpm:{name}.{arch}", "pkg": f"{name}.{arch}",
            "name": entry.get("Name", name) if entry else name,
            "summary": (entry.get("Comment") if entry and entry.get("Comment") else summary),
            "version": ver, "size": int(size or 0), "date": int(date or 0),
            "icon": find_icon(entry.get("Icon")) if entry else None,
            "kind": "app" if entry else "package",
            "protected": name in protected,
            "extra": {"package": name, "arch": arch},
        }
        items.append(item)
    return items


# ---------------------------------------------------------------------- snap
def scan_snap():
    if not shutil.which("snap"):
        return []
    items = []
    for line in run(["snap", "list"]).splitlines()[1:]:
        cols = line.split()
        if len(cols) < 4:
            continue
        name, version = cols[0], cols[1]
        notes = cols[-1] if len(cols) >= 6 else ""
        if name in ("core", "snapd", "bare") or name.startswith("core") or name.startswith("gnome-") \
                or name.startswith("gtk-common"):
            continue
        items.append({
            "source": "snap", "key": f"snap:{name}", "pkg": name, "name": name, "summary": "",
            "version": version, "size": 0, "date": 0, "icon": None, "kind": "app",
            "protected": "base" in notes, "extra": {},
        })
    return items


# ------------------------------------------------------------------ appimage
def scan_appimage():
    found = {}  # appimage path -> record

    def record(path):
        return found.setdefault(path, {"files": [path], "name": None, "icon": None, "comment": ""})

    for d in glob.glob(f"{HOME}/.local/share/applications/*.desktop"):
        entry = parse_desktop(d)
        exec_line = entry.get("Exec", "")
        for tok in exec_line.replace('"', " ").split():
            if tok.lower().endswith(".appimage") and os.path.exists(tok):
                rec = record(tok)
                rec["files"].append(d)
                rec["name"] = entry.get("Name")
                rec["comment"] = entry.get("Comment", "")
                icon_name = entry.get("Icon")
                rec["icon"] = find_icon(icon_name)
                if icon_name and os.path.isabs(icon_name) and os.path.exists(icon_name):
                    rec["files"].append(icon_name)
                break
    for pattern in (f"{HOME}/Applications/*", f"{HOME}/AppImages/*", f"{HOME}/.local/bin/*",
                    f"{HOME}/.local/share/AppImage/*", f"{HOME}/Downloads/*"):
        for p in glob.glob(pattern + ".AppImage") + glob.glob(pattern + ".appimage"):
            if os.path.isfile(p):
                record(p)
    items = []
    for path, rec in found.items():
        base = os.path.basename(path)
        try:
            st = os.stat(path)
            size, date = st.st_size, st.st_mtime
        except OSError:
            continue
        items.append({
            "source": "appimage", "key": f"appimage:{path}", "pkg": path,
            "name": rec["name"] or base.rsplit(".", 1)[0], "summary": rec["comment"] or path,
            "version": "", "size": size, "date": date, "icon": rec["icon"], "kind": "app",
            "protected": False, "extra": {"files": rec["files"]},
        })
    return items


# -------------------------------------------------------------------- unused
def scan_unused(items):
    """Dependencies nothing needs any more: RPM 'unneeded' packages + unused Flatpak runtimes."""
    out = []
    by_pkg = {i["pkg"]: i for i in items if i["source"] == "rpm"}
    if shutil.which("dnf"):
        q = run(["dnf", "repoquery", "--unneeded", "--queryformat", "%{name}.%{arch}\\n"], timeout=180)
        for line in q.splitlines():
            it = by_pkg.get(line.strip())
            if it and not it["protected"]:
                c = dict(it)
                c.update(kind="unused", key="unused:" + it["key"])
                out.append(c)
    if shutil.which("flatpak"):
        runtimes = {}
        for line in run(["flatpak", "list", "--runtime",
                         "--columns=application,branch,installation,size,name"]).splitlines():
            cols = line.split("\t")
            if len(cols) >= 5:
                runtimes[(cols[0], cols[1])] = cols
        try:
            # flatpak has no dry-run: answer "no" to every prompt so nothing is removed.
            p = subprocess.run(["flatpak", "uninstall", "--unused"], input="n\nn\nn\n", capture_output=True,
                               text=True, env=ENV, timeout=60)
            text = p.stdout + p.stderr
        except Exception:
            text = ""
        seen = set()
        for line in text.splitlines():
            m = re.match(r"\s*\d+\.\s+(?:\[.\]\s+)?(\S+)\s+(\S+)", line)
            if m and m.groups() in runtimes and m.groups() not in seen:
                seen.add(m.groups())
                rid, branch = m.groups()
                _, _, inst, size, name = runtimes[(rid, branch)][:5]
                out.append({
                    "source": "flatpak", "key": f"unused:flatpak:{inst}:{rid}//{branch}",
                    "pkg": f"{rid}//{branch}", "name": name or rid, "summary": rid,
                    "version": branch, "size": parse_size(size), "date": 0, "icon": None,
                    "kind": "unused", "protected": False,
                    "extra": {"installation": inst, "origin": "", "branch": branch, "runtime": True},
                })
    return out


def main():
    items = []
    for fn in (scan_flatpak, scan_rpm, scan_snap, scan_appimage):
        try:
            items.extend(fn())
        except Exception as exc:  # one broken backend must not hide the others
            print(f"scanner: {fn.__name__} failed: {exc}", file=sys.stderr)
    try:
        items.extend(scan_unused(items))
    except Exception as exc:
        print(f"scanner: scan_unused failed: {exc}", file=sys.stderr)
    json.dump(items, sys.stdout)


if __name__ == "__main__":
    main()
