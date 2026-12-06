#!/usr/bin/env python3
"""Host-side helper: find where programs live and which user data they left behind.

argv[1] is a JSON list of {key, source, pkg, name, extra}. Prints
{key: {"install": [{"path", "size"}], "data": [{"path", "size"}]}}.
Data matching is deliberately conservative (exact, case-insensitive folder names only).
"""
import json
import os
import re
import subprocess
import sys

HOME = os.path.expanduser("~")
ENV = dict(os.environ, LC_ALL="C")
SKIP_SHARE = {"doc", "man", "locale", "icons", "applications", "licenses", "bash-completion", "zsh",
              "metainfo", "appdata", "info", "help", "pixmaps", "mime", "glib-2.0", "fonts", "themes"}


def size_of(path):
    try:
        if os.path.isfile(path) or os.path.islink(path):
            return os.lstat(path).st_size
        total = 0
        for root, _dirs, files in os.walk(path, followlinks=False):
            for f in files:
                try:
                    total += os.lstat(os.path.join(root, f)).st_size
                except OSError:
                    pass
        return total
    except OSError:
        return 0


def entry(path):
    return {"path": path, "size": size_of(path), "isdir": os.path.isdir(path)}


def name_variants(*names):
    out = set()
    for n in names:
        if not n:
            continue
        n = n.lower().strip()
        out.update({n, n.replace(" ", "-"), n.replace(" ", ""), n.replace(" ", "_"), n.replace("-", "")})
        if n.endswith(".appimage"):
            out.add(n[:-9])
    out = {v for v in out if len(v) > 2}
    return out


def home_data(variants):
    found = []
    for parent in (".config", ".local/share", ".local/state", ".cache"):
        base = os.path.join(HOME, parent)
        try:
            for e in os.listdir(base):
                if e.lower() in variants:
                    found.append(os.path.join(base, e))
        except OSError:
            pass
    try:
        for e in os.listdir(HOME):
            if e.startswith(".") and e[1:].lower() in variants and e not in (".config", ".local", ".cache", ".var"):
                found.append(os.path.join(HOME, e))
    except OSError:
        pass
    return found


def rpm_install_dirs(name):
    try:
        out = subprocess.run(["rpm", "-ql", name], capture_output=True, text=True, env=ENV, timeout=30).stdout
    except Exception:
        return []
    dirs, bins = {}, []
    for f in out.splitlines():
        m = re.match(r"(/opt/[^/]+|/usr/lib(?:64)?/[^/]+|/usr/libexec/[^/]+|/usr/share/([^/]+))(/|$)", f)
        if m:
            if m.group(2) and m.group(2) in SKIP_SHARE:
                continue
            top = m.group(1)
            if top.startswith("/usr/lib") and top.rsplit("/", 1)[1].endswith((".so", ".a")):
                continue
            dirs[top] = dirs.get(top, 0) + 1
        elif f.startswith(("/usr/bin/", "/usr/sbin/")):
            bins.append(f)
    ranked = [d for d, _ in sorted(dirs.items(), key=lambda kv: -kv[1])
              if os.path.isdir(d) and not d.rsplit("/", 1)[1].startswith(".")]
    base = name.lower()
    named = [d for d in ranked if base.startswith(d.rsplit("/", 1)[1].lower()[:4])
             or d.rsplit("/", 1)[1].lower().startswith(base[:4])]
    ranked = (named or ranked)[:3]
    if not ranked and bins:
        ranked = [bins[0]]
    return ranked


def locate(it):
    src, pkg, extra = it["source"], it["pkg"], it.get("extra", {})
    install, data = [], []
    if src == "flatpak":
        inst = extra.get("installation", "user")
        root = f"{HOME}/.local/share/flatpak" if inst == "user" else "/var/lib/flatpak"
        if extra.get("runtime"):
            rid, branch = pkg.split("//")
            install = [f"{root}/runtime/{rid}"]
        else:
            install = [f"{root}/app/{pkg}"]
            data = [f"{HOME}/.var/app/{pkg}"]
    elif src == "rpm":
        name = extra.get("package", pkg)
        install = rpm_install_dirs(name)
        if it.get("kind") == "app":
            data = home_data(name_variants(name, it.get("name")))
    elif src == "snap":
        install = [f"/snap/{pkg}"]
        data = [f"{HOME}/snap/{pkg}"]
    elif src == "appimage":
        install = [pkg]
        data = home_data(name_variants(it.get("name"), os.path.basename(pkg)))
    return {"install": [entry(p) for p in install if os.path.exists(p)],
            "data": [entry(p) for p in data if os.path.exists(p)]}


if __name__ == "__main__":
    items = json.loads(sys.argv[1])
    json.dump({i["key"]: locate(i) for i in items}, sys.stdout)
