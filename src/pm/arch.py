# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Pacman (Arch, Manjaro, EndeavourOS, CachyOS, SteamOS…) and the AUR."""
import glob
import json
import os
import re
import threading
import urllib.parse
import urllib.request

from .base import (APP_NEEDS, MAX_RESULTS, OUTDATED, Manager, N_, apply_launchers, ask, available, best_matches, desktop_apps, diagnose, file_info, item,
                   mark_unused, mtime, need, parse_size, query, rank, read_text, run, update, which)

LOCAL = "/var/lib/pacman/local"
AUR_HELPERS = ("yay", "paru", "pikaur", "trizen", "aura")
DESKTOP_RE = re.compile(r"^usr/share/applications/[^/\n]+\.desktop$", re.M)
_cache = {}
_lock = threading.Lock()


def _pkg_of(d):
    """Folder in the local database -> package name ("gtk4-1:4.14-1" -> "gtk4")."""
    parts = d.rsplit("-", 2)
    return parts[0] if len(parts) == 3 else d


def _pacman_db():
    """Every installed package (parsed once from `pacman -Qi`), flagged foreign when it came from the AUR."""
    with _lock:
        if "db" not in _cache:
            _cache["db"] = _read_pacman_db()
        return _cache["db"]


def _read_pacman_db():
    owners, dates = {}, {}
    for d in os.listdir(LOCAL):
        name = _pkg_of(d)
        dates[name] = mtime(f"{LOCAL}/{d}")
        text = read_text(f"{LOCAL}/{d}/files")
        if "usr/share/applications/" in text:
            owners[name] = ["/" + p for p in DESKTOP_RE.findall(text)]
    apps = desktop_apps(sorted({p for ps in owners.values() for p in ps}))
    foreign = set(run(["pacman", "-Qmq"]).split())
    protected = set(run(["pacman", "-Qgq", "base"]).split()) | {
        "pacman", "glibc", "bash", "systemd", "sudo", "coreutils", "filesystem", "linux", "linux-lts", "linux-zen",
        "linux-hardened", "linux-firmware", "grub", "base", "gcc-libs", "util-linux", "polkit", "flatpak",
        "linux-cachyos", "linux-neptune"} | APP_NEEDS
    base = read_text(f"/usr/lib/modules/{os.uname().release}/pkgbase").strip()
    if base:
        protected.add(base)
    items = []
    for block in run(["pacman", "-Qi"]).split("\n\n"):
        f = {}
        for line in block.splitlines():
            if " : " in line:
                k, v = line.split(" : ", 1)
                f[k.strip()] = v.strip()
        name = f.get("Name")
        if not name:
            continue
        entry = next((apps[p] for p in owners.get(name, []) if p in apps), None)
        it = item("pacman", name, name, summary=f.get("Description", ""), version=f.get("Version", ""),
                  size=parse_size(f.get("Installed Size", "")), date=dates.get(name, 0),
                  protected=name in protected, extra={"package": name, "reason": f.get("Install Reason", ""),
                                                      "foreign": name in foreign})
        items.append(apply_launchers(it, entry))
    return items


def _parse_updates(text):
    """"name 1.0-1 -> 1.1-1" lines (checkupdates, yay -Qua…) -> [(name, old, new)], without the ignored ones."""
    return re.findall(r"^(\S+) (\S+) -> (\S+)$", text, re.M)


class Pacman(Manager):
    id = "pacman"
    label = "Pacman"
    icon = "cp-package-symbolic"
    system = True
    app_detect = True
    root = True
    preview_supported = True
    install_cmd = ("pacman", "-S", "--needed", "--noconfirm")

    def detect(self, system):
        return bool(which("pacman")) and bool(glob.glob(f"{LOCAL}/*/desc"))

    def can_install(self, e):
        return super().can_install(e) and not e.extra.get("foreign")  # foreign = not in the repositories

    def can_search(self, system):
        return system.get("id") != "steamos"  # its system partition is read-only

    def search(self, words, system):
        rows = re.findall(r"^([^\s/]+)/(\S+) (\S+).*\n    (.*)$", query(["pacman", "-Ss"], ok=(0, 1)), re.M)
        return [available("pacman", name, name, summary=summary, version=version,
                          extra={"package": name, "repository": repo})
                for name, summary, version, repo in best_matches(words, ((n, s, v, r) for r, n, v, s in rows))]

    def install_hint(self, output):
        return OUTDATED if re.search(r"failed retrieving file|error: 404|failed to retrieve", output) else ""

    def scan(self, system):
        system["aur_helper"] = os.path.basename(which(*AUR_HELPERS) or "")
        aur_separate = bool(which(*AUR_HELPERS))
        return [dict(i) for i in _pacman_db() if not (aur_separate and i["extra"]["foreign"])]

    updates = updates_os = True
    update_all_cmd = ("pacman", "-Syu", "--noconfirm")

    def check_updates(self, system, fresh):
        # checkupdates works on a copy of the package lists. "pacman -Sy" alone would lead to a partial upgrade.
        if not which("checkupdates"):
            raise RuntimeError("Checking for updates needs the package pacman-contrib: sudo pacman -S pacman-contrib")
        return [update("pacman", name, name, new, old)
                for name, old, new in _parse_updates(query(["checkupdates"], ok=(0, 2)))]  # 2: none

    def scan_unused(self, items, system):
        orphans = set(run(["pacman", "-Qdtq"]).split())
        return [mark_unused(i) for i in items if i["pkg"] in orphans and not i["protected"]]

    cleans = True

    def steps(self, items, data_paths=None, clean=True):
        return [(["pacman", "-Rs" if clean else "-R", "--noconfirm"] + self.names(items), items)]

    def preview_argv(self, items, clean=True):
        return ["pacman", "-Rsp" if clean else "-Rp", "--print-format", "%n"] + self.names(items)

    def parse_preview(self, text):
        # -Rs removes only dependencies nothing else needs; anything beyond the targets is "unused".
        return [(l.strip(), "unused") for l in text.splitlines() if l.strip() and " " not in l.strip()]

    def file_list(self, it):
        return [l.split(" ", 1)[1] for l in run(["pacman", "-Ql", it["pkg"]], timeout=30).splitlines() if " " in l]

    def inspect_file(self, path, fmt, system):
        _code, text = ask(["pacman", "-Qip", path])
        f = dict(re.findall(r"^(\S.*?)\s* : (.*)$", text, re.M))
        if not f.get("Name"):
            return file_info(os.path.basename(path), error="damaged", detail=text)
        name, version = f["Name"], f.get("Version", "")
        have = run(["pacman", "-Q", name]).split()
        info = file_info(name, version=version, summary=f.get("Description", ""), arch=f.get("Architecture", ""),
                         size=parse_size(f.get("Installed Size", "")), license=f.get("Licenses", ""),
                         publisher=re.sub(r"\s*<.*", "", f.get("Packager", "")), installed=have[1] if len(have) == 2 else "",
                         signed="Signature" in f.get("Validated By", ""))
        if info["installed"]:
            order = run(["vercmp", version, info["installed"]]).strip()
            info["relation"] = {"0": "same", "-1": "older"}.get(order, "newer")
        if info["arch"] not in ("any", os.uname().machine):
            info["error"] = "arch"
            return info
        code, text = ask(["pacman", "-Up", "--print-format", "@@ %n %v", path])
        if code:
            info["detail"] = text
            info["error"], info["needs"] = diagnose(text)
        else:
            have = dict(line.split(" ", 1) for line in run(["pacman", "-Q"]).splitlines() if " " in line)
            info["needs"] = [need(n, "upgrade" if n in have else "install", v)
                             for n, v in re.findall(r"^@@ (\S+) (\S+)$", text, re.M) if n != name]
        return info

    def file_steps(self, path, info, system):
        return [(["pacman", "-U", "--noconfirm", path], True)]


class Aur(Pacman):
    id = "aur"
    label = "AUR"
    cat_title = N_("AUR packages")
    system = False
    app_detect = False
    blurb = N_("Packages built from the Arch User Repository (installed with yay, paru…). They are removed with pacman.")

    def detect(self, system):
        return Pacman.detect(self, system) and bool(which(*AUR_HELPERS))

    updates_os = False

    def check_updates(self, system, fresh):
        helper = which("yay", "paru", "pikaur", "trizen")
        if not helper:
            return []
        command = f"{os.path.basename(helper)} -Sua"
        # protected: listed, but can't be chosen. The helper has to show the build script and ask for the password.
        return [update("aur", name, name, new, old, protected=True, extra={"command": command})
                for name, old, new in _parse_updates(query([helper, "-Qua"], ok=(0, 1)))]  # 1: none

    install_cmd = None  # "Import" doesn't build them: nobody has looked at their build scripts

    # -- "Install" section: the user sees a warning and the build script first
    _BUILD = {"yay": ("yay", "-Sa", "--noconfirm", "--needed", "--sudo", "pkexec"),
              "paru": ("paru", "-Sa", "--noconfirm", "--skipreview", "--needed", "--sudo", "pkexec")}

    def can_search(self, system):
        return (Pacman.can_search(self, system) and system.get("aur_helper") in self._BUILD
                and not system.get("root"))  # makepkg refuses to run as root

    @staticmethod
    def _ask(path):
        req = urllib.request.Request("https://aur.archlinux.org/rpc/v5/" + path, headers={"User-Agent": "AUR client"})
        with urllib.request.urlopen(req, timeout=30) as answer:
            return json.load(answer)

    def search(self, words, system):
        word = urllib.parse.quote(max(words, key=len), safe="")  # the server takes one
        data = self._ask(f"search/{word}?by=name-desc")
        if data.get("error"):  # too many results
            data = self._ask(f"search/{word}?by=name")
            if data.get("error"):
                data = self._ask("info?arg[]=" + urllib.parse.quote("-".join(words), safe=""))
        found = []
        for p in data.get("results", []):
            score = rank(words, p.get("Description"), p["Name"])
            if score is not None:
                found.append((score, -(p.get("NumVotes") or 0), p["Name"], p))
        return [available("aur", p["Name"], p["Name"], summary=p.get("Description") or "", version=p.get("Version", ""),
                          extra={"package": p["Name"], "base": p.get("PackageBase") or p["Name"],
                                 "votes": p.get("NumVotes") or 0, "outdated": bool(p.get("OutOfDate"))})
                for _s, _v, _n, p in sorted(found, key=lambda f: f[:3])[:MAX_RESULTS]]

    def can_get(self, e):
        return all(re.fullmatch(self.name_re, str(v)) for v in (e.pkg, e.extra.get("base", e.pkg)))

    def get_steps(self, e, system):
        return [(list(self._BUILD[system["aur_helper"]]), [e.pkg], [e])]

    def needs_root_install(self, entries, system):
        return False  # it asks for the password itself, when the package is built

    def scan(self, system):
        return [dict(i, source="aur", key=f"aur:{i['pkg']}") for i in _pacman_db() if i["extra"]["foreign"]]
