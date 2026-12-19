# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
import glob
import os
import re
import shlex

from .base import HOME, N_, Manager, exec_command, file_info, find_icon, item, parse_desktop, name_variants, home_data, need, run, which

# Runs on the host as "python3 -c INSTALL <file> <name>". The program itself hands out its launcher and icon, so this only
# happens after the user has confirmed.
INSTALL = r'''
import os, re, shutil, subprocess, sys, tempfile
source, name = sys.argv[1:3]
home = os.path.expanduser("~")
folder = os.path.join(home, "Applications")
target = os.path.join(folder, name + ".AppImage")
os.makedirs(folder, exist_ok=True)
if os.path.realpath(source) != os.path.realpath(target):
    shutil.copyfile(source, target + ".part")
    os.chmod(target + ".part", 0o755)
    os.replace(target + ".part", target)
    try:
        os.remove(source)
    except OSError as exc:
        print("The original file stays where it is:", exc)
else:
    os.chmod(target, 0o755)
print("Installed", target)

entry, icon = {}, "application-x-executable"
with tempfile.TemporaryDirectory() as tmp:
    root = os.path.join(tmp, "squashfs-root")
    def extract(pattern):
        try:
            subprocess.run([target, "--appimage-extract", pattern], cwd=tmp, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print("Could not look inside:", exc)
    def inside(path):  # links in there must not lead to other files of this computer
        real = os.path.realpath(path)
        return real if real.startswith(os.path.realpath(root) + os.sep) and os.path.isfile(real) else None
    extract("*.desktop")
    found = sorted(f for f in (os.listdir(root) if os.path.isdir(root) else []) if f.endswith(".desktop"))
    path = found and inside(os.path.join(root, found[0]))
    if path:
        main = False
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    main = line == "[Desktop Entry]"
                elif main and "=" in line:
                    key, value = line.split("=", 1)
                    entry.setdefault(key.strip(), value.strip())
    wanted = entry.get("Icon", "")
    if re.fullmatch(r"[\w.+ -]+", wanted):
        extract(wanted + ".*")
        extract("usr/share/icons/hicolor/*/apps/" + wanted + ".*")
    extract(".DirIcon")
    candidates = [os.path.join(root, wanted + e) for e in (".svg", ".png")] if wanted else []
    candidates += [os.path.join(d, f) for d, _s, files in os.walk(os.path.join(root, "usr")) for f in sorted(files)]
    candidates.append(os.path.join(root, ".DirIcon"))
    for path in filter(None, map(inside, candidates)):
        with open(path, "rb") as f:
            start = f.read(512)
        ext = ".png" if start.startswith(b"\x89PNG") else ".svg" if b"<svg" in start or b"<?xml" in start else None
        if ext:
            icons = os.path.join(home, ".local/share/icons/appimages")
            os.makedirs(icons, exist_ok=True)
            icon = os.path.join(icons, name + ext)
            shutil.copyfile(path, icon)
            break

launchers = os.path.join(home, ".local/share/applications")
os.makedirs(launchers, exist_ok=True)
args = re.findall(r"%[fFuU]", entry.get("Exec", ""))[:1]
command = '"' + re.sub(r'(["`$\\])', r"\\\1", target) + '"'
lines = ["[Desktop Entry]", "Type=Application", "Name=" + entry.get("Name", name), "Exec=" + " ".join([command.replace("%", "%%")] + args),
         "Icon=" + icon, "Terminal=" + entry.get("Terminal", "false")]
lines += [k + "=" + v for k, v in entry.items() if re.fullmatch(r"(Name|Comment|GenericName|Keywords)\[[\w@.]+\]|Comment|GenericName|"
                                                               r"Categories|MimeType|StartupWMClass|StartupNotify|Keywords", k)]
with open(os.path.join(launchers, "appimage-" + name + ".desktop"), "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
print("Added to the menu:", entry.get("Name", name))
'''
_MACHINES = {3: "i686", 40: "armv7l", 62: "x86_64", 183: "aarch64"}
# What older AppImages need to start, and the package that has it.
_FUSE = (("dnf", "rpm", "fuse-libs"), ("zypper", "zypper", "libfuse2"), ("pacman", "pacman", "fuse2"), ("apt-get", "apt", "libfuse2"))


class AppImage(Manager):
    id = "appimage"
    label = "AppImage"
    icon = "application-x-executable-symbolic"
    note = N_("AppImage files are deleted permanently.")
    windowed = True
    _cache = None

    def detect(self, system):
        return bool(self.scan(system))

    def scan(self, system):
        if self._cache is not None:
            return self._cache
        found = {}

        def record(path):
            return found.setdefault(path, {"files": [path], "name": None, "icon": None, "comment": ""})

        for d in glob.glob(f"{HOME}/.local/share/applications/*.desktop"):
            entry = parse_desktop(d)
            for tok in entry.get("Exec", "").replace('"', " ").split():
                if tok.lower().endswith(".appimage") and os.path.exists(tok):
                    rec = record(tok)
                    rec["files"].append(d)
                    rec["name"] = entry.get("Name")
                    rec["comment"] = entry.get("Comment", "")
                    icon_name = entry.get("Icon")
                    rec["icon"] = find_icon(icon_name)
                    # Its own icon is deleted with it, but never one of the system's, which others may share.
                    if icon_name and os.path.isabs(icon_name) and os.path.isfile(icon_name) \
                            and os.path.normpath(icon_name).startswith(HOME + os.sep):
                        rec["files"].append(icon_name)
                    break
        for pattern in (f"{HOME}/Applications/*", f"{HOME}/AppImages/*", f"{HOME}/.local/bin/*",
                        f"{HOME}/.local/share/AppImage/*", f"{HOME}/Downloads/*"):
            for p in glob.glob(pattern + ".AppImage") + glob.glob(pattern + ".appimage"):
                if os.path.isfile(p):
                    record(p)
        items = []
        for path, rec in found.items():
            try:
                st = os.stat(path)
            except OSError:
                continue
            # A file in a folder of the administrator (/opt…) can only be deleted with the password.
            root = any(not os.access(os.path.dirname(f) or "/", os.W_OK) for f in rec["files"])
            items.append(item("appimage", path, rec["name"] or os.path.basename(path).rsplit(".", 1)[0],
                              key=f"appimage:{path}", summary=rec["comment"] or path, size=st.st_size,
                              date=st.st_mtime, icon=rec["icon"], extra={"files": rec["files"], "root": root}))
        self._cache = items
        return items

    def needs_root(self, items):
        return any(i.extra.get("root") for i in items)

    def steps(self, items, data_paths=None, clean=True):
        out = [(["rm", "-f", "--", *it.extra["files"]], [it]) for it in items if not it.extra.get("root")]
        admin = [it for it in items if it.extra.get("root")]  # one password prompt for all of them
        return out + ([(["rm", "-f", "--", *[f for it in admin for f in it.extra["files"]]], admin)] if admin else [])

    def install_paths(self, it):
        return [it["pkg"]]

    def launchers(self, it):
        return [f for f in it["extra"].get("files", []) if f.endswith(".desktop")]

    def run_commands(self, it):
        launcher = next(iter(self.launchers(it)), None)
        path = shlex.quote(it["pkg"])
        return [(launcher and exec_command(parse_desktop(launcher))) or (path if os.access(it["pkg"], os.X_OK)
                                                                         else f"chmod +x {path} && {path}")]

    def inspect_file(self, path, fmt, system):
        with open(path, "rb") as f:
            start = f.read(1 << 20)  # the part that mounts the rest and starts it
        stem = os.path.basename(path)
        stem = stem[:-9] if stem.lower().endswith(".appimage") else stem
        title = re.split(r"[-_ ](?:v?\d|x86|amd64|arm|aarch|linux)", stem, flags=re.I)[0] or stem
        name = re.sub(r"[^\w.+-]+", "-", title).strip("-.") or "program"
        version = re.search(r"[-_ ]v?(\d+(?:\.\d+)+)", stem)
        arch = _MACHINES.get(int.from_bytes(start[18:20], "little"), "")
        target = f"{HOME}/Applications/{name}.AppImage"
        info = file_info(name, title=title, version=version.group(1) if version else "", arch=arch, size=os.path.getsize(path),
                         facts={"here": os.path.realpath(path) == os.path.realpath(target)})
        if arch != os.uname().machine and (arch, os.uname().machine) != ("i686", "x86_64"):
            info["error"] = "arch"
        if os.path.exists(target):
            info["relation"], info["installed"] = "other", target
        if b"libfuse.so.2" in start and "libfuse.so.2" not in run([which("ldconfig") or "ldconfig", "-p"]):
            tool = next((f for f in _FUSE if which(f[0])), None)
            package = tool and tool[2]
            if package == "libfuse2" and "Package: libfuse2t64" in run(["apt-cache", "show", "libfuse2t64"]):
                package = "libfuse2t64"
            info["needs"] = [need(package, "install", manager=tool[1]) if tool and not system.get("immutable") else
                             need("libfuse.so.2", "missing")]
        return info

    def file_steps(self, path, info, system):
        return [(["python3", "-c", INSTALL, path, info["name"]], False)]

    def data_paths(self, it):
        return home_data(name_variants(it.get("name"), os.path.basename(it["pkg"])))
