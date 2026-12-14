"""Managers backed by the RPM database: DNF (Fedora, RHEL…), Zypper (openSUSE) and rpm-ostree (Atomic/Bazzite)."""
import glob
import json
import os
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from .base import (Manager, N_, apply_launchers, dirs_from_filelist, desktop_apps, item, mark_unused, ostree_booted, query,
                   run, read_text, update, with_arch, which)


def protected_rpms():
    names = {"dnf", "dnf5", "yum", "zypper", "libzypp", "rpm", "glibc", "bash", "systemd", "kernel-core", "sudo",
             "polkit", "flatpak", "coreutils", "filesystem", "setup", "shadow-utils", "util-linux", "python3",
             "dbus", "dbus-broker", "NetworkManager", "grub2-common", "dracut", "libgcc", "rpm-ostree", "ostree"}
    for conf in glob.glob("/etc/dnf/protected.d/*.conf") + glob.glob("/etc/yum/protected.d/*.conf"):
        names.update(l.strip() for l in read_text(conf).splitlines() if l.strip() and not l.startswith("#"))
    out = run(["rpm", "-qf", f"/lib/modules/{os.uname().release}/vmlinuz", "--qf", "%{NAME}\n"]).strip()
    if out and " " not in out:
        names.add(out)
    return names


def launcher_owners():
    """{'name.arch': desktop entry} for packages that own a menu launcher."""
    desktops = desktop_apps(sorted(glob.glob("/usr/share/applications/**/*.desktop", recursive=True)))
    paths = list(desktops)
    owners = {}

    def owners_of(chunk):
        # One rpm call per chunk; it prints one line per file, in order ("file X is not owned…" has spaces).
        lines = run(["rpm", "-qf", "--qf", "%{NAME}.%{ARCH}\n", *chunk]).splitlines()
        if len(lines) == len(chunk):
            return list(zip(chunk, lines))
        # A file owned by several packages breaks the one-line-per-file rule: ask one by one.
        return [(p, (run(["rpm", "-qf", "--qf", "%{NAME}.%{ARCH}\n", p]).splitlines() or [""])[0]) for p in chunk]

    chunks = [paths[i:i + 150] for i in range(0, len(paths), 150)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for pairs in pool.map(owners_of, chunks):
            for path, owner in pairs:
                if owner and " " not in owner.strip():
                    owners.setdefault(owner.strip(), desktops[path])
    return owners


FMT = "%{NAME}\t%{ARCH}\t%{EPOCH}:%{VERSION}-%{RELEASE}\t%{SIZE}\t%{INSTALLTIME}\t%{SUMMARY}\n"


def rpm_items(source, only=None):
    """Inventory of the RPM database. `only` limits it to a set of package names."""
    owners = launcher_owners()
    protected = protected_rpms()
    items = []
    cmd = ["rpm", "-qa", "--qf", FMT] if not only else ["rpm", "-q", "--qf", FMT, *sorted(only)]
    for line in run(cmd).splitlines():
        cols = line.split("\t")
        if len(cols) < 6 or cols[0] == "gpg-pubkey":
            continue
        name, arch, ver, size, date, summary = cols[:6]
        it = item(source, f"{name}.{arch}", with_arch(name, arch), summary=summary, version=ver.replace("(none):", ""),
                  size=size, date=date, protected=name in protected,
                  extra={"package": name, "arch": arch})
        items.append(apply_launchers(it, owners.get(f"{name}.{arch}")))
    return items


def rpm_preview(text):
    roles = {"Removing:": "target", "Removing dependent packages:": "dependent",
             "Removing unused dependencies:": "unused"}
    result, role = [], None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped in roles:
            role = roles[stripped]
        elif line.startswith(" ") and role and stripped:
            result.append((stripped.split()[0], role))
        elif not line.startswith(" ") and stripped not in roles:
            role = None
    return result


class RpmBase(Manager):
    system = True
    app_detect = True
    root = True
    preview_supported = True

    def pkg_name(self, it):
        return it.extra.get("package", it.pkg.rsplit(".", 1)[0])

    def install_paths(self, it):
        name = it["extra"].get("package", it["pkg"])
        return dirs_from_filelist(run(["rpm", "-ql", name], timeout=30).splitlines(), name)


class Dnf(RpmBase):
    id = "rpm"
    label = "RPM"
    cat_title = N_("RPM apps")
    blurb = ""

    def detect(self, system):
        if not which("rpm") or ostree_booted():
            return False
        if "suse" in system["family"] and which("zypper"):
            return False
        return bool(which("dnf", "dnf5"))

    def scan(self, system):
        # Nobara asks not to use dnf for updates: its own tool also applies repository changes and fixes.
        tool = which("nobara-sync")
        system["nobara"] = (2 if "--package" in read_text(tool) else 1) if tool else 0
        return rpm_items(self.id)

    updates = updates_os = True
    update_cmd = ("dnf", "upgrade", "-y")
    update_all_cmd = ("dnf", "upgrade", "-y", "--refresh")

    def check_updates(self, system, fresh):
        fmt = "|".join("%{" + tag + "}" for tag in
                       ("name", "arch", "epoch", "version", "release", "downloadsize", "summary")) + "\\n"
        found = {}
        for line in query(["dnf", "-q"] + (["--refresh"] if fresh else [])
                          + ["repoquery", "--upgrades", "--latest-limit=1", "--queryformat", fmt]).splitlines():
            cols = line.split("|", 6)
            if len(cols) == 7:
                name, arch, epoch, version, release, size, summary = cols
                found[f"{name}.{arch}"] = update(
                    self.id, f"{name}.{arch}", with_arch(name, arch), ("" if epoch in ("0", "") else epoch + ":") + f"{version}-{release}",
                    size=size, summary=summary, extra={"package": name, "arch": arch})
        return list(found.values())

    def can_pick(self, system):
        return system.get("nobara") != 1  # the first version of its updater only does everything

    def update_steps(self, items, everything, system):
        if not system.get("nobara"):
            return super().update_steps(items, everything, system)
        cmd = ["nobara-sync", "cli"]
        if not everything and self.can_pick(system):
            cmd += [arg for i in items for arg in ("--package", i.extra["package"])]
        return [(cmd, items)]

    def needs_restart(self, items, output):
        result = re.search(r"^NOBARA_UPDATE_RESULT (\{.*\})$", output, re.M)
        if result:  # core packages are only prepared; it installs them during the restart
            return '"reboot_required": true' in result.group(1)
        return super().needs_restart(items, output)

    def scan_unused(self, items, system):
        by_pkg = {i["pkg"]: i for i in items if i["source"] == self.id}
        out = []
        for line in run(["dnf", "repoquery", "--unneeded", "--queryformat", "%{name}.%{arch}\\n"],
                        timeout=180).splitlines():
            it = by_pkg.get(line.strip())
            if it and not it["protected"]:
                out.append(mark_unused(it))
        return out

    install_cmd = ("dnf", "install", "-y")

    def steps(self, items, data_paths=None):
        return [(["dnf", "remove", "-y"] + self.names(items), items)]

    def preview_argv(self, items):
        return ["dnf", "remove", "--assumeno"] + self.names(items)

    def parse_preview(self, text):
        return rpm_preview(text)


class Zypper(RpmBase):
    id = "zypper"
    label = "Zypper"

    def detect(self, system):
        if not which("rpm") or not which("zypper"):
            return False
        return "suse" in system["family"] or not which("dnf", "dnf5")

    def scan(self, system):
        return rpm_items(self.id)

    updates = updates_os = True
    refresh_cmd = ("zypper", "--non-interactive", "refresh")
    update_cmd = ("zypper", "--non-interactive", "update", "--auto-agree-with-licenses")
    ok_codes = (0, 102, 103)  # done, but restart the computer / zypper itself was updated first

    def check_updates(self, system, fresh):
        text = query(["zypper", "--non-interactive", "--no-refresh", "--xmlout", "list-updates"])
        out = []
        for node in ET.fromstring(text[text.index("<"):]).iter("update"):
            if node.get("kind", "package") == "package":
                name, arch = node.get("name"), node.get("arch")
                out.append(update(self.id, f"{name}.{arch}", with_arch(name, arch), node.get("edition"), node.get("edition-old") or "",
                                  summary=node.findtext("summary") or "", extra={"package": name, "arch": arch}))
        return out

    @staticmethod
    def _rolling(system):
        return bool(re.search("tumbleweed|slowroll|microos|aeon|kalpa", system.get("id", "")))

    def can_pick(self, system):
        return not self._rolling(system)

    def update_steps(self, items, everything, system):
        if re.search("microos|aeon|kalpa", system.get("id", "")):
            return [(["transactional-update", "--non-interactive", "dup"], items)]
        if self._rolling(system):
            return [(["zypper", "--non-interactive", "dist-upgrade", "--auto-agree-with-licenses"], items)]
        names = [] if everything else [i.extra["package"] for i in items]
        return [(list(self.update_cmd) + names, items)]

    def needs_restart(self, items, output):
        return "transactional-update" in output or super().needs_restart(items, output)

    def scan_unused(self, items, system):
        by_name = {i["extra"]["package"]: i for i in items if i["source"] == self.id}
        out = []
        for line in run(["zypper", "--no-refresh", "packages", "--unneeded"], timeout=120).splitlines():
            cols = [c.strip() for c in line.split("|")]
            if len(cols) >= 3 and cols[0] == "i" and cols[2] in by_name and not by_name[cols[2]]["protected"]:
                out.append(mark_unused(by_name[cols[2]]))
        return out

    install_cmd = ("zypper", "--non-interactive", "install", "--auto-agree-with-licenses")

    def steps(self, items, data_paths=None):
        return [(["zypper", "--non-interactive", "remove"] + self.names(items), items)]

    def preview_argv(self, items):
        return ["zypper", "--non-interactive", "remove", "--dry-run"] + self.names(items)

    def parse_preview(self, text):
        out, grab = [], False
        for line in text.splitlines():
            if re.match(r"The following .*(?:going to be|will be) REMOVED", line):
                grab = True
            elif grab and line.startswith("  "):
                out += [(n, "dependent") for n in line.split()]
            elif grab:
                grab = False
        return out


def container_image(reference):
    """"ostree-image-signed:docker://ghcr.io/ublue-os/bazzite:stable" -> "ghcr.io/ublue-os/bazzite:stable"."""
    if "docker://" in reference:
        return reference.split("docker://", 1)[1]
    if reference.startswith("ostree-remote-registry:"):  # ostree-remote-registry:<remote>:<image>
        return reference.split(":", 2)[2]
    return reference.split("registry:", 1)[1] if "registry:" in reference else ""


class RpmOstree(Manager):
    """Layered packages on image-based Fedora (Silverblue, Kinoite, Bazzite…). The base image is read-only."""
    id = "rpm-ostree"
    label = "rpm-ostree"
    icon = "cp-package-symbolic"
    app_detect = True
    root = True
    note = N_("Layered packages are removed in a new deployment; the change applies after a reboot.")
    blurb = N_("Packages layered on top of the base image. Reboot to apply changes.")

    def detect(self, system):
        return bool(which("rpm-ostree")) and ostree_booted()

    def scan(self, system):
        try:
            status = json.loads(run(["rpm-ostree", "status", "--json"], timeout=60))
        except ValueError:
            return []
        booted = next((d for d in status.get("deployments", []) if d.get("booted")), {})
        names = booted.get("packages", [])
        if not names:
            return []
        return rpm_items(self.id, only=names)

    updates = updates_os = True
    update_all_cmd = ("rpm-ostree", "upgrade")
    update_note = N_("The whole system image is updated at once, next to the running one. It is used after a restart, "
                     "and the previous version stays available in the boot menu.")

    @staticmethod
    def _deployments():
        return json.loads(query(["rpm-ostree", "status", "--json"], timeout=60)).get("deployments", [])

    def restart_pending(self):
        deployments = self._deployments()
        return bool(deployments) and not deployments[0].get("booted")

    def check_updates(self, system, fresh):
        # The first deployment is the newest: the running one, or one that is waiting for a restart.
        current = (self._deployments() or [{}])[0]
        old, new, summary = current.get("version", ""), None, ""
        image = container_image(current.get("container-image-reference") or "")
        if image:  # Bazzite, Bluefin, Aurora… ("rpm-ostree upgrade --check" isn't reliable for these)
            remote = json.loads(query(["skopeo", "inspect", "--no-tags", "docker://" + image], timeout=120))
            version = (remote.get("Labels") or {}).get("org.opencontainers.image.version", "")
            if remote.get("Digest") != current.get("container-image-reference-digest") and (not version or version != old):
                new, summary = version, image
        else:
            text = query(["rpm-ostree", "upgrade", "--check"], ok=(0, 77))  # 77: no update
            if "AvailableUpdate" in text:
                fields = dict(re.findall(r"^\s*(\w+): (.+)$", text, re.M))
                new, summary = fields.get("Version", "").split(" ")[0], fields.get("Diff", "")
        return [] if new is None else [update(self.id, "system-image", system["pretty"], new, old, summary=summary)]

    def needs_restart(self, items, output):
        return True

    install_cmd = ("rpm-ostree", "install", "--idempotent")

    def steps(self, items, data_paths=None):
        return [(["rpm-ostree", "uninstall"] + [i.extra["package"] for i in items], items)]

    def pkg_name(self, it):
        return it.extra.get("package", it.pkg)

    def install_paths(self, it):
        return RpmBase.install_paths(self, it)
