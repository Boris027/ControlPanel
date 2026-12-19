# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
import glob
import json
import os
import re

from .base import HOME, MAX_RESULTS, N_, PAGE, Manager, ask, available, download, fetch_icons, file_info, item, query, run, update


class Snap(Manager):
    id = "snap"
    label = "Snap"
    icon = "cp-package-symbolic"
    requires = ("snap",)
    root = True
    install_cmd = ("snap", "install")

    def scan(self, system):
        items = []
        for line in run(["snap", "list"]).splitlines()[1:]:
            cols = line.split()
            if len(cols) < 4:
                continue
            name, version = cols[0], cols[1]
            notes = cols[-1] if len(cols) >= 6 else ""
            if re.fullmatch(r"core\d*|snapd|bare", name) or name.startswith(("gnome-", "gtk-common")):
                continue
            items.append(item("snap", name, name, version=version, protected="base" in notes,
                              extra={"classic": "classic" in notes}))
        return items

    updates = True
    update_cmd = update_all_cmd = ("snap", "refresh")

    def check_updates(self, system, fresh):
        rows = [line.split() for line in query(["snap", "refresh", "--list"]).splitlines()[1:]]
        return [update("snap", cols[0], cols[0], cols[1]) for cols in rows if len(cols) >= 3]

    def steps(self, items, data_paths=None, clean=True):
        # Without --purge snapd keeps a snapshot of the data, so it is used only when deleting data was asked for.
        # snap accepts --purge for one name at a time: loop, inside a single password prompt.
        data_paths = data_paths or {}
        keep = [i for i in items if not data_paths.get(i.key)]
        purge = [i for i in items if data_paths.get(i.key)]
        out = [(["snap", "remove"] + self.names(keep), keep)] if keep else []
        if len(purge) == 1:
            out.append((["snap", "remove", "--purge", purge[0].pkg], purge))
        elif purge:
            out.append((["sh", "-c", 'rc=0; for s in "$@"; do snap remove --purge "$s" || rc=1; done; exit $rc', "sh"]
                        + self.names(purge), purge))
        return out

    def install_steps(self, entries, system):
        strict = [e for e in entries if not e.extra.get("classic")]
        out = [(["snap", "install"], self.names(strict), strict)] if strict else []
        return out + [(["snap", "install", "--classic"], [e.pkg], [e]) for e in entries if e.extra.get("classic")]

    def can_search(self, system):
        return True

    def search(self, words, system):
        rows = [line.split(None, 4) for line in query(["snap", "find", " ".join(words)]).splitlines()[1:]]
        return [available("snap", name, name, summary=summary, version=version,
                          extra={"classic": "classic" in notes, "publisher": publisher.rstrip("✓✪*")})
                for name, version, publisher, notes, summary in (r for r in rows if len(r) == 5)][:MAX_RESULTS]

    # -- the catalogue of the Snap Store (which doesn't say how often something is installed)
    sections = (("featured", N_("Featured snaps")),)
    categories = {"audiovideo": "music-and-audio", "development": "development", "education": "education", "game": "games",
                  "graphics": "art-and-design", "healthfitness": "health-and-fitness", "network": "social",
                  "office": "productivity", "science": "science", "system": "security", "utility": "utilities"}

    def can_browse(self, system):
        return True

    def browse(self, section, page, system):
        machine = {"x86_64": "amd64", "aarch64": "arm64", "armv7l": "armhf", "i686": "i386"}.get(os.uname().machine,
                                                                                               os.uname().machine)
        found = json.loads(download("https://api.snapcraft.io/v2/snaps/find?fields=title,summary,version,media,confinement,"
                                    f"publisher&architecture={machine}&category={section.split('/')[-1]}",
                                    {"Snap-Device-Series": "16"}))["results"]
        out, icons = [], {}
        for r in found[(page - 1) * PAGE:page * PAGE]:
            info, revision = r["snap"], r.get("revision") or {}
            out.append(available("snap", r["name"], info.get("title") or r["name"], summary=info.get("summary") or "",
                                 version=revision.get("version") or "",
                                 extra={"classic": revision.get("confinement") == "classic",
                                        "publisher": (info.get("publisher") or {}).get("display-name") or ""}))
            icons[r["name"]] = next((m["url"] for m in info.get("media") or [] if m.get("type") == "icon"), None)
        fetch_icons(out, icons)
        return out, -(-len(found) // PAGE)

    def inspect_file(self, path, fmt, system):
        _code, text = ask(["snap", "info", "--verbose", path])
        f = dict(re.findall(r"^\s*([a-z-]+):\s+(.+?)\s*$", text, re.M))
        if not f.get("name"):
            return file_info(os.path.basename(path), error="damaged", detail=text)
        f = {k: v.strip("\"'") for k, v in f.items()}
        version = f.get("version", "").split(" ")[0]
        have = next((line.split()[1] for line in run(["snap", "list"]).splitlines()[1:] if line.split()[:1] == [f["name"]]), "")
        # The store signs separately, so a file on its own never is.
        return file_info(f["name"], version=version, summary=f.get("summary", ""), installed=have, signed=False,
                         relation="new" if not have else "same" if have == version else "other",
                         facts={"classic": f.get("confinement") == "classic"})

    def file_steps(self, path, info, system):
        return [(["snap", "install", "--dangerous", *(["--classic"] if info["facts"].get("classic") else []), path], True)]

    def run_commands(self, it):
        commands = sorted(p for p in os.listdir("/snap/bin") if p.split(".")[0] == it["pkg"]) if os.path.isdir("/snap/bin") else []
        return commands or [f"snap run {it['pkg']}"]

    def launchers(self, it):
        return sorted(glob.glob(f"/var/lib/snapd/desktop/applications/{glob.escape(it['pkg'])}_*.desktop"))

    def install_paths(self, it):
        return [f"/snap/{it['pkg']}"]

    def data_paths(self, it):
        return [f"{HOME}/snap/{it['pkg']}"]
