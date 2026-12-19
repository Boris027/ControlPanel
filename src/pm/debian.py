# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""APT / dpkg (Debian, Ubuntu, Mint, Pop!_OS, Kali…)."""
import glob
import os
import re

from .base import (APP_NEEDS, Manager, apply_launchers, ask, available, best_matches, desktop_apps, diagnose, file_info, item, mark_unused, mtime, need,
                   query, read_text, run, to_int, update, which, with_arch)

INFO = "/var/lib/dpkg/info"
DESKTOP_RE = re.compile(r"^/usr/share/applications/[^/\n]+\.desktop$", re.M)


class Apt(Manager):
    id = "apt"
    label = "APT"
    icon = "cp-package-symbolic"
    system = True
    app_detect = True
    root = True
    preview_supported = True
    remove_cmd = ("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "remove", "-y")
    install_cmd = ("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y")

    def can_search(self, system):
        return True

    def search(self, words, system):
        lines = (line.partition(" - ") for line in query(["apt-cache", "search", "."]).splitlines())
        rows = best_matches(words, ((name, summary) for name, _sep, summary in lines))
        if not rows:
            return []
        details = {}
        for block in run(["apt-cache", "show", "--no-all-versions", *[r[0] for r in rows]]).split("\n\n"):
            fields = dict(re.findall(r"^([A-Z][\w-]*): (.*)$", block, re.M))
            if fields.get("Filename"):  # else no repository has it
                details.setdefault(fields["Package"], fields)
        return [available("apt", name, name, summary=summary, version=d.get("Version", ""), size=d.get("Size"),
                          extra={"package": name}) for name, summary in rows for d in [details.get(name)] if d]

    def get_steps(self, e, system):
        # Old package lists point to files that are gone. Never removes other packages to make room for a new one.
        script = 'apt-get -q update; ' + " ".join(self._UPGRADE) + ' install --no-remove "$@"'
        return [(["sh", "-c", script, "sh"], [self.install_name(e)], [e])]

    def detect(self, system):
        # dpkg alone also exists on other distributions as a build tool, with an empty database.
        return bool(which("dpkg-query") and which("apt-get")) and bool(glob.glob(f"{INFO}/*.list"))

    def _owners(self):
        owners = {}
        for lst in glob.glob(f"{INFO}/*.list"):
            text = read_text(lst)
            if "/usr/share/applications/" in text:
                owners[os.path.basename(lst)[:-5]] = DESKTOP_RE.findall(text)
        return owners

    def scan(self, system):
        owners = self._owners()
        apps = desktop_apps(sorted({p for ps in owners.values() for p in ps}))
        kernel = "linux-image-" + os.uname().release
        fixed = {"apt", "dpkg", "libc6", "systemd", "sudo", "bash", "coreutils", "grub-common", "grub-pc",
                 "grub-efi-amd64", "network-manager", "policykit-1", "polkitd", "dbus", "util-linux", "login",
                 "init", "ubuntu-minimal", "ubuntu-standard", "linux-image-generic", "linux-generic",
                 "linux-image-amd64", "flatpak", "python3", "libgcc-s1"} | APP_NEEDS
        fmt = "${binary:Package}\t${Version}\t${Installed-Size}\t${Essential}\t${Priority}\t${db:Status-Abbrev}\t${binary:Summary}\n"
        items = []
        for line in run(["dpkg-query", "-W", "-f=" + fmt]).splitlines():
            cols = line.split("\t")
            if len(cols) < 7 or not cols[5].startswith("ii"):
                continue
            pkg, ver, size, essential, prio, _st, summary = cols[:7]
            base = pkg.split(":")[0]
            date = mtime(f"{INFO}/{pkg}.list") or mtime(f"{INFO}/{base}.list")
            entry = next((apps[p] for p in owners.get(pkg, []) + owners.get(base, []) if p in apps), None)
            it = item("apt", pkg, with_arch(base, pkg.partition(":")[2]), summary=summary, version=ver, size=to_int(size) * 1024, date=date,
                      protected=essential == "yes" or prio == "required" or base in fixed or pkg == kernel,
                      extra={"package": base})
            items.append(apply_launchers(it, entry))
        return items

    updates = updates_os = True
    refresh_cmd = ("apt-get", "update")
    # Wait for other package tools; keep configuration files that were edited (nobody can answer dpkg's question).
    _UPGRADE = ("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "-y", "-o", "DPkg::Lock::Timeout=120",
                "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold")
    update_cmd = True  # see update_steps()

    @staticmethod
    def _upgrade(system):
        # "upgrade" never removes a package. KDE neon requires the full variant.
        return ["dist-upgrade"] if system.get("id") == "neon" else ["upgrade", "--with-new-pkgs"]

    def check_updates(self, system, fresh):
        text = query(["apt-get", "-s", "-o", "Debug::NoLocking=1", *self._upgrade(system)])
        return [update("apt", m.group(1), with_arch(*m.group(1).partition(":")[::2]), m.group(3), m.group(2),
                       extra={"package": m.group(1).split(":")[0]})
                for m in re.finditer(r"^Inst (\S+) \[([^\]]*)\] \((\S+)", text, re.M)]  # no [old]: a new dependency

    def update_steps(self, items, everything, system):
        if everything:
            return [([*self._UPGRADE, *self._upgrade(system)], items)]
        # "install" would mark dependencies as chosen by the user, so "autoremove" would keep them forever.
        script = ('auto=$(apt-mark showauto "$@"); ' + " ".join(self._UPGRADE) + ' install --only-upgrade "$@"; rc=$?; '
                  '[ -z "$auto" ] || apt-mark auto $auto >/dev/null; exit $rc')
        return [(["sh", "-c", script, "sh"] + self.names(items), items)]

    def scan_unused(self, items, system):
        by_name = {i["pkg"]: i for i in items if i["source"] == "apt"}
        by_base = {i["extra"]["package"]: i for i in by_name.values()}
        out = []
        for line in run(["apt-get", "-s", "autoremove"]).splitlines():
            m = re.match(r"Remv (\S+)", line)
            it = m and (by_name.get(m.group(1)) or by_base.get(m.group(1)))
            if it and not it["protected"]:
                out.append(mark_unused(it))
        return out

    cleans = True

    def steps(self, items, data_paths=None, clean=True):
        return [([*self.remove_cmd, *(["--auto-remove"] if clean else [])] + self.names(items), items)]

    # apt-get doesn't say why it removes a package, so it is asked twice: without and with unused dependencies.
    _PREVIEW = 'apt-get -s remove "$@"; echo @@UNUSED; [ "$0" = keep ] || apt-get -s --auto-remove remove "$@"'

    def preview_argv(self, items, clean=True):
        return ["sh", "-c", self._PREVIEW, "clean" if clean else "keep"] + self.names(items)

    def parse_preview(self, text):
        before, _sep, after = text.partition("@@UNUSED")
        needed, every = (re.findall(r"^Remv (\S+)", part, re.M) for part in (before, after))
        return [(name, "dependent") for name in needed] + [(name, "unused") for name in every if name not in needed]

    def file_list(self, it):
        name = it["pkg"]
        return (read_text(f"{INFO}/{name}.list") or read_text(f"{INFO}/{name.split(':')[0]}.list")).splitlines()

    def inspect_file(self, path, fmt, system):
        _code, text = ask(["dpkg-deb", "--field", path])
        f = dict(re.findall(r"^([A-Z][\w-]*): (.*)$", text, re.M))
        if not f.get("Package"):
            return file_info(os.path.basename(path), error="damaged", detail=text)
        name, version, arch = f["Package"], f.get("Version", ""), f.get("Architecture", "")
        have = run(["dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${Version}\n", f"{name}:{arch}" if arch != "all" else name])
        have = next((line.split("\t")[1] for line in have.splitlines() if line.startswith("ii")), "")
        info = file_info(name, version=version, summary=f.get("Description", ""), arch=arch, installed=have,
                         size=to_int(f.get("Installed-Size")) * 1024, publisher=re.sub(r"\s*<.*", "", f.get("Maintainer", "")))
        if have:
            info["relation"] = "same" if have == version else "newer" if ask(
                ["dpkg", "--compare-versions", version, "gt", have])[0] == 0 else "older"
        if arch not in ["all", *run(["dpkg", "--print-architecture"]).split(), *run(["dpkg", "--print-foreign-architectures"]).split()]:
            info["error"] = "arch"
            return info
        code, text = ask(["apt-get", "-s", "-o", "Debug::NoLocking=1", "install", *self._replace(info), path])
        if code:
            info["detail"] = text
            info["error"], info["needs"] = diagnose(text)
            return info
        for action, pkg, old, new in re.findall(r"^(Inst|Remv) (\S+)(?: \[([^\]]*)\])?(?: \((\S+))?", text, re.M):
            if pkg.split(":")[0] != name:
                info["needs"].append(need(pkg, "remove" if action == "Remv" else "upgrade" if old else "install", new or old))
        return info

    @staticmethod
    def _replace(info):
        return {"same": ["--reinstall"], "older": ["--allow-downgrades"]}.get(info["relation"], [])

    def file_steps(self, path, info, system):
        # Only what the dialog has shown may be removed.
        keep = [] if any(n["status"] == "remove" for n in info["needs"]) else ["--no-remove"]
        return [([*self._UPGRADE, "install", *keep, *self._replace(info), path], True)]
