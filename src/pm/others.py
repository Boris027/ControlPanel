# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Alpine apk, Void xbps, Gentoo Portage, Solus eopkg and Slackware pkgtools."""
import glob
import os
import re
import tarfile
import xml.etree.ElementTree as ET
import zipfile

from .base import (APP_NEEDS, OUTDATED, Manager, N_, apply_launchers, ask, available, best_matches, desktop_apps, diagnose, file_info, item, mark_unused, mtime,
                   need, query, read_text, run, to_int, update, which)


# ------------------------------------------------------------------------- apk
APK_DB = "/lib/apk/db/installed"


class Apk(Manager):
    id = "apk"
    label = "APK"
    system = True
    app_detect = True
    root = True
    preview_supported = True
    remove_cmd = ("apk", "del")
    install_cmd = ("apk", "add")

    def refused(self, output):
        return "packages are not removed" in output

    def can_search(self, system):
        return True

    def search(self, words, system):
        rows = re.findall(r"^(\S+)-(\d\S*-r\d+) - (.*)$", query(["apk", "search", "-v"]), re.M)
        return [available("apk", name, name, summary=summary, version=version)
                for name, summary, version in best_matches(words, ((n, s, v) for n, v, s in rows))]

    def get_steps(self, e, system):
        return [(["apk", "add", "--update-cache"], [e.pkg], [e])]

    def detect(self, system):
        return bool(which("apk")) and os.path.exists(APK_DB)

    def _records(self):
        for block in read_text(APK_DB).split("\n\n"):
            rec = {"files": []}
            cur = ""
            for line in block.splitlines():
                if len(line) < 2 or line[1] != ":":
                    continue
                k, v = line[0], line[2:]
                if k == "F":
                    cur = v
                elif k == "R":
                    rec["files"].append(f"/{cur}/{v}")
                else:
                    rec[k] = v
            if rec.get("P"):
                yield rec

    def scan(self, system):
        keep = {"alpine-base", "apk-tools", "busybox", "musl", "alpine-baselayout", "alpine-baselayout-data",
                "alpine-keys", "openrc", "musl-utils", "ssl_client", "scanelf", "busybox-openrc"} | APP_NEEDS
        recs = list(self._records())
        apps = desktop_apps(sorted({f for r in recs for f in r["files"]
                                    if f.startswith("/usr/share/applications/") and f.endswith(".desktop")}))
        items = []
        for r in recs:
            entry = next((apps[f] for f in r["files"] if f in apps), None)
            it = item("apk", r["P"], r["P"], summary=r.get("T", ""), version=r.get("V", ""),
                      size=r.get("I"), date=r.get("t"), protected=r["P"] in keep)
            items.append(apply_launchers(it, entry))
        return items

    updates = updates_os = True
    refresh_cmd = ("apk", "update")
    update_all_cmd = ("apk", "upgrade")

    def check_updates(self, system, fresh):
        return [update("apk", m.group(1), m.group(1), m.group(2), m.group(3)) for m in re.finditer(
            r"^(\S+)-(\S+-r\d+) .*\[upgradable from: \S+?-(\d\S*-r\d+)\]", query(["apk", "list", "--upgradable"]), re.M)]

    def preview_argv(self, items, clean=True):
        return ["apk", "del", "--simulate"] + self.names(items)

    def parse_preview(self, text):
        return [(m.group(1), "dependent") for m in re.finditer(r"(?:Purging|Removing) (\S+) \(", text)]

    def file_list(self, it):
        return next((r["files"] for r in self._records() if r["P"] == it["pkg"]), [])

    def inspect_file(self, path, fmt, system):
        f, problem = {}, ""
        try:
            with tarfile.open(path, "r:gz", ignore_zeros=True) as tar:  # several archives, one after the other
                for n, member in enumerate(tar):
                    if member.name == ".PKGINFO":
                        f = dict(re.findall(r"^(\w+) = (.*)$", tar.extractfile(member).read(1 << 20).decode("utf-8", "replace"), re.M))
                    if f or n > 20:
                        break
        except (OSError, EOFError, tarfile.TarError) as exc:
            problem = str(exc)
        if not f.get("pkgname"):
            return file_info(os.path.basename(path), error="damaged", detail=problem)
        name, version = f["pkgname"], f.get("pkgver", "")
        have = next((r.get("V", "") for r in self._records() if r["P"] == name), "")
        info = file_info(name, version=version, summary=f.get("pkgdesc", ""), arch=f.get("arch", ""), size=f.get("size"),
                         license=f.get("license", ""), installed=have)
        if have:
            order = run(["apk", "version", "-t", version, have]).strip()
            info["relation"] = {"=": "same", "<": "older"}.get(order, "newer")
        code, text = ask(["apk", "add", "--simulate", "--allow-untrusted", path])
        if code:
            info["detail"] = text
            info["error"], info["needs"] = diagnose(text)
        for verb, pkg, new in re.findall(r"^\(\d+/\d+\) (\w+) (\S+) \((?:\S+ -> )?([^)]+)\)", text, re.M):
            if pkg != name:
                info["needs"].append(need(pkg, {"Installing": "install", "Purging": "remove", "Downgrading": "downgrade"}.get(
                    verb, "upgrade"), new))
        return info

    def file_steps(self, path, info, system):
        return [(["apk", "add", "--allow-untrusted", path], True)]


# ------------------------------------------------------------------------ xbps
class Xbps(Manager):
    id = "xbps"
    label = "XBPS"
    system = True
    app_detect = True
    root = True
    cleans = True
    install_cmd = ("xbps-install", "-Sy")

    def detect(self, system):
        return bool(which("xbps-query"))

    def can_search(self, system):
        return True

    def search(self, words, system):
        # "[-] name-version   summary"; -M: with fresh package lists, kept in memory only
        rows = re.findall(r"^\[.\] (\S+)-([^-\s]+) +(.*)$", query(["xbps-query", "-MRs", ""]), re.M)
        return [available("xbps", name, name, summary=summary, version=version)
                for name, summary, version in best_matches(words, ((n, s, v) for n, v, s in rows))]

    def install_hint(self, output):
        return OUTDATED if re.search(r"unresolvable shlib|unresolved shlib|xbps-install -Su|must be updated", output) else ""

    def scan(self, system):
        keep = {"base-system", "xbps", "glibc", "musl", "runit-void", "bash", "coreutils", "dracut", "linux",
                "linux-base", "eudev", "shadow", "util-linux", "polkit", "base-files", "void-repo-nonfree"} | APP_NEEDS
        keep.add("linux" + ".".join(os.uname().release.split(".")[:2]))  # the running kernel, e.g. linux6.12
        # One query for all launchers; prints "<pkg>-<version>: /usr/share/applications/x.desktop (regular file)".
        owners = {}
        for line in run(["xbps-query", "-o", "/usr/share/applications/*.desktop"]).splitlines():
            m = re.match(r"(\S+)-[^-\s]+: (/\S+\.desktop)", line)
            if m:
                owners.setdefault(m.group(1), []).append(m.group(2))
        items = []
        for line in run(["xbps-query", "-l"]).splitlines():
            m = re.match(r"ii\s+(\S+)-([^-\s]+)\s+(.*)$", line)
            if m:
                name, ver, summary = m.groups()
                entry = next(iter(desktop_apps(owners.get(name, [])).values()), None)
                items.append(apply_launchers(item("xbps", name, name, summary=summary, version=ver,
                                                  protected=name in keep), entry))
        return items

    updates = updates_os = True
    # xbps refuses to update anything until it is up to date itself.
    update_all_cmd = ("sh", "-c", "xbps-install -Syu xbps && xbps-install -Syu")

    def check_updates(self, system, fresh):
        out = []
        # -M: fetch the package lists into memory only. Columns: name-version action arch repository size download.
        for line in query(["xbps-install", "-Mnu"]).splitlines():
            cols = line.split()
            if len(cols) >= 5 and cols[1] == "update":
                name, version = cols[0].rsplit("-", 1)
                out.append(update("xbps", name, name, version, size=to_int(cols[5]) if len(cols) > 5 else 0))
        return out

    def scan_unused(self, items, system):
        by_name = {i["pkg"]: i for i in items if i["source"] == "xbps"}
        out = []
        for line in run(["xbps-query", "-O"]).splitlines():
            m = re.match(r"(\S+)-[^-\s]+$", line.strip())
            it = m and by_name.get(m.group(1))
            if it and not it["protected"]:
                out.append(mark_unused(it))
        return out

    def steps(self, items, data_paths=None, clean=True):
        return [(["xbps-remove", "-y", *(["-R"] if clean else [])] + self.names(items), items)]

    def file_list(self, it):
        return [f.split(" ->")[0].strip() for f in run(["xbps-query", "-f", it["pkg"]], timeout=30).splitlines()]

    # xbps only installs from repositories, so a temporary one is made for the file.
    _INSTALL = ('d=$(mktemp -d) || exit 1; trap \'rm -rf "$d"\' EXIT; cp -- "$1" "$d/" && xbps-rindex -a "$d"/*.xbps >/dev/null && '
                'shift && xbps-install --repository="$d" "$@"')

    def inspect_file(self, path, fmt, system):
        m = re.match(r"(.+)-([^-]+_\d+)\.([^.]+)\.xbps$", os.path.basename(path))
        if not m:
            return file_info(os.path.basename(path), error="name")
        name, version, arch = m.groups()
        have = re.match(r".+-([^-]+)$", run(["xbps-query", "-p", "pkgver", name]).strip())
        info = file_info(name, version=version, arch=arch, installed=have.group(1) if have else "")
        if have:
            info["relation"] = {0: "same", 255: "older"}.get(ask(["xbps-uhelper", "cmpver", version, have.group(1)])[0], "newer")
        if arch.split("-")[0] not in ("noarch", os.uname().machine):
            info["error"] = "arch"
            return info
        code, text = ask(["sh", "-c", self._INSTALL, "sh", path, "-n", *(["-f"] if have else []), name])
        if code:
            info["detail"] = text
            info["error"], info["needs"] = diagnose(text)
        for pkgver, action in re.findall(r"^(\S+) (install|update|remove) ", text, re.M):
            pkg, _sep, new = pkgver.rpartition("-")
            if pkg != name:
                info["needs"].append(need(pkg, "upgrade" if action == "update" else action, new))
        return info

    def file_steps(self, path, info, system):
        return [(["sh", "-c", self._INSTALL, "sh", path, "-y", *(["-f"] if info["installed"] else []), info["name"]], True)]


# --------------------------------------------------------------------- portage
VDB = "/var/db/pkg"
_VER = re.compile(r"^(.+?)-(\d+(?:\.\d+)*[a-z]?(?:_(?:alpha|beta|pre|rc|p)\d*)*(?:-r\d+)?)$")


def _version_key(version):
    """Sorts Gentoo versions: 1.9 < 1.10_rc1 < 1.10 < 1.10-r1."""
    out = []
    for part in re.findall(r"\d+|_alpha|_beta|_pre|_rc|[a-z]+|_p", version):
        out.append((2, int(part)) if part.isdigit() else
                   (-1, ["_alpha", "_beta", "_pre", "_rc"].index(part)) if part in ("_alpha", "_beta", "_pre", "_rc") else (1, 0))
    return out + [(0, 0)]


class Portage(Manager):
    id = "portage"
    label = "Portage"
    system = True
    app_detect = True
    root = True
    note = N_("Portage only removes a package that no other installed package needs.")
    remove_cmd = ("emerge", "--ask=n", "--depclean")
    install_cmd = ("emerge", "--ask=n", "--noreplace")
    name_re = r"[a-z0-9][a-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_+-]*[A-Za-z0-9_+]"

    def refused(self, output):
        return "No packages selected for removal" in output

    def can_search(self, system):
        return True

    @staticmethod
    def _repositories():
        return glob.glob("/var/db/repos/*/metadata/md5-cache") + glob.glob("/usr/portage/metadata/md5-cache")

    def search(self, words, system):
        accepted = set(run(["portageq", "envvar", "ACCEPT_KEYWORDS"]).split())
        newest = {}
        for cache in self._repositories():
            for path in glob.iglob(f"{cache}/*-*/*") if accepted else ():
                m = _VER.match(os.path.basename(path))
                if not m:
                    continue
                text = read_text(path)
                offered = re.search(r"^KEYWORDS=(.*)$", text, re.M)
                offered = set(offered.group(1).split()) if offered else set()
                # only versions released for this architecture (and "testing" ones only if the user accepts those)
                if not ("**" in accepted or offered & accepted):
                    continue
                atom, key = f"{os.path.basename(os.path.dirname(path))}/{m.group(1)}", _version_key(m.group(2))
                if atom not in newest or key > newest[atom][0]:
                    desc = re.search(r"^DESCRIPTION=(.*)$", text, re.M)
                    newest[atom] = (key, m.group(2), desc.group(1) if desc else "")
        if not newest:
            raise RuntimeError("No package lists found. Run: sudo emerge --sync")
        by_name = {}  # the same name can exist in several categories
        for atom, (_key, version, desc) in newest.items():
            by_name.setdefault(atom.split("/")[1], []).append((atom, desc, version))
        rows = best_matches(words, ((name, " ".join(a[1] for a in atoms)) for name, atoms in by_name.items()))
        return [available("portage", atom, name, summary=desc, version=version)
                for name, _desc in rows for atom, desc, version in by_name[name]]

    get_note = N_("Portage builds many packages from source, so this can take hours.")
    updates = updates_os = True
    refresh_cmd = ("emerge", "--sync", "--quiet")
    update_all_cmd = ("emerge", "--ask=n", "--update", "--deep", "--newuse", "@world")
    update_note = get_note

    def check_updates(self, system, fresh):
        text = query(["emerge", "--pretend", "--update", "--deep", "--newuse", "--color=n", "@world"], timeout=1200)
        out = []
        for m in re.finditer(r"^\[(?:ebuild|binary)[^\]]*U[^\]]*\] (\S+?)(?::\S*)? +\[([^\]:]+)", text, re.M):
            atom = _VER.match(m.group(1))
            if atom:
                out.append(update("portage", atom.group(1), atom.group(1), atom.group(2), m.group(2)))
        return out

    def detect(self, system):
        return bool(which("emerge")) and os.path.isdir(VDB)

    def scan(self, system):
        keep = {"sys-apps/portage", "sys-libs/glibc", "sys-apps/baselayout", "sys-devel/gcc", "app-shells/bash",
                "sys-apps/coreutils", "sys-apps/util-linux", "sys-apps/sandbox", "sys-apps/systemd",
                "sys-apps/openrc", "sys-devel/binutils", "dev-lang/python"} | APP_NEEDS
        items = []
        for d in glob.glob(f"{VDB}/*/*"):
            cat = os.path.basename(os.path.dirname(d))
            pf = os.path.basename(d)
            m = _VER.match(pf)
            name, ver = m.groups() if m else (pf, "")
            atom = f"{cat}/{name}"
            contents = read_text(f"{d}/CONTENTS")
            paths = re.findall(r"^obj (/usr/share/applications/[^/ ]+\.desktop) ", contents, re.M)
            entry = next(iter(desktop_apps(paths).values()), None)
            it = item("portage", atom, name, summary=read_text(f"{d}/DESCRIPTION").strip(), version=ver,
                      size=read_text(f"{d}/SIZE").strip(), date=mtime(d), protected=atom in keep,
                      extra={"category": cat, "dir": d}, key=f"portage:{cat}/{pf}")  # slots: several versions
            items.append(apply_launchers(it, entry))
        return items

    def file_list(self, it):
        return re.findall(r"^(?:obj|sym) (\S+)", read_text(f"{it['extra']['dir']}/CONTENTS"), re.M)


# ----------------------------------------------------------------------- eopkg
EOPKG = "/var/lib/eopkg/package"


class Eopkg(Manager):
    id = "eopkg"
    label = "eopkg"
    system = True
    app_detect = True
    root = True
    note = N_("Packages that depend on the removed ones are removed too.")
    remove_cmd = ("eopkg", "remove", "-y")
    install_cmd = ("eopkg", "install", "-y")

    def detect(self, system):
        return bool(which("eopkg")) and os.path.isdir(EOPKG)

    def can_search(self, system):
        return True

    def search(self, words, system):
        rows = re.findall(r"^(\S+) +- (.*)$", query(["eopkg", "list-available", "--no-color"]), re.M)
        return [available("eopkg", name, name, summary=summary.strip()) for name, summary in best_matches(words, rows)]

    def scan(self, system):
        summaries = {}
        for line in run(["eopkg", "list-installed"]).splitlines():
            if " - " in line:
                n, s = line.split(" - ", 1)
                summaries[n.strip()] = s.strip()
        keep = {"eopkg", "baselayout", "glibc", "systemd", "bash", "coreutils", "sudo", "polkit", "util-linux",
                "linux-current", "linux-lts"} | APP_NEEDS
        items = []
        for d in os.listdir(EOPKG) if os.path.isdir(EOPKG) else []:
            parts = d.rsplit("-", 2)
            if len(parts) != 3:
                continue
            name, ver, rel = parts
            files = read_text(f"{EOPKG}/{d}/files.xml")
            paths = re.findall(r"<Path>(usr/share/applications/[^/<]+\.desktop)</Path>", files)
            entry = next(iter(desktop_apps(["/" + p for p in paths]).values()), None)
            it = item("eopkg", name, name, summary=summaries.get(name, ""), version=f"{ver}-{rel}",
                      date=mtime(f"{EOPKG}/{d}"), protected=name in keep, extra={"dir": d})
            items.append(apply_launchers(it, entry))
        return items

    updates = updates_os = True
    refresh_cmd = ("eopkg", "update-repo")
    update_all_cmd = ("eopkg", "upgrade", "-y")

    def check_updates(self, system, fresh):
        return [update("eopkg", m.group(1), m.group(1), "", summary=m.group(2)) for m in
                re.finditer(r"^(\S+) +- (.*)$", query(["eopkg", "list-upgrades", "--no-color"]), re.M)]

    def file_list(self, it):
        return ["/" + p for p in re.findall(r"<Path>([^<]+)</Path>", read_text(f"{EOPKG}/{it['extra']['dir']}/files.xml"))]

    def inspect_file(self, path, fmt, system):
        try:
            with zipfile.ZipFile(path) as z:
                package = ET.fromstring(z.read("metadata.xml")).find("Package")
            name, update_ = package.findtext("Name"), package.find("History/Update")
        except (OSError, KeyError, AttributeError, ET.ParseError, zipfile.BadZipFile) as exc:
            return file_info(os.path.basename(path), error="damaged", detail=str(exc))
        version = f"{update_.findtext('Version')}-{update_.get('release')}" if update_ is not None else ""
        folders = {p[0]: "-".join(p[1:]) for p in (d.rsplit("-", 2) for d in os.listdir(EOPKG)) if len(p) == 3}
        wanted = [d.text for d in package.findall("RuntimeDependencies/Dependency") if d.text]
        missing = [w for w in wanted if w not in folders]
        offered = {line.split(" - ")[0].strip() for line in run(["eopkg", "list-available", "--no-color"]).splitlines()} if missing else set()
        info = file_info(name, version=version, summary=package.findtext("Summary") or "", arch=package.findtext("Architecture") or "",
                         size=package.findtext("InstalledSize"), license=package.findtext("License") or "", installed=folders.get(name, ""),
                         needs=[need(w, "install" if w in offered else "missing") for w in missing])
        info["relation"] = "new" if name not in folders else "same" if folders[name] == version else "newer"
        if any(n["status"] == "missing" for n in info["needs"]):
            info["error"] = "missing"
        return info

    def file_steps(self, path, info, system):
        return [(["eopkg", "install", "-y", *(["--reinstall"] if info["relation"] == "same" else []), path], True)]


# ------------------------------------------------------------------- slackware
SLACK = "/var/log/packages"
SLACKPKG = "/var/lib/slackpkg/pkglist"  # exists after the first "slackpkg update"


class Slackware(Manager):
    id = "slackware"
    label = "Slackware"
    system = True
    app_detect = True
    root = True
    cat_title = N_("Slackware packages")
    remove_cmd = ("removepkg",)

    get_note = N_("Slackware doesn’t install the other packages this one may need.")

    def detect(self, system):
        return bool(which("removepkg")) and os.path.isdir(SLACK)

    def can_search(self, system):
        return bool(system.get("slackpkg"))

    def search(self, words, system):
        about = {name: text for name, text in re.findall(  # "nano: nano (Pico editor clone)"
            r"^PACKAGE DESCRIPTION:\s*\n([^:\s]+): (.*)$", read_text(os.path.dirname(SLACKPKG) + "/PACKAGES.TXT"), re.M)}
        rows = []
        for line in read_text(SLACKPKG).splitlines():  # repository name version arch build full-name folder type
            cols = line.split()
            if len(cols) >= 6:
                rows.append((cols[1], about.get(cols[1], ""), cols[2], cols[4], cols[0], cols[5]))
        rows.sort(key=lambda r: r[4] != "patches")  # security fixes replace the original package
        return [available("slackware", full, name, summary=summary, version=f"{version}-{build}",
                          extra={"package": name, "repository": repo})
                for name, summary, version, build, repo, full in best_matches(words, rows)]

    def can_get(self, e):
        return re.fullmatch(self.name_re, e.pkg) is not None

    def get_steps(self, e, system):  # the full name: slackpkg would also install packages with similar names
        return [(["slackpkg", "-batch=on", "-default_answer=y", "install"], [e.pkg], [e])]

    def scan(self, system):
        system["slackpkg"] = bool(which("slackpkg")) and os.path.exists(SLACKPKG)
        keep = {"aaa_base", "aaa_libraries", "aaa_glibc-solibs", "aaa_terminfo", "glibc-solibs", "glibc", "pkgtools",
                "bash", "coreutils", "etc", "sysvinit", "sysvinit-scripts", "kernel-generic", "kernel-huge",
                "shadow", "util-linux", "elogind", "polkit", "slackpkg"} | APP_NEEDS
        items = []
        for path in glob.glob(f"{SLACK}/*"):
            full = os.path.basename(path)
            parts = full.rsplit("-", 3)
            if len(parts) != 4:
                continue
            name, ver, arch, build = parts
            text = read_text(path)
            size = re.search(r"UNCOMPRESSED PACKAGE SIZE:\s*([\d.]+)\s*([KMG])", text)
            nbytes = int(float(size.group(1)) * {"K": 1024, "M": 1024**2, "G": 1024**3}[size.group(2)]) if size else 0
            desc = re.search(rf"^{re.escape(name)}: (.+)$", text, re.M)
            files = re.findall(r"^(usr/share/applications/[^/\s]+\.desktop)$", text, re.M)
            entry = next(iter(desktop_apps(["/" + f for f in files]).values()), None)
            it = item("slackware", full, name, summary=desc.group(1) if desc else "", version=f"{ver}-{build}",
                      size=nbytes, date=mtime(path), protected=name in keep, extra={"package": name})
            items.append(apply_launchers(it, entry))
        return items

    def file_list(self, it):
        text = read_text(f"{SLACK}/{it['pkg']}")
        return ["/" + f for f in text.split("FILE LIST:", 1)[-1].splitlines() if f and not f.endswith("/")]

    def inspect_file(self, path, fmt, system):
        parts = os.path.basename(path).rsplit(".", 1)[0].rsplit("-", 3)
        try:
            with tarfile.open(path) as tar:
                found = any(m.name in ("./", ".", "install", "install/slack-desc") for _n, m in zip(range(5000), tar))
        except (OSError, EOFError, tarfile.TarError) as exc:
            return file_info(os.path.basename(path), error="damaged", detail=str(exc))
        if len(parts) != 4 or not found:
            return file_info(os.path.basename(path), error="unknown")  # some other archive
        name, version, arch, build = parts
        have = next((os.path.basename(p) for p in glob.glob(f"{SLACK}/{glob.escape(name)}-*")
                     if os.path.basename(p).rsplit("-", 3)[0] == name), "")
        info = file_info(name, version=f"{version}-{build}", arch=arch, installed="-".join(have.rsplit("-", 3)[1::2]))
        info["relation"] = "new" if not have else "same" if have == "-".join(parts) else "newer"
        if arch not in ("noarch", "fw", os.uname().machine) and not (arch.startswith("i") and os.uname().machine == "x86_64"):
            info["error"] = "arch"
        return info

    def file_steps(self, path, info, system):
        return [(["upgradepkg", "--install-new", *(["--reinstall"] if info["relation"] == "same" else []), path], True)]
