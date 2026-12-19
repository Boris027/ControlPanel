# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
import base64
import glob
import os
import json
import re
import subprocess
import time
import xml.etree.ElementTree as ET
import zlib

from .base import (ENV, HOME, MAX_ICON, MAX_RESULTS, N_, PAGE, SIZES, Manager, ask, available, download, fetch_icons, file_info, item, mtime,
                   need, parse_size, query, rank, read_icon, read_text, run, update)


def _flag(installation):
    return {"user": "--user", "system": "--system"}.get(installation, f"--installation={installation}")


def _ask_rights(installation):
    """Without --noninteractive the desktop may ask for the password, which changing the system installation can need."""
    return ["--noninteractive"] if installation == "user" else []


def read_bundle(data):
    """What the beginning of a .flatpak file says: {"ref", "metadata", "repo", "title", "summary", "version", "icon"}."""
    out = {"ref": "", "metadata": {}, "repo": "", "title": "", "summary": "", "version": "", "icon": None}
    m = re.search(rb"(?:app|runtime)/[\w.-]+/\w+/[\w.-]+(?=\0)", data)
    if m:
        out["ref"] = m.group().decode()
    m = re.search(rb"\[(?:Application|Runtime)\]\n[^\0]+", data)
    if m:
        out["metadata"] = dict(re.findall(r"^([\w-]+)=(.*)$", m.group().decode("utf-8", "replace").split("\n[")[0], re.M))
    m = re.search(rb"runtime-repo\0+(https?://[^\0]+)", data)
    if m:
        out["repo"] = m.group(1).decode("utf-8", "replace")
    start = data.find(b"\x1f\x8b", data.find(b"appdata\0")) if b"appdata\0" in data else -1
    if start >= 0:
        try:
            root = ET.fromstring(zlib.decompressobj(31).decompress(data[start:], 1 << 22))
            about = root if root.tag == "component" else root.find("component")
            plain = {e.tag: e.text or "" for e in reversed(list(about)) if not e.attrib}  # no translations
            release = about.find("releases/release")
            out.update(title=plain.get("name", ""), summary=plain.get("summary", ""),
                       version=release.get("version", "") if release is not None else "")
        except (zlib.error, ET.ParseError, AttributeError, TypeError):
            pass
    for key in (b"icon-128\0", b"icon-64\0"):
        start = data.find(b"\x89PNG", data.find(key)) if key in data else -1
        end = data.find(b"IEND", start) + 8 if start >= 0 else 0
        if 8 < end and end - start <= MAX_ICON:
            out["icon"] = {"ext": "png", "data": base64.b64encode(data[start:end]).decode()}
            break
    return out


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
        # The same runtime can be installed for the user and for the whole system, and be unused in only one of them.
        installations = {}
        for line in run(["flatpak", "list", "--all", "--runtime",
                         "--columns=application,branch,installation,size,name"]).splitlines():
            cols = line.split("\t")
            if len(cols) >= 5:
                installations.setdefault(cols[2], {})[(cols[0], cols[1])] = cols
        return [it for inst, runtimes in installations.items() for it in self._unused_in(inst, runtimes)]

    @staticmethod
    def _unused_in(inst, runtimes):
        try:
            # flatpak has no dry-run: answer "no" to every prompt so nothing is removed. It knows what is pinned, and which
            # programs of the user need something that is installed for the whole system.
            p = subprocess.run(["flatpak", "uninstall", "--unused", _flag(inst)], input="n\nn\nn\n", capture_output=True,
                               text=True, env=ENV, timeout=60)
            text = p.stdout + p.stderr
        except Exception:
            text = ""
        found = dict.fromkeys(m.groups() for m in re.finditer(r"^\s*\d+\.\s+(?:\[.\]\s+)?(\S+)\s+(\S+)", text, re.M))
        out = []
        for rid, branch in found:
            if (rid, branch) not in runtimes or (rid.rpartition(".")[0], branch) in found and rid.endswith((".Locale", ".Debug")):
                continue  # translations go together with their runtime
            size, name = runtimes[(rid, branch)][3:5]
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

    cleans = True

    def clean_steps(self, items):
        installations = dict.fromkeys(i.extra["installation"] for i in items if not i.extra.get("runtime"))
        return [(["flatpak", "uninstall", "--unused", "-y", *_ask_rights(inst), _flag(inst)], False) for inst in installations]

    def steps(self, items, data_paths=None, clean=True):
        data_paths = data_paths or {}
        groups = {}
        for it in items:
            # --delete-data applies to the whole command, so programs whose data must stay get their own.
            wipe = bool(data_paths.get(it.key)) and not it.extra.get("runtime")
            groups.setdefault((it.extra["installation"], wipe), []).append(it)
        return [(["flatpak", "uninstall", "-y", *_ask_rights(inst), _flag(inst)]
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

    # -- .flatpak, .flatpakref and .flatpakrepo files
    def inspect_file(self, path, fmt, system):
        remotes = self._remotes()
        # Installing for this user needs no password, but what a program needs must come from a source of the same kind.
        for_all = any(r["installation"] == "system" for r in remotes) and not any(r["installation"] == "user" for r in remotes)
        default = "system" if for_all else "user"
        if fmt == "flatpakrepo":
            return self._inspect_repo(path, remotes)
        if fmt == "flatpakref":
            f = self._ini(path)
            kind = "runtime" if f.get("IsRuntime", "").lower() == "true" else "app"
            if not f.get("Name") or not f.get("Url"):
                return file_info(os.path.basename(path), error="damaged")
            ref = f"{kind}/{f['Name']}/{os.uname().machine}/{f.get('Branch') or 'master'}"
            info = file_info(f["Name"], title=re.sub(r" from \S+$", "", f.get("Title", "")) , summary=f.get("Comment") or f.get("Description") or "",
                             signed=bool(f.get("GPGKey")), publisher=f["Url"])
            remote = next((r["name"] for r in remotes if r["url"].rstrip("/") == f["Url"].rstrip("/")), None)
            runtime = run(["flatpak", "remote-info", "--show-runtime", remote, ref], timeout=60).strip() if remote else ""
            repo = f.get("RuntimeRepo", "")
        else:
            with open(path, "rb") as file:
                b = read_bundle(file.read(1 << 23))
            ref, runtime, repo = b["ref"], b["metadata"].get("runtime", ""), b["repo"]
            if not ref:
                return file_info(os.path.basename(path), error="damaged")
            info = file_info(ref.split("/")[1], title=b["title"], version=b["version"], summary=b["summary"], icon=b["icon"])
        _kind, app_id, arch, branch = ref.split("/")
        info["arch"] = arch
        if arch not in (run(["flatpak", "--supported-arches"]).split() or [os.uname().machine]):
            info["error"] = "arch"
            return info
        have = {}
        rows = [line.split("\t") for line in run(["flatpak", "list", "--all", "--columns=application,branch,arch,installation,version"]).splitlines()]
        for cols in rows:
            if cols[:3] == [app_id, branch, arch]:
                have[cols[3]] = (cols + [""])[4] or branch
        inst = next((i for i in (default, "user", "system") if i in have), default)
        if inst in have:
            info["installed"] = have[inst]
            info["relation"] = "same" if have[inst] == info["version"] or fmt == "flatpakref" else "other"
        info["facts"] = {"installation": inst}
        if re.fullmatch(r"[\w.-]+/\w+/[\w.-]+", runtime):
            rid, rarch, rbranch = runtime.split("/")
            if not any(c[:3] == [rid, rbranch, rarch] and c[3] in (inst, "system") for c in rows):
                found = self._offered(f"runtime/{runtime}", [r["name"] for r in remotes if r["installation"] == inst], inst)
                info["needs"] = [need(rid, "install" if found or (repo and not remotes) else "missing", rbranch)]
                if info["needs"][0]["status"] == "missing":
                    if repo and not any(repo.split("/")[2] in r["url"] for r in remotes if r["installation"] == inst):
                        info["needs"][0]["status"] = "install"  # from a source that the file names and Flatpak adds by itself
                    else:
                        info["error"] = "missing"
        return info

    @staticmethod
    def _offered(ref, remotes, inst):
        """Does a source have it? If one can't be asked, the installation may still succeed, so that counts as yes."""
        answers = [ask(["flatpak", "remote-info", _flag(inst), remote, ref], timeout=60) for remote in remotes]
        return any(code == 0 or "No such ref" not in text for code, text in answers)

    @staticmethod
    def _ini(path):
        return {k: v.strip() for k, v in re.findall(r"^(\w+)=(.*)$", read_text(path), re.M)}

    def _inspect_repo(self, path, remotes):
        f = self._ini(path)
        url = f.get("Url", "")
        name = re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.basename(path).rsplit(".", 1)[0]).strip("-_")
        if not re.match(r"(https?|oci\+https)://", url) or not name:
            return file_info(os.path.basename(path), error="damaged")
        known = any(r["url"].rstrip("/") == url.rstrip("/") for r in remotes)
        if not known and any(r["name"] == name for r in remotes):
            name += "-2"
        return file_info(name, title=f.get("Title") or name, summary=f.get("Comment") or f.get("Description") or "", publisher=url,
                         signed=bool(f.get("GPGKey")), relation="same" if known else "new", facts={"repo": True})

    def file_steps(self, path, info, system):
        if info["facts"].get("repo"):
            return [(["flatpak", "remote-add", "--user", "--if-not-exists", "--from", info["name"], path], False)]
        inst = info["facts"]["installation"]
        return [(["flatpak", "install", "-y", _flag(inst), "--reinstall" if info["relation"] == "same" else "--or-update",
                  "--from" if path.lower().endswith(".flatpakref") else "--bundle", path], False)]

    def run_commands(self, it):
        return [] if it["extra"].get("runtime") else [f"flatpak run {it['pkg']}"]

    @staticmethod
    def _root(it):
        return f"{HOME}/.local/share/flatpak" if it.get("extra", {}).get("installation", "user") == "user" else "/var/lib/flatpak"

    def launchers(self, it):
        folder = f"{self._root(it)}/exports/share/applications"
        return [f"{folder}/{it['pkg']}.desktop", *sorted(glob.glob(f"{folder}/{glob.escape(it['pkg'])}.*.desktop"))]

    def install_paths(self, it):
        extra, root = it.get("extra", {}), self._root(it)
        if extra.get("runtime"):
            return [f"{root}/runtime/{it['pkg'].split('//')[0]}"]
        return [f"{root}/app/{it['pkg']}"]

    def can_reset(self, e):
        return not e.extra.get("runtime") and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", e.pkg) is not None

    def data_paths(self, it):
        return [] if it.get("extra", {}).get("runtime") else [f"{HOME}/.var/app/{it['pkg']}"]
