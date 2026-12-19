# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Nix profiles and Guix profiles (user-level; they work on any distribution, NixOS and Guix System included)."""
import glob
import json
import os
import re

from .base import HOME, Manager, N_, apply_launchers, available, best_matches, commands_in, desktop_apps, item, query, run, which


def _store_name(path):
    """/nix/store/<hash>-name-1.2.3 -> (name, version)"""
    base = os.path.basename(path.rstrip("/"))
    base = base.split("-", 1)[1] if "-" in base else base
    m = re.match(r"(.+?)-(\d[^/]*)$", base)
    return (m.group(1), m.group(2)) if m else (base, "")


def _launchers(paths):
    return [f for p in paths for f in sorted(glob.glob(f"{p}/share/applications/*.desktop"))]


def _launcher(paths):
    return next(iter(desktop_apps(_launchers(paths)).values()), None)


FEATURES = ("--extra-experimental-features", "nix-command flakes")


class Nix(Manager):
    id = "nix"
    label = "Nix"
    requires = ("nix", "nix-env")
    note = N_("Only your own Nix profile is changed. Packages from configuration.nix can't be removed here.")
    blurb = N_("Packages installed in your Nix profile (nix profile / nix-env).")
    install_cmd = ("nix", *FEATURES, "profile", "install")

    @staticmethod
    def _uses_env():
        """True for a profile managed by nix-env. The two tools are exclusive: "nix profile" would convert it."""
        profiles = (f"{HOME}/.nix-profile", f"{HOME}/.local/state/nix/profile")
        if any(os.path.exists(f"{p}/manifest.json") for p in profiles):
            return False
        return not which("nix") or any(os.path.exists(f"{p}/manifest.nix") for p in profiles)

    def scan(self, system):
        system["nix_env"] = self._uses_env()
        return self._scan_env() if system["nix_env"] else self._scan_profile()

    def _scan_env(self):
        items = []
        for line in run(["nix-env", "-q"]).split():
            m = re.match(r"(.+?)-(\d.*)$", line)
            name, ver = m.groups() if m else (line, "")
            items.append(item("nix", line, name, version=ver,
                              extra={"mode": "env", "remove": line, "attr": name}))
        return items

    def _scan_profile(self):
        try:
            elements = json.loads(run(["nix", *FEATURES, "profile", "list", "--json"], timeout=60))["elements"]
        except (ValueError, KeyError):
            return []
        items = []
        # nix >= 2.20 gives {name: element}; older versions a plain list, where the store path identifies it.
        for key, el in elements.items() if isinstance(elements, dict) else [(None, e) for e in elements]:
            paths = el.get("storePaths") or []
            stored, ver = _store_name(paths[0]) if paths else (key or "", "")
            # "legacyPackages.x86_64-linux.hello" -> "hello"
            attr = ".".join((el.get("attrPath") or "").split(".")[2:]) or stored
            url = el.get("originalUrl") or ""
            name = key or attr
            it = item("nix", name, name, version=ver, summary=url,
                      extra={"mode": "profile", "remove": key or (paths[0] if paths else name), "paths": paths,
                             "attr": attr, "local": bool(url) and "nixpkgs" not in url})
            entry = _launcher(paths)
            items.append(apply_launchers(it, entry) if entry else it)
        return items

    def steps(self, items, data_paths=None, clean=True):
        out = []
        prof = [i for i in items if i.extra.get("mode") == "profile"]
        if prof:
            out.append((["nix", *FEATURES, "profile", "remove"] + [i.extra["remove"] for i in prof], prof))
        env = [i for i in items if i.extra.get("mode") != "profile"]
        if env:
            out.append((["nix-env", "-e"] + [i.extra["remove"] for i in env], env))
        return out

    def install_name(self, e):
        return str(e.extra.get("attr") or e.pkg)

    def install_steps(self, entries, system):
        attrs = [self.install_name(e) for e in entries]
        if system.get("nix_env"):
            return [(["nix-env", "-f", "<nixpkgs>", "-iA"], attrs, entries)]
        return [(list(self.install_cmd), [f"nixpkgs#{a}" for a in attrs], entries)]

    def can_search(self, system):
        return True

    def search(self, words, system):
        rows = []
        if system.get("nix_env"):
            # "attribute  name-version  description", in aligned columns
            for line in query(["nix-env", "-f", "<nixpkgs>", "-qaP", "--description"]).splitlines():
                cols = re.split(r"\s{2,}", line.strip(), maxsplit=2)
                m = re.match(r".+?-(\d.*)$", cols[1]) if len(cols) > 1 else None
                if len(cols) > 1:
                    rows.append((cols[0], cols[2] if len(cols) > 2 else "", m.group(1) if m else ""))
        else:  # the first search downloads and indexes all of nixpkgs
            found = json.loads(query(["nix", *FEATURES, "search", "nixpkgs", *[re.escape(w) for w in words], "--json"]))
            # "legacyPackages.x86_64-linux.hello" -> "hello"
            rows = [(".".join(path.split(".")[2:]), p.get("description") or "", p.get("version") or "")
                    for path, p in found.items()]
        return [available("nix", attr, attr, summary=summary, version=version, extra={"attr": attr})
                for attr, summary, version in best_matches(words, rows)]

    def install_paths(self, it):
        return it.get("extra", {}).get("paths", [])

    def run_commands(self, it):
        return [c for path in self.install_paths(it) for c in commands_in(path + "/bin", it["pkg"])]

    def launchers(self, it):
        return _launchers(self.install_paths(it))


class Guix(Manager):
    id = "guix"
    label = "Guix"
    requires = ("guix",)
    blurb = N_("Packages installed in your Guix profile.")
    remove_cmd = ("guix", "package", "--remove")
    install_cmd = ("guix", "install")

    def scan(self, system):
        items = []
        for line in run(["guix", "package", "--list-installed"], timeout=60).splitlines():
            cols = [c.strip() for c in line.split("\t")]
            if len(cols) >= 4:
                name, ver, out, path = cols[:4]
                it = item("guix", name, name, version=ver, extra={"output": out, "path": path})
                entry = _launcher([path])
                items.append(apply_launchers(it, entry) if entry else it)
        return items

    def can_search(self, system):
        return True

    def search(self, words, system):
        rows = []
        for block in query(["guix", "search", *[re.escape(w) for w in words]]).split("\n\n"):
            f = dict(re.findall(r"^(name|version|synopsis): (.*)$", block, re.M))
            if f.get("name"):
                rows.append((f["name"], f.get("synopsis", ""), f.get("version", "")))
        return [available("guix", name, name, summary=summary, version=version)
                for name, summary, version in best_matches(words, rows)]

    def install_paths(self, it):
        return [it["extra"]["path"]] if it.get("extra", {}).get("path") else []

    run_commands = Nix.run_commands
    launchers = Nix.launchers
