"""Homebrew / Linuxbrew (formulae and casks)."""
import json
import os

from .base import Manager, N_, item, mark_unused, query, run, update, which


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

    def steps(self, items, data_paths=None):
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

    def install_paths(self, it):
        pre = self._prefix()
        extra = it.get("extra", {})
        path = f"{pre}/Caskroom/{extra['token']}" if extra.get("cask") else f"{pre}/Cellar/{it['pkg']}"
        return [path] if pre else []
