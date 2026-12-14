import re

from .base import HOME, Manager, item, query, run, update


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

    def steps(self, items, data_paths=None):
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

    def install_paths(self, it):
        return [f"/snap/{it['pkg']}"]

    def data_paths(self, it):
        return [f"{HOME}/snap/{it['pkg']}"]
