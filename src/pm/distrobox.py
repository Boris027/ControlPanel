# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Distrobox containers (the container itself is the "program")."""
import re

from .base import Manager, N_, item, run


class Distrobox(Manager):
    id = "distrobox"
    label = "Distrobox"
    icon = "utilities-terminal-symbolic"
    requires = ("distrobox",)
    note = N_("The container and everything stored inside it is deleted. Your home folder is not touched.")
    blurb = N_("Distrobox containers. Uninstalling one deletes the container.")

    def scan(self, system):
        items = []
        for line in run(["distrobox", "list", "--no-color"], timeout=60).splitlines()[1:]:
            cols = [c.strip() for c in line.split("|")]
            if len(cols) >= 4 and cols[1]:
                items.append(item("distrobox", cols[1], cols[1], summary=cols[3], version=cols[2],
                                  extra={"id": cols[0], "status": cols[2], "image": cols[3]}))
        return items

    def steps(self, items, data_paths=None, clean=True):
        # "yes |" answers the confirmation prompt on distrobox versions that ask despite --force.
        return [(["sh", "-c", 'yes | distrobox rm --force "$@"', "distrobox"] + self.names(items), items)]

    def can_install(self, e):
        return bool(re.fullmatch(self.name_re, e.pkg)
                    and re.fullmatch(r"[A-Za-z0-9][\w./:@-]*", str(e.extra.get("image", ""))))

    def install_steps(self, entries, system):
        script = 'yes | distrobox create --image "$1" --name "$2"'
        return [(["sh", "-c", script, "distrobox", e.extra["image"]], [e.pkg], [e]) for e in entries]

    def data_paths(self, it):
        return []

    def run_commands(self, it):
        return [f"distrobox enter {it['pkg']}"]
