import os
import json
import re
import subprocess
import time

from .base import (ENV, HOME, MAX_RESULTS, N_, PAGE, SIZES, Manager, available, download, fetch_icons, item, mtime, parse_size, query, rank, read_icon, run, update)


def _flag(installation):
    return {"user": "--user", "system": "--system"}.get(installation, f"--installation={installation}")


_REMOTE_FLAGS = {"disabled", "oci", "no-enumerate", "no-gpg-verify", "filtered"}


class Flatpak(Manager):
    id = "flatpak"
    label = "Flatpak"
    icon = "cp-store-symbolic"
    requires = ("flatpak",)

    def scan(self, system):
        system["flathub"] = "dl.flathub.org" in run(["flatpak", "remotes", "--columns=url"])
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

    def can_search(self, system):
        return True

    def search(self, words, system):
        remotes = {}  # {remote: "system" | "user"}; a remote set up for both is used for the whole system
        for r in self._remotes():
            if r["installation"] in ("system", "user") and remotes.get(r["name"]) != "system":
                remotes[r["name"]] = r["installation"]
        found = {}
        for inst in sorted(set(remotes.values())):  # "system" first
            root = f"{HOME}/.local/share/flatpak" if inst == "user" else "/var/lib/flatpak"
            stamps = [mtime(f"{root}/appstream/{r}/{os.uname().machine}/.timestamp") for r, i in remotes.items() if i == inst]
            stamps = [s for s in stamps if s]  # not every remote has them
            if min(stamps, default=0) < time.time() - 7 * 86400:  # names, descriptions and icons
                run(["flatpak", "update", "--appstream", _flag(inst)], timeout=180)
            for line in query(["flatpak", "remote-ls", "--app", _flag(inst), "--columns="
                               "application,name,description,version,branch,download-size,origin,options"]).splitlines():
                cols = line.split("\t")
                if len(cols) < 7 or remotes.get(cols[6]) != inst or "eol" in "".join(cols[7:]) or cols[0].endswith(".BaseApp"):
                    continue
                app_id, name, summary, version, branch, size, origin = cols[:7]
                score = rank(words, summary, name or app_id, app_id, app_id.split(".")[-1])
                if score is not None:  # one program can come from several sources, or as a test version
                    key = (app_id, origin, branch)
                    found[key] = (int(score), branch != "stable", origin != "flathub", len(name), key, available(
                        "flatpak", app_id, name or app_id, summary=summary, version=version or branch, size=parse_size(size),
                        icon=f"{root}/appstream/{origin}/{os.uname().machine}/active/icons/%s/{app_id}",
                        extra={"installation": inst, "origin": origin, "branch": branch}))
        best = [dict(f[5], key="available:flatpak:" + ":".join(f[4]))
                for f in sorted(found.values(), key=lambda f: f[:5])[:MAX_RESULTS]]
        for it in best:
            it["icon"] = self._local_icon(it["icon"])
        return best

    @staticmethod
    def _local_icon(pattern):
        paths = (f"{pattern % size}{name}.png" for size in ("64x64", "128x128") for name in ("", ".desktop"))
        return next(filter(None, map(read_icon, paths)), None)

    def _remotes(self):
        return self.parse_remotes(query(["flatpak", "remotes", "--columns=name,title,url,options,filter"]))

    # -- the catalogue of Flathub
    sections = (("popular", N_("Most installed")), ("trending", N_("Trending")), ("recently-added", N_("New")),
                ("recently-updated", N_("Recently updated")))
    categories = {c: c for c in ("audiovideo", "development", "education", "game", "graphics", "healthfitness", "network",
                                 "office", "science", "system", "utility")}

    def can_browse(self, system):
        return bool(system.get("flathub"))

    def browse(self, section, page, system):
        remotes = [r for r in self._remotes() if "dl.flathub.org/repo" in r["url"]]
        if not remotes:
            raise RuntimeError("Flathub isn't set up.")
        remote = next((r for r in remotes if r["installation"] == "system"), remotes[0])
        data = json.loads(download(f"https://flathub.org/api/v2/collection/{section}?page={int(page)}&per_page={PAGE}"))
        allowed = None
        if remote["filtered"]:  # Fedora only offers a part of it
            allowed = set(query(["flatpak", "remote-ls", "--app", _flag(remote["installation"]), "--columns=application",
                                 remote["name"]]).split())
        root = f"{HOME}/.local/share/flatpak" if remote["installation"] == "user" else "/var/lib/flatpak"
        machine = os.uname().machine
        out, icons = [], {}
        for p in data.get("hits", []):
            app_id = p["app_id"]
            if (p.get("arches") and machine not in p["arches"]) or (allowed is not None and app_id not in allowed):
                continue
            it = available("flatpak", app_id, p.get("name") or app_id, summary=p.get("summary") or "",
                           icon=self._local_icon(f"{root}/appstream/{remote['name']}/{machine}/active/icons/%s/{app_id}"),
                           extra={"installation": remote["installation"], "origin": remote["name"], "branch": "stable",
                                  "installs": p.get("installs_last_month") or 0, "publisher": p.get("developer_name") or "",
                                  "verified": bool(p.get("verification_verified"))})
            icons[app_id] = p.get("icon")
            out.append(dict(it, key=f"available:flatpak:{app_id}:{remote['name']}:stable"))
        fetch_icons(out, icons)
        return out, int(data.get("totalPages") or 0)

    def can_get(self, e):
        return self.can_install(e) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", e.extra.get("branch", "")) is not None

    def get_steps(self, e, system):
        # Without --noninteractive, so that the desktop may ask for a password where that is necessary.
        return [(["flatpak", "install", "-y", _flag(e.extra["installation"]), e.extra["origin"]],
                 [f"{e.pkg}//{e.extra['branch']}"], [e])]

    @staticmethod
    def parse_remotes(text):
        """Output of "flatpak remotes --columns=name,title,url,options,filter"."""
        out = []
        for line in text.splitlines():
            cols = line.split("\t") + [""] * 4
            name, title, url, options, filtered = ["" if c == "-" else c for c in cols[:5]]
            if name:
                inst = next((o for o in options.split(",") if o in ("system", "user")), None) or next(
                    (o for o in options.split(",") if o and o not in _REMOTE_FLAGS), "system")
                out.append({"name": name, "title": title, "url": url, "installation": inst, "filtered": bool(filtered),
                            "unsigned": "no-gpg-verify" in options.split(",")})
        return out

    @staticmethod
    def remove_remote_argv(name, installation):
        return ["flatpak", "remote-delete", _flag(installation), "--", name]

    def install_paths(self, it):
        extra = it.get("extra", {})
        root = f"{HOME}/.local/share/flatpak" if extra.get("installation", "user") == "user" else "/var/lib/flatpak"
        if extra.get("runtime"):
            return [f"{root}/runtime/{it['pkg'].split('//')[0]}"]
        return [f"{root}/app/{it['pkg']}"]

    def can_reset(self, e):
        return not e.extra.get("runtime") and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", e.pkg) is not None

    def data_paths(self, it):
        return [] if it.get("extra", {}).get("runtime") else [f"{HOME}/.var/app/{it['pkg']}"]
