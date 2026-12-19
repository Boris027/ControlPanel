# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Homebrew / Linuxbrew (formulae and casks)."""
import json
import os

from .base import Manager, N_, available, best_matches, commands_in, item, mark_unused, query, run, update, which


class Brew(Manager):
    id = "brew"
    label = "Homebrew"
    requires = ("brew",)
    note = N_("Homebrew refuses to remove a formula that other installed formulae need.")

    def _prefix(self):
        p = which("brew")
        return os.path.dirname(os.path.dirname(p)) if p else ""  # bin/brew is a symlink: do not resolve it

    def scan(self, system):
        try:
            data = json.loads(run(["env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew", "info", "--json=v2", "--installed"],
                                  timeout=240))
        except ValueError:
            return []
        items = []
        for f in data.get("formulae", []):
            inst = (f.get("installed") or [{}])[0]
            on_request = inst.get("installed_on_request", True)
            items.append(item("brew", f["name"], f["name"], summary=f.get("desc") or "",
                              version=inst.get("version", ""), date=inst.get("time", 0) or 0,
                              kind="app" if on_request else "package",
                              extra={"cask": False, "tap": f.get("tap", "")}))
        for c in data.get("casks", []):
            names = c.get("name") or []
            items.append(item("brew", f"cask:{c['token']}", names[0] if names else c["token"],
                              summary=c.get("desc") or "", version=str(c.get("installed") or ""),
                              date=c.get("installed_time", 0) or 0,
                              extra={"cask": True, "token": c["token"], "tap": c.get("tap", "")}))
        return items

    def scan_unused(self, items, system):
        by_name = {i["pkg"]: i for i in items if i["source"] == "brew"}
        out, grab = [], False
        for line in run(["env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew", "autoremove", "--dry-run"], timeout=120).splitlines():
            if line.startswith("==> Would autoremove"):
                grab = True
            elif grab and line.strip() in by_name:
                out.append(mark_unused(by_name[line.strip()]))
        return out

    updates = True
    update_cmd = update_all_cmd = ("env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew", "upgrade")

    def check_updates(self, system, fresh):
        if fresh:
            query(["brew", "update", "--quiet"])
        data = json.loads(query(["env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew", "outdated", "--json=v2"]))
        out = []
        for group, prefix in (("formulae", ""), ("casks", "cask:")):
            for e in data.get(group, []):
                old = e.get("installed_versions") or [""]
                if not e.get("pinned"):
                    out.append(update("brew", prefix + e["name"], e["name"], e.get("current_version", ""),
                                      old if isinstance(old, str) else old[-1]))
        return out

    def update_steps(self, items, everything, system):
        if everything:
            return [(list(self.update_all_cmd), items)]
        out = []
        for flag, cask in (("--formula", False), ("--cask", True)):
            group = [i for i in items if i.pkg.startswith("cask:") == cask]
            if group:
                out.append((list(self.update_cmd) + [flag] + [i.pkg.split(":")[-1] for i in group], group))
        return out

    cleans = True

    def clean_steps(self, items):
        return [(["env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew", "autoremove"], False)]

    def run_commands(self, it):
        if it.get("extra", {}).get("cask"):
            return []
        return commands_in(f"{self._prefix()}/opt/{it['pkg']}/bin", it["pkg"])

    def steps(self, items, data_paths=None, clean=True):
        env = ["env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew", "uninstall"]
        out = []
        formulae = [i for i in items if not i.extra.get("cask")]
        casks = [i for i in items if i.extra.get("cask")]
        if formulae:
            out.append((env + ["--formula"] + [i.pkg for i in formulae], formulae))
        if casks:
            out.append((env + ["--cask"] + [i.extra["token"] for i in casks], casks))
        return out

    install_cmd = ("env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew", "install")
    name_re = r"([a-z0-9][\w.-]*/[a-z0-9][\w.-]*/)?[A-Za-z0-9][\w.+@-]*"  # optionally user/tap/name

    def install_name(self, e):
        name, tap = str(e.extra.get("token") or e.pkg), str(e.extra.get("tap") or "")
        return name if tap in ("", "homebrew/core", "homebrew/cask") else f"{tap}/{name}"

    def install_steps(self, entries, system):
        out = []
        for flag, cask in (("--formula", False), ("--cask", True)):
            group = [e for e in entries if bool(e.extra.get("cask")) == cask]
            if group:
                out.append((list(self.install_cmd) + [flag], [self.install_name(e) for e in group], group))
        return out

    def can_search(self, system):
        return not system.get("root")  # Homebrew refuses to run as root

    def search(self, words, system):
        env = ["env", "HOMEBREW_NO_AUTO_UPDATE=1", "brew"]
        names = [n for n in query(env + ["search", "--formula", max(words, key=len)], ok=(0, 1)).split("\n")
                 if n and " " not in n]  # 1: none
        names = [r[0] for r in best_matches(words, ((n, " ".join(words)) for n in names), 40)]
        if not names:
            return []
        rows = []
        for f in json.loads(query(env + ["info", "--json=v2", "--formula", *names], timeout=240)).get("formulae", []):
            mac_only = any(r.get("name") == "macos" and not r.get("version") for r in f.get("requirements") or [])
            if not f.get("disabled") and not mac_only:
                rows.append((f["name"], f.get("desc") or "", (f.get("versions") or {}).get("stable") or "", f.get("tap") or ""))
        return [available("brew", name, name, summary=summary, version=version, extra={"cask": False, "tap": tap})
                for name, summary, version, tap in best_matches(words, rows)]

    def install_paths(self, it):
        pre = self._prefix()
        extra = it.get("extra", {})
        path = f"{pre}/Caskroom/{extra['token']}" if extra.get("cask") else f"{pre}/Cellar/{it['pkg']}"
        return [path] if pre else []
