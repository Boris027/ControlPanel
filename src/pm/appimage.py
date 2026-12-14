import glob
import os

from .base import HOME, N_, Manager, find_icon, item, parse_desktop, name_variants, home_data


class AppImage(Manager):
    id = "appimage"
    label = "AppImage"
    icon = "application-x-executable-symbolic"
    note = N_("AppImage files are deleted permanently.")
    _cache = None

    def detect(self, system):
        return bool(self.scan(system))

    def scan(self, system):
        if self._cache is not None:
            return self._cache
        found = {}

        def record(path):
            return found.setdefault(path, {"files": [path], "name": None, "icon": None, "comment": ""})

        for d in glob.glob(f"{HOME}/.local/share/applications/*.desktop"):
            entry = parse_desktop(d)
            for tok in entry.get("Exec", "").replace('"', " ").split():
                if tok.lower().endswith(".appimage") and os.path.exists(tok):
                    rec = record(tok)
                    rec["files"].append(d)
                    rec["name"] = entry.get("Name")
                    rec["comment"] = entry.get("Comment", "")
                    icon_name = entry.get("Icon")
                    rec["icon"] = find_icon(icon_name)
                    if icon_name and os.path.isabs(icon_name) and os.path.exists(icon_name):
                        rec["files"].append(icon_name)
                    break
        for pattern in (f"{HOME}/Applications/*", f"{HOME}/AppImages/*", f"{HOME}/.local/bin/*",
                        f"{HOME}/.local/share/AppImage/*", f"{HOME}/Downloads/*"):
            for p in glob.glob(pattern + ".AppImage") + glob.glob(pattern + ".appimage"):
                if os.path.isfile(p):
                    record(p)
        items = []
        for path, rec in found.items():
            try:
                st = os.stat(path)
            except OSError:
                continue
            items.append(item("appimage", path, rec["name"] or os.path.basename(path).rsplit(".", 1)[0],
                              key=f"appimage:{path}", summary=rec["comment"] or path, size=st.st_size,
                              date=st.st_mtime, icon=rec["icon"], extra={"files": rec["files"]}))
        self._cache = items
        return items

    def steps(self, items, data_paths=None):
        return [(["rm", "-f", "--", *it.extra["files"]], [it]) for it in items]

    def install_paths(self, it):
        return [it["pkg"]]

    def data_paths(self, it):
        return home_data(name_variants(it.get("name"), os.path.basename(it["pkg"])))
