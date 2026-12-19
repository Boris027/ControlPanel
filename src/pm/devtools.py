# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Developer-tool package managers that install per user: pipx, uv, cargo, npm."""
import json
import os
import re

from .base import HOME, ROOT_PATH, Manager, N_, commands_in, item, mtime, query, read_text, run, update, which, writable


class Pipx(Manager):
    id = "pipx"
    label = "pipx"
    requires = ("pipx",)
    remove_cmd = ("pipx", "uninstall")
    install_cmd = ("pipx", "install")
    blurb = N_("Python applications installed with pipx.")

    def _home(self):
        for p in (os.environ.get("PIPX_HOME"), f"{HOME}/.local/share/pipx", f"{HOME}/.local/pipx"):
            if p and os.path.isdir(f"{p}/venvs"):
                return p
        return f"{HOME}/.local/share/pipx"

    def scan(self, system):
        try:
            data = json.loads(run(["pipx", "list", "--json"], timeout=60))
        except ValueError:
            return []
        items = []
        for name, venv in data.get("venvs", {}).items():
            main = venv.get("metadata", {}).get("main_package", {})
            package = main.get("package") or name
            spec = main.get("package_or_url") or package
            path = f"{self._home()}/venvs/{name}"
            items.append(item("pipx", name, name, version=main.get("package_version", ""),
                              summary=", ".join(main.get("apps", [])), date=mtime(path),
                              extra={"path": path, "package": package, "local": "/" in spec or ":" in spec, "commands": main.get("apps", [])}))
        return items

    def run_commands(self, it):
        return it["extra"].get("commands", [])

    def install_paths(self, it):
        return [it["extra"]["path"]]


class Uv(Manager):
    id = "uv"
    label = "uv"
    requires = ("uv",)
    remove_cmd = ("uv", "tool", "uninstall")
    install_cmd = ("uv", "tool", "install")  # one tool per call
    blurb = N_("Command-line tools installed with “uv tool install”.")

    def scan(self, system):
        tool_dir = run(["uv", "tool", "dir"]).strip() or f"{HOME}/.local/share/uv/tools"
        items = []
        for line in run(["uv", "tool", "list"]).splitlines():
            m = re.match(r"^([A-Za-z0-9]\S*)\s+v(\d\S*)", line)
            if m:
                name, ver = m.groups()
                items.append(item("uv", name, name, version=ver, date=mtime(f"{tool_dir}/{name}"),
                                  extra={"path": f"{tool_dir}/{name}"}))
        return items

    def steps(self, items, data_paths=None, clean=True):
        return [(["uv", "tool", "uninstall", i.pkg], [i]) for i in items]

    def install_steps(self, entries, system):
        return [(list(self.install_cmd), [e.pkg], [e]) for e in entries]

    def run_commands(self, it):  # every tool has its own folder, and its commands are linked from there
        folder = run(["uv", "tool", "dir", "--bin"]).strip() or f"{HOME}/.local/bin"
        mine = os.path.realpath(it["extra"]["path"]) + os.sep
        return [c for c in commands_in(folder, it["pkg"]) if os.path.realpath(os.path.join(folder, c)).startswith(mine)]

    def install_paths(self, it):
        return [it["extra"]["path"]]


class Cargo(Manager):
    id = "cargo"
    label = "Cargo"
    requires = ("cargo",)
    remove_cmd = ("cargo", "uninstall")
    install_cmd = ("cargo", "install")
    blurb = N_("Rust programs installed with “cargo install”.")

    def scan(self, system):
        bin_dir = os.environ.get("CARGO_HOME", f"{HOME}/.cargo") + "/bin"
        items, cur = [], None
        for line in run(["cargo", "install", "--list"]).splitlines():
            m = re.match(r"^(\S+) v(\S+?)(?: \((.*)\))?:$", line)
            if m:
                cur = item("cargo", m.group(1), m.group(1), version=m.group(2), summary=m.group(3) or "",
                           extra={"bins": [], "local": bool(m.group(3))})  # from a folder or git, not crates.io
                items.append(cur)
            elif cur and line.strip():
                cur["extra"]["bins"].append(line.strip())
                cur["date"] = max(cur["date"] or 0, mtime(f"{bin_dir}/{line.strip()}"))
        for it in items:
            it["summary"] = it["summary"] or ", ".join(it["extra"]["bins"])
            it["extra"]["dir"] = bin_dir
        return items

    def install_paths(self, it):
        return [f"{it['extra']['dir']}/{b}" for b in it["extra"]["bins"]]

    def run_commands(self, it):
        return [b if which(b) else f"{it['extra']['dir']}/{b}" for b in it["extra"]["bins"]]


class Npm(Manager):
    id = "npm"
    label = "NPM"
    requires = ("npm",)
    blurb = N_("Global Node.js packages installed with “npm install -g”.")

    install_cmd = ("npm", "install", "-g")
    name_re = r"(@[a-z0-9~][a-z0-9._~-]*/)?[A-Za-z0-9][A-Za-z0-9._~-]*"

    def needs_root_install(self, entries, system):
        return bool(system.get("npm_root"))

    def install_steps(self, entries, system):
        cmd = list(self.install_cmd)
        return [(self._as_root(cmd) if system.get("npm_root") else cmd, self.names(entries), entries)]

    @staticmethod
    def _as_root(cmd):  # pkexec starts with a minimal PATH in which npm may not find node
        return ["env", f"PATH={ROOT_PATH}"] + cmd

    def needs_root(self, items):
        return any(i.extra.get("root") for i in items)

    def scan(self, system):
        prefix = run(["npm", "prefix", "-g"]).strip()
        root = f"{prefix}/lib/node_modules"
        try:
            deps = json.loads(run(["npm", "ls", "-g", "--depth=0", "--json"], timeout=60)).get("dependencies", {})
        except ValueError:
            return []
        needs_root = bool(prefix) and not writable(root)
        system["npm_root"] = needs_root
        system["npm_distro"] = needs_root and prefix == "/usr"
        return [item("npm", name, name, version=d.get("version", ""), date=mtime(f"{root}/{name}"),
                     protected=name in ("npm", "corepack"), extra={"root": needs_root, "path": f"{root}/{name}"})
                for name, d in deps.items()]

    updates = True
    update_cmd = ("npm", "install", "-g")

    def check_updates(self, system, fresh):
        if system.get("npm_distro"):
            return []  # these files belong to the distribution's packages, which update them
        data = json.loads(query(["npm", "outdated", "-g", "--json"], ok=(0, 1)) or "{}")  # 1: there are some
        if isinstance(data.get("error"), dict) and "summary" in data["error"]:
            raise RuntimeError(data["error"]["summary"] or data["error"].get("code"))
        return [update("npm", name, name, d["latest"], d["current"], extra={"root": bool(system.get("npm_root"))})
                for name, d in data.items() if d.get("current") and d.get("latest") not in (None, d["current"])]

    def update_steps(self, items, everything, system):
        cmd = list(self.update_cmd) + [f"{i.pkg}@latest" for i in items]
        return [(self._as_root(cmd) if system.get("npm_root") else cmd, items)]

    def steps(self, items, data_paths=None, clean=True):
        out = []
        for as_root in (False, True):
            group = [i for i in items if bool(i.extra.get("root")) == as_root]
            if group:
                cmd = ["npm", "uninstall", "-g"] + self.names(group)
                out.append((self._as_root(cmd) if as_root else cmd, group))
        return out

    def install_paths(self, it):
        return [it["extra"]["path"]]

    def run_commands(self, it):
        try:
            programs = json.loads(read_text(it["extra"]["path"] + "/package.json")).get("bin") or {}
        except (ValueError, AttributeError):
            return []
        return sorted(programs) if isinstance(programs, dict) else [it["pkg"].split("/")[-1]]
