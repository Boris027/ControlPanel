import os
import re
import subprocess

from .base import (ENV, HOME, SIZES, Manager, item, mtime, parse_size, query, read_icon, run, update)


def _flag(installation):
    return {"user": "--user", "system": "--system"}.get(installation, f"--installation={installation}")


class Flatpak(Manager):
    id = "flatpak"
    label = "Flatpak"
    icon = "cp-store-symbolic"
    requires = ("flatpak",)

    def scan(self, system):
        out = run(["flatpak", "list", "--app",
                   "--columns=application,name,version,branch,origin,installation,size,description"])
        items = []
        for line in out.splitlines():
            cols = line.split("\t")
            if len(cols) < 7:
                continue
            app_id, name, version, branch, origin, inst, size = cols[:7]
            root = f"{HOME}/.local/share/flatpak" if inst == "user" else "/var/lib/flatpak"
            icon = None
            for size_dir in SIZES:
                for ext in ("svg", "png"):
                    p = f"{root}/exports/share/icons/hicolor/{size_dir}/apps/{app_id}.{ext}"
                    if os.path.exists(p):
                        icon = read_icon(p)
                        if icon:
                            break
                if icon:
                    break
            items.append(item("flatpak", app_id, name or app_id, key=f"flatpak:{inst}:{app_id}",
                              summary=cols[7] if len(cols) > 7 else "", version=version or branch,
                              size=parse_size(size), date=mtime(f"{root}/app/{app_id}"), icon=icon,
                              extra={"installation": inst, "origin": origin, "branch": branch}))
        return items

    def scan_unused(self, items, system):
        out = []
        runtimes = {}
        for line in run(["flatpak", "list", "--runtime",
                         "--columns=application,branch,installation,size,name"]).splitlines():
            cols = line.split("\t")
            if len(cols) >= 5:
                runtimes[(cols[0], cols[1])] = cols
        try:
            # flatpak has no dry-run: answer "no" to every prompt so nothing is removed.
            p = subprocess.run(["flatpak", "uninstall", "--unused"], input="n\nn\nn\n", capture_output=True,
                               text=True, env=ENV, timeout=60)
            text = p.stdout + p.stderr
        except Exception:
            text = ""
        seen = set()
        for line in text.splitlines():
            m = re.match(r"\s*\d+\.\s+(?:\[.\]\s+)?(\S+)\s+(\S+)", line)
            if m and m.groups() in runtimes and m.groups() not in seen:
                seen.add(m.groups())
                rid, branch = m.groups()
                _, _, inst, size, name = runtimes[(rid, branch)][:5]
                out.append(item("flatpak", f"{rid}//{branch}", name or rid, key=f"unused:flatpak:{inst}:{rid}//{branch}",
                                summary=rid, version=branch, size=parse_size(size), kind="unused",
                                extra={"installation": inst, "origin": "", "branch": branch, "runtime": True}))
        return out

    updates = True
    update_cmd = ("flatpak", "update", "-y", "--noninteractive")

    def check_updates(self, system, fresh):
        out = []
        for inst in sorted(set(run(["flatpak", "list", "--columns=installation"]).split())):
            for line in query(["flatpak", "remote-ls", "--updates", _flag(inst),
                               "--columns=application,name,version,branch,download-size"]).splitlines():
                cols = line.split("\t")
                if len(cols) >= 5:
                    app_id, name, version, branch, size = cols[:5]
                    it = update("flatpak", app_id, name or app_id, version or branch, size=parse_size(size),
                                extra={"installation": inst, "ref": f"{app_id}//{branch}"})
                    out.append(dict(it, key=f"update:flatpak:{inst}:{app_id}//{branch}"))
        return out

    def update_steps(self, items, everything, system):
        groups = {}
        for it in items:
            groups.setdefault(it.extra["installation"], []).append(it)
        return [(list(self.update_cmd) + [_flag(inst)] + ([] if everything else [i.extra["ref"] for i in group]), group)
                for inst, group in groups.items()]

    def steps(self, items, data_paths=None):
        data_paths = data_paths or {}
        groups = {}
        for it in items:
            # --delete-data applies to the whole command, so programs whose data must stay get their own.
            wipe = bool(data_paths.get(it.key)) and not it.extra.get("runtime")
            groups.setdefault((it.extra["installation"], wipe), []).append(it)
        return [(["flatpak", "uninstall", "-y", "--noninteractive", _flag(inst)]
                 + (["--delete-data"] if wipe else []) + self.names(group), group)
                for (inst, wipe), group in groups.items()]

    def can_install(self, e):
        return all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", str(v)) for v in
                   (e.pkg, e.extra.get("installation") or "user", e.extra.get("origin") or "flathub"))

    def install_steps(self, entries, system):
        groups = {}
        for e in entries:
            key = (e.extra.get("installation") or "user", e.extra.get("origin") or "flathub")
            groups.setdefault(key, []).append(e)
        return [(["flatpak", "install", "-y", "--noninteractive", "--or-update", _flag(inst), origin],
                 self.names(group), group) for (inst, origin), group in groups.items()]

    def install_paths(self, it):
        extra = it.get("extra", {})
        root = f"{HOME}/.local/share/flatpak" if extra.get("installation", "user") == "user" else "/var/lib/flatpak"
        if extra.get("runtime"):
            return [f"{root}/runtime/{it['pkg'].split('//')[0]}"]
        return [f"{root}/app/{it['pkg']}"]

    def data_paths(self, it):
        return [] if it.get("extra", {}).get("runtime") else [f"{HOME}/.var/app/{it['pkg']}"]
