#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: turn a .deb into an .rpm or an .rpm into a .deb with alien, then check if this system can install the result.

backend.py prepends PAYLOAD_JSON, one of
  {"mode": "convert", "path", "to": "rpm" or "deb", "scripts": bool}
  {"mode": "save", "path": a converted file, "dest"}
Prints what it does ("@@STAGE unpack|build|check", then the output of the tools), and last "@@RESULT " + JSON: for "convert"
what package.py prints for a file, about the converted one, plus "converted" (see convert()); or {"error", "detail"…}.

The original file is only read. Nothing in the package runs here: its install scripts are left out unless "scripts" is
true, and even then they only run when the converted package is installed. alien makes the file tree; for an .rpm the
spec is written here, since alien puts the package's own texts into it unescaped, and rpmbuild expands %(…) in them.
"""
import base64
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from pm import formats, registry
from pm.base import ENV, HOME, distro_info, file_info, need, real_path, which

BASE = os.path.join(HOME, ".cache", "controlpanel", "converted")
KEEP = 24 * 3600  # converted files stay this long, to be installed or saved
_DEB_ARCH = {"amd64": "x86_64", "arm64": "aarch64", "i386": "i686", "armhf": "armv7hl", "ppc64el": "ppc64le",
             "s390x": "s390x", "riscv64": "riscv64", "loong64": "loongarch64", "all": "noarch"}
_RPM_ARCH = dict({v: k for k, v in _DEB_ARCH.items()}, i386="i386", i586="i386", i486="i386", armv7l="armhf")  # not |: Python 3.7
# Folders that are links into /usr on merged systems: a package can't own files below them.
_MERGED = ("/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/usr/sbin", "/usr/lib32", "/usr/lib64")
_LIBDIR = re.compile(r"^/(?:usr/)?lib(?:32|64|x32)?(?:/[a-z0-9_]+-linux-[a-z0-9_]+)?$")
_LIBNAME = re.compile(r"^lib.+\.so(?:\.\d+)*$")
# Debian's names of the install scripts, in the order of the rpm scriptlets they become.
SCRIPTS = (("preinst", "pre"), ("postinst", "post"), ("prerm", "preun"), ("postrm", "postun"))


class Failure(Exception):
    def __init__(self, error, detail="", **extra):
        super().__init__(error)
        self.result = dict({"error": error, "detail": detail}, **extra)


# ------------------------------------------------------------------ running the tools
_child = None
_lines = []  # the last lines the tools printed, for the details of a failure


def stage(name):
    print("@@STAGE " + name, flush=True)


def run(cmd, cwd=None, env=None, check=True):
    """(exit code, output) of a tool, whose output is shown while it runs."""
    global _child
    try:
        _child = subprocess.Popen(cmd, cwd=cwd, env=env or ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", start_new_session=True)
    except OSError as exc:
        raise Failure("failed", f"{cmd[0]}: {exc}") from exc
    out = []
    for line in _child.stdout:
        line = line.rstrip()
        print(line, flush=True)
        out.append(line)
        _lines.append(line)
        del _lines[:-300]
    _child.stdout.close()
    code = _child.wait()
    _child = None
    if check and code != 0:
        raise Failure("failed", "\n".join(_lines[-120:]))
    return code, "\n".join(out)


def quiet(cmd, data=None):
    """(exit code, stdout as bytes) of a command whose output isn't shown."""
    try:
        proc = subprocess.run(cmd, input=data, capture_output=True, env=ENV, timeout=600)
        return proc.returncode, proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return -1, b""


def _stop(_sig, _frame):
    """The app gave up waiting (the dialog was closed): stop the tool too, and clean up."""
    if _child is not None:
        try:
            os.killpg(_child.pid, signal.SIGTERM)
        except OSError:
            pass
    raise SystemExit(1)


def remove_tree(path):
    def opened(func, p, _exc):
        try:  # the package may contain read-only folders
            os.chmod(os.path.dirname(p), 0o700)
            func(p)
        except OSError:
            pass
    shutil.rmtree(path, onerror=opened)


def clean_old():
    try:
        names = os.listdir(BASE)
    except OSError:
        return
    for name in names:
        path = os.path.join(BASE, name)
        try:
            if time.time() - os.lstat(path).st_mtime > KEEP:
                remove_tree(path) if os.path.isdir(path) and not os.path.islink(path) else os.unlink(path)
        except OSError:
            pass


# ------------------------------------------------------------------ what the package says about itself
def text(data):
    return data.decode("utf-8", "replace")


def read_deb(path):
    code, out = quiet(["dpkg-deb", "--field", path])
    if code:
        raise Failure("damaged", text(out))
    fields, key = {}, None
    for line in text(out).splitlines():
        if line[:1] in (" ", "\t") and key:
            fields[key] += "\n" + line[1:]
        elif ":" in line:
            key, _sep, value = line.partition(":")
            key = key.strip().lower()
            fields[key] = value.strip()
    full = fields.get("version", "0")
    epoch, _sep, rest = full.rpartition(":") if ":" in full else ("", "", full)
    version, _sep, release = rest.rpartition("-") if "-" in rest else (rest, "", "")
    desc = fields.get("description", "").split("\n")
    body = "\n".join("" if line.strip() == "." else line[1:] if line.startswith(" ") else line for line in desc[1:]).strip()
    pkg = {"name": fields.get("package", ""), "epoch": epoch, "version": version, "release": release, "full": full,
           "arch": fields.get("architecture", "all"), "summary": desc[0].strip(), "description": body,
           "url": fields.get("homepage", ""), "packager": fields.get("maintainer", ""), "license": "",
           "scripts": {}, "extra_scripts": [], "files": {}}
    if not pkg["name"]:
        raise Failure("damaged", text(out))
    checked(pkg)
    # Its install scripts and the owners and modes of its files, which alien's tree doesn't keep without root.
    for member, data in tar_members(["dpkg-deb", "--ctrl-tarfile", path]):
        name = member_path(member)[1:]
        if name in dict(SCRIPTS) and data.strip():
            pkg["scripts"][name] = {"program": "", "text": data}
        elif name in ("config", "triggers") and data.strip():
            pkg["extra_scripts"].append(name)
    for member, _data in tar_members(["dpkg-deb", "--fsys-tarfile", path], contents=False):
        name = member_path(member)
        if name != "/":
            pkg["files"][name] = (stat.S_IMODE(member.mode), _owner(member.uname), _owner(member.gname))
    return pkg


def member_path(member):
    """"/usr/bin/x" for "./usr/bin/x" in a tar archive."""
    name = member.name[2:] if member.name.startswith("./") else member.name
    return "/" + name.strip("/")


def _owner(name):
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9._-]*", name or "") else "root"


def tar_members(cmd, contents=True):
    """(TarInfo, contents of small files) of the tar archive that `cmd` writes, read as it comes."""
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV)
    except OSError:
        return
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            for member in tar:
                data = b""
                if contents and member.isfile() and member.size < 4 * 1024 * 1024:
                    data = tar.extractfile(member).read()
                yield member, data
    except (tarfile.TarError, OSError, EOFError):
        pass
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


_RPM_TAGS = ("NAME", "EPOCH", "VERSION", "RELEASE", "ARCH", "SUMMARY", "DESCRIPTION", "URL", "LICENSE", "PACKAGER", "VENDOR",
             "PREINPROG", "PREIN", "POSTINPROG", "POSTIN", "PREUNPROG", "PREUN", "POSTUNPROG", "POSTUN", "PRETRANS",
             "POSTTRANS", "TRIGGERSCRIPTS", "FILETRIGGERSCRIPTS", "SOURCERPM")
_SEP = "\x1e"


def checked(pkg):
    """The fields that end up in file names, commands and spec lines must be what package managers allow."""
    bad = [k for k, pattern in (("name", r"[A-Za-z0-9][A-Za-z0-9._+-]*"), ("arch", r"[A-Za-z0-9_]+"),
                                ("version", r"[A-Za-z0-9._+~^:-]+"), ("release", r"[A-Za-z0-9._+~^]*"), ("epoch", r"\d*"))
           if not re.fullmatch(pattern, pkg[k])]
    if bad:
        raise Failure("damaged", "Not allowed in a package: " + ", ".join(f"{k} {pkg[k]!r}" for k in bad))
    return pkg


def read_rpm(path):
    code, out = quiet(["rpm", "-qp", "--nosignature", "--qf", _SEP.join(f"%{{{t}}}" for t in _RPM_TAGS), path])
    values = text(out).split(_SEP)
    if code or len(values) != len(_RPM_TAGS):
        raise Failure("damaged", text(out))
    v = {t: ("" if x == "(none)" else x) for t, x in zip(_RPM_TAGS, values)}
    if not v["SOURCERPM"]:
        raise Failure("source")
    pkg = {"name": v["NAME"], "epoch": v["EPOCH"], "version": v["VERSION"], "release": v["RELEASE"],
           "full": (v["EPOCH"] + ":" if v["EPOCH"] else "") + v["VERSION"] + "-" + v["RELEASE"], "arch": v["ARCH"],
           "summary": v["SUMMARY"], "description": v["DESCRIPTION"], "url": v["URL"], "license": v["LICENSE"],
           "packager": v["PACKAGER"] or v["VENDOR"], "scripts": {}, "extra_scripts": [], "files": {}}
    checked(pkg)
    for deb, tag in (("preinst", "PREIN"), ("postinst", "POSTIN"), ("prerm", "PREUN"), ("postrm", "POSTUN")):
        program, body = v[tag + "PROG"], v[tag]
        if program in ("/sbin/ldconfig", "/usr/sbin/ldconfig", "/usr/bin/ldconfig") and not body.strip():
            continue  # what dpkg's triggers do anyway
        if body.strip() or program not in ("", "/bin/sh"):
            pkg["scripts"][deb] = {"program": program or "/bin/sh", "text": body.encode()}
    pkg["extra_scripts"] = [n for n, t in (("pretrans", "PRETRANS"), ("posttrans", "POSTTRANS"), ("triggers", "TRIGGERSCRIPTS"),
                                           ("triggers", "FILETRIGGERSCRIPTS")) if v[t].strip()]
    return pkg


def shown_scripts(pkg):
    """The install scripts as text, for the dialog that asks if they may run."""
    out = {}
    for name, script in pkg["scripts"].items():
        data = script["text"]
        body = text(data) if b"\0" not in data[:4096] else "(a program, not a text: it can’t be shown)"
        head = f"#!{script['program']}\n" if script["program"] and not body.startswith("#!") else ""
        out[name] = head + body[:20000]
    return out


# ------------------------------------------------------------------ the tree that alien made
class Tree:
    """The files that alien unpacked. With fakeroot's state file (for a .deb) nothing may be deleted outside fakeroot: it
    would give the owner of a deleted file to a new one that gets the same inode number. So deleting waits for settle(),
    which also gives what was added to root."""

    def __init__(self, path, state=None):
        self.path, self.state, self.gone, self.new = path, state, [], []

    def at(self, path):
        """`path` in the package, as a real path, after making sure that no folder on the way is a link elsewhere."""
        full = os.path.join(self.path, path.lstrip("/"))
        parent = os.path.dirname(full)
        if os.path.realpath(parent) != os.path.normpath(parent):
            raise Failure("unsafe", path)
        return full

    def remove(self, full):
        if self.state:
            self.gone.append(full)
        elif os.path.isdir(full) and not os.path.islink(full):
            remove_tree(full)
        elif os.path.lexists(full):
            os.unlink(full)

    def make_dirs(self, path):
        done = ""
        for part in path.strip("/").split("/"):
            done += "/" + part
            full = self.at(done)
            if not os.path.lexists(full):
                os.mkdir(full, 0o755)
                self.new.append(full)

    def symlink(self, target, path):
        os.symlink(target, self.at(path))
        self.new.append(self.at(path))

    def settle(self):
        if self.state and self.gone:
            run(["fakeroot", "-i", self.state, "-s", self.state, "rm", "-rf", "--", *self.gone])
        if self.state and self.new:
            run(["fakeroot", "-i", self.state, "-s", self.state, "chown", "-h", "0:0", "--", *self.new])
        self.gone, self.new = [], []


def merge(tree, src, dest, warnings):
    """Move the contents of folder `src` into `dest` (paths in the package)."""
    for name in sorted(os.listdir(tree.at(src + "/x").rsplit("/", 1)[0])):
        a, b = f"{src}/{name}", f"{dest}/{name}"
        full_a, full_b = tree.at(a), tree.at(b)
        if not os.path.lexists(full_b):
            tree.make_dirs(dest)
            os.rename(full_a, full_b)
        elif os.path.isdir(full_a) and not os.path.islink(full_a) and os.path.isdir(full_b) and not os.path.islink(full_b):
            merge(tree, a, b, warnings)
        else:
            warnings.append({"id": "duplicate", "path": a})  # the one in /usr wins
            tree.remove(full_a)
    tree.remove(tree.at(src))


def relocate(tree, warnings):
    """Files below /bin, /lib… go where those links lead on this system, else the package manager refuses the package.
    Returns {old folder: new folder}."""
    moved = {}
    for path in _MERGED:
        here = os.path.join(tree.path, path.lstrip("/"))
        if not os.path.islink(path) or os.path.islink(here) or not os.path.isdir(here):
            continue
        target = os.path.realpath(path)
        if not target.startswith("/usr/") or target == path:
            continue
        merge(tree, path, target, warnings)
        moved[path] = target
    return moved


def new_path(path, moved):
    for old, new in moved.items():
        if path == old or path.startswith(old + "/"):
            return new + path[len(old):]
    return path


def elf_kind(path):
    """(class, machine) of an ELF file, else None."""
    try:
        with open(path, "rb") as f:
            head = f.read(20)
    except OSError:
        return None
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    return head[4], int.from_bytes(head[18:20], "little" if head[5] == 1 else "big")


def loader_dirs():
    """(the folders the dynamic loader searches, {(class, machine): the folder of its C library})."""
    code, out = quiet([which("ldconfig") or "/sbin/ldconfig", "-p"])
    searched, home = set(), {}
    for line in text(out).splitlines() if code == 0 else []:
        m = re.match(r"\s+(\S+) \(.*\) => (/\S+)$", line)
        if m:
            folder = os.path.dirname(m.group(2))
            searched.add(folder)
            if m.group(1) == "libc.so.6":
                kind = elf_kind(m.group(2))
                if kind:
                    home.setdefault(kind, folder)
    return searched, home


def link_libraries(tree, warnings):
    """Libraries in a standard folder that this system's loader doesn't search (/usr/lib/x86_64-linux-gnu on Fedora,
    /usr/lib64 on Debian) also get a link in the folder it does search. Nothing is moved, so their own paths still work."""
    searched, home = loader_dirs()
    made, real = {}, os.path.realpath(tree.path) + "/"
    for folder, dirs, files in os.walk(tree.path):
        rel = os.path.relpath(folder, tree.path)
        rel = "/" if rel == "." else "/" + rel
        if rel == "/":
            dirs[:] = [d for d in dirs if d != "debian"]
        if not _LIBDIR.match(rel) or rel in searched:
            continue
        for name in sorted(files):
            target = os.path.realpath(os.path.join(folder, name))
            if not _LIBNAME.match(name) or not target.startswith(real):
                continue
            dest = home.get(elf_kind(target))
            if not dest or dest == rel or os.path.lexists(f"{dest}/{name}") or os.path.lexists(tree.at(f"{dest}/{name}")):
                continue
            tree.make_dirs(dest)
            tree.symlink(os.path.relpath(f"{rel}/{name}", dest), f"{dest}/{name}")
            made[dest] = made.get(dest, 0) + 1
    for dest, n in made.items():
        warnings.append({"id": "linked", "dir": dest, "n": n})


def link_games(tree):
    """Debian puts games into /usr/games, which isn't on the PATH of other systems: their menu entries need them in /usr/bin."""
    games = tree.at("/usr/games/x").rsplit("/", 1)[0]
    if not os.path.isdir(games) or os.path.islink(games) or "/usr/games" in os.environ.get("PATH", "").split(":"):
        return
    for name in sorted(os.listdir(games)):
        if os.path.lexists(f"/usr/bin/{name}") or os.path.lexists(tree.at(f"/usr/bin/{name}")):
            continue
        tree.make_dirs("/usr/bin")
        tree.symlink(f"../games/{name}", f"/usr/bin/{name}")


def walk(tree, skip=()):
    """Every path in the tree, as a path in the package, folders first: [(path, lstat)]."""
    out = []
    for folder, dirs, files in os.walk(tree):
        rel = "/" + os.path.relpath(folder, tree)
        rel = "" if rel == "/." else rel
        if not rel:
            dirs[:] = [d for d in dirs if d not in skip]
        for name in sorted(dirs) + sorted(files):
            full = os.path.join(folder, name)
            out.append((f"{rel}/{name}", os.lstat(full)))
    return out


# ------------------------------------------------------------------ .deb → .rpm
def esc(value):
    """Text from the package, for a spec file: rpmbuild expands macros everywhere, %(…) even runs commands."""
    return value.replace("%", "%%")


def many_lines(value):
    """Text for %description: a line that starts with % would begin a new part of the spec, %post for example."""
    return "\n".join(" " + line if line.startswith("%") else line for line in esc(value).splitlines())


def one_line(value):
    return esc(" ".join(value.split()))


def rpm_version(value, default):
    return re.sub(r"[^A-Za-z0-9._+~^]", "_", value) or default


_GLOB = re.compile(r"([*?\[\]{}])")


def spec_path(path, globs=False):
    """A quoted path for %files. rpm 6 takes it literally; older versions expand * ? [ ] { } in it, unless `globs`
    escapes them."""
    if re.search(r'["\\\n\r]', path):
        raise Failure("names", path)
    return '"' + esc(_GLOB.sub(r"[\1]", path) if globs else path) + '"'


def host_owned(paths):
    """The ones of these folders that some installed package owns already."""
    owned, existing = set(), [p for p in paths if os.path.isdir(p) and not os.path.islink(p)]
    for i in range(0, len(existing), 400):
        part = existing[i:i + 400]
        _code, out = quiet(["rpm", "-qf", "--qf", "%{NAME}\n", "--", *part])
        unowned = set(re.findall(r"^file (.+) is not owned by any package$", text(out), re.M))
        owned.update(p for p in part if p not in unowned)
    return owned


def dependencies(tree, entries):
    """(Requires, Provides) of the programs and libraries in it, the same as rpmbuild finds for packages built here, but
    also for libraries without the executable bit (Debian's) and without what it brings along itself."""
    elf, scripts = [], set()
    for path, st in entries:
        if not stat.S_ISREG(st.st_mode):
            continue
        full = os.path.join(tree, path.lstrip("/"))
        try:
            with open(full, "rb") as f:
                head = f.read(256)
        except OSError:
            continue
        if head[:4] == b"\x7fELF":
            elf.append(full)
        elif head[:2] == b"#!" and st.st_mode & 0o111:
            words = head[2:].split(b"\n")[0].split()
            if words and words[0].startswith(b"/") and words[0] != b"/usr/bin/env":
                scripts.add(text(words[0]))
    requires, provides = set(), set()
    tool = "/usr/lib/rpm/elfdeps"
    if elf and os.access(tool, os.X_OK):
        names = "\n".join(elf).encode("utf-8", "surrogateescape") + b"\n"
        requires = set(text(quiet([tool, "--requires"], names)[1]).split())
        provides = set(text(quiet([tool, "--provides"], names)[1]).split())
    own = {path for path, _st in entries}
    requires = {r for r in requires if r not in provides and not r.startswith("rtld(")}
    requires |= {s for s in scripts if s not in own}
    # Only libraries in the standard folders are offered to other packages.
    public = set()
    if elf and os.access(tool, os.X_OK):
        libs = [f for f in elf if _LIBDIR.match("/" + os.path.relpath(os.path.dirname(f), tree))]
        if libs:
            public = set(text(quiet([tool, "--provides"], "\n".join(libs).encode("utf-8", "surrogateescape") + b"\n")[1]).split())
    return sorted(requires), sorted(public)


def write_spec(spec, work, tree, pkg, arch, entries, with_scripts, globs=False):
    requires, provides = dependencies(tree, entries)
    dirs = [p for p, st in entries if stat.S_ISDIR(st.st_mode)]
    owned = host_owned(dirs)
    release = rpm_version(pkg["release"], "1")
    lines = [
        "# Made by Control Panel from " + one_line(os.path.basename(pkg["path"])),
        "%global __os_install_post %{nil}", "%global __spec_install_post %{nil}", "%global __debug_install_post %{nil}",
        "%global debug_package %{nil}", "%global _build_id_links none", "%global _missing_build_ids_terminate_build 0",
        "%global _unpackaged_files_terminate_build 0", "%global _binaries_in_noarch_packages_terminate_build 0",
        "%global source_date_epoch_from_changelog 0",
        f"%define _topdir {esc(work)}/top", f"%define _tmppath {esc(work)}/tmp", f"%define _rpmdir {esc(work)}",
        "%define _rpmfilename %%{NAME}-%%{VERSION}-%%{RELEASE}.%%{ARCH}.rpm",
        f"Name: {esc(pkg['name'])}",
        *([f"Epoch: {int(pkg['epoch'])}"] if pkg["epoch"].isdigit() else []),
        f"Version: {rpm_version(pkg['version'], '0')}", f"Release: {release}",
        f"Summary: {one_line(pkg['summary']) or esc(pkg['name'])}",
        f"License: {one_line(pkg['license']) or 'Unknown'}",
        *([f"URL: {one_line(pkg['url'])}"] if pkg["url"] else []),
        *([f"Packager: {one_line(pkg['packager'])}"] if pkg["packager"] else []),
        "AutoReqProv: no",
        *(f"Requires: {esc(r)}" for r in requires),
        *(f"Provides: {esc(p)}" for p in provides),
        "", "%description", many_lines(pkg["description"] or pkg["summary"] or pkg["name"]),
        "", "(Converted from a .deb package by Control Panel with alien.)", "",
    ]
    if with_scripts:
        version = f"{rpm_version(pkg['version'], '0')}-{release}"
        for deb, section in SCRIPTS:
            if deb in pkg["scripts"]:
                lines += [f"%{section}", *rpm_scriptlet(deb, pkg["scripts"][deb]["text"], version), ""]
    lines += ["%files", "%defattr(-,root,root,-)"]
    files = pkg["files"]
    for path, st in entries:
        is_dir = stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)
        if is_dir and path in owned:
            continue  # /usr/share… belong to the system
        prefix = "%dir " if is_dir else ""
        if path.startswith("/etc/") and stat.S_ISREG(st.st_mode):
            prefix = "%config(noreplace) "
        mode, user, group = files.get(path, (None, "root", "root"))
        if (mode is not None and not stat.S_ISLNK(st.st_mode) and mode != stat.S_IMODE(st.st_mode)) or (user, group) != ("root", "root"):
            m = f"{mode:04o}" if mode is not None and not stat.S_ISLNK(st.st_mode) else "-"
            prefix += f"%attr({m},{esc(user) or 'root'},{esc(group) or 'root'}) "
        lines.append(prefix + spec_path(path, globs))
    with open(spec, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write("\n".join(lines) + "\n")


_DELIM = "CONTROLPANEL_SCRIPT_END"


def _embedded(data):
    """Shell lines that write the script into a temporary file $cp_s. In base64, so no character of it is special."""
    b64 = base64.encodebytes(data).decode().strip().splitlines()
    # Through its interpreter, since /tmp may not allow running programs.
    m = re.match(rb"#! *(/[\w/.+-]+)(?: +(-?[\w-]+))? *\n", data)
    if m:
        run_it = " ".join([m.group(1).decode(), *([m.group(2).decode()] if m.group(2) else []), '"$cp_s"'])
    else:
        run_it = '"$cp_s"' if data[:4] == b"\x7fELF" else 'sh "$cp_s"'
    return ['cp_s=$(mktemp) || exit 1', f"base64 -d > \"$cp_s\" <<'{_DELIM}'", *b64, _DELIM, 'chmod 700 "$cp_s"'], run_it


def rpm_scriptlet(deb, data, version):
    """A Debian install script, run with the arguments that dpkg would give it."""
    lines, run_it = _embedded(data)
    args = {"preinst": 'if [ "$1" -le 1 ]; then set -- install; else set -- upgrade; fi',
            "postinst": "set -- configure",
            "prerm": f'if [ "$1" -eq 0 ]; then set -- remove; else set -- upgrade "{version}"; fi',
            "postrm": f'if [ "$1" -eq 0 ]; then set -- remove; else set -- upgrade "{version}"; fi'}[deb]
    return [args, *lines, f'{run_it} "$@"; cp_r=$?', 'rm -f "$cp_s"', *_ending(deb)]


def _ending(deb):
    if deb == "preinst":
        return ["exit $cp_r"]  # stops the installation, and nothing has changed yet
    # A failure here would leave a package that can't be removed (or, for dpkg, a broken one): only say it.
    return ['[ "$cp_r" -eq 0 ] || echo "Control Panel: the ' + deb + ' script of this converted package failed ($cp_r)" >&2',
            "exit 0"]


def to_rpm(src, work, pkg, with_scripts, warnings):
    stage("unpack")
    env = dict(ENV, EMAIL="nobody@localhost.invalid")
    _code, out = run(["fakeroot", "alien", "--to-rpm", "--generate", "--keep-version", "--verbose", src], cwd=work, env=env)
    tree = Tree(_prepared(out, work))
    for name in os.listdir(tree.path):  # alien's spec
        if name.endswith(".spec") and "/" + name not in pkg["files"]:
            os.unlink(os.path.join(tree.path, name))
    moved = relocate(tree, warnings)
    pkg["files"] = {new_path(p, moved): v for p, v in pkg["files"].items()}
    link_libraries(tree, warnings)
    link_games(tree)
    arch = _DEB_ARCH.get(pkg["arch"], pkg["arch"])
    owners = sorted({name for _mode, user, group in pkg["files"].values() for name in (user, group)} - {"root"})
    if owners:
        warnings.append({"id": "owners", "names": owners})
    stage("build")
    spec = os.path.join(work, "package.spec")
    entries = walk(tree.path)
    write_spec(spec, work, tree.path, pkg, arch, entries, with_scripts)
    os.makedirs(os.path.join(work, "top"), exist_ok=True)
    os.makedirs(os.path.join(work, "tmp"), exist_ok=True)
    # The folders also on the command line: rpmbuild makes its build folder before it reads them in the spec (in ~/rpmbuild).
    build = ["rpmbuild", "--define", f"_topdir {esc(work)}/top", "--define", f"_tmppath {esc(work)}/tmp",
             "--buildroot", tree.path, "-bb", "--target", arch, spec]
    code, said = run(build, cwd=work, check=False)
    if code and "File not found" in said and any(_GLOB.search(p) for p, _st in entries):
        write_spec(spec, work, tree.path, pkg, arch, entries, with_scripts, globs=True)  # an rpm older than 6
        code, said = run(build, cwd=work, check=False)
    if code:
        raise Failure("failed", "\n".join(_lines[-120:]))
    remove_tree(tree.path)
    out = [f for f in os.listdir(work) if f.endswith(".rpm")]
    if len(out) != 1:
        raise Failure("failed", "\n".join(_lines[-120:]))
    return os.path.join(work, out[0]), []


def _prepared(out, work):
    m = re.search(r"^Directory (.+) prepared\.$", out, re.M) or re.search(r"^Directories (.+?) and .+ prepared\.$", out, re.M)
    tree = os.path.join(work, m.group(1)) if m else ""
    if not m or not os.path.isdir(tree) or os.path.dirname(os.path.realpath(tree)) != os.path.realpath(work):
        raise Failure("failed", out)
    return tree


# ------------------------------------------------------------------ .rpm → .deb
def deb_script(deb, script):
    """An rpm scriptlet as a Debian install script: dpkg's arguments become the number that rpm would give it."""
    program = script["program"]
    if program == "<lua>":
        return None
    data = script["text"]
    data = data if data.startswith(b"#!") else f"#!{program}\n".encode() + data
    lines, run_it = _embedded(data)
    case = {"preinst": ('install) n=1 ;;', 'upgrade) n=2 ;;'),
            "postinst": ('configure) if [ -z "$2" ]; then n=1; else n=2; fi ;;',),
            "prerm": ('remove) n=0 ;;', 'upgrade) n=1 ;;'),
            "postrm": ('remove) n=0 ;;', 'upgrade) n=1 ;;')}[deb]
    return "\n".join(["#!/bin/sh", 'case "$1" in', *(f"  {c}" for c in case), "  *) exit 0 ;;", "esac", *lines,
                      f'{run_it} "$n"; cp_r=$?', 'rm -f "$cp_s"', *_ending(deb)]) + "\n"


_CONTROL_FIELDS = {"Source", "Section", "Priority", "Maintainer", "Package", "Architecture", "Depends", "Description"}


def _check_control(debian):
    """alien copies the package's texts into debian/control: a line break in them must not add fields (Pre-Depends…)."""
    with open(os.path.join(debian, "control"), encoding="utf-8", errors="surrogateescape") as f:
        fields = {line.split(":", 1)[0] for line in f.read().splitlines() if line and not line[0].isspace()}
    if not fields <= _CONTROL_FIELDS:
        raise Failure("damaged", "Unexpected fields: " + ", ".join(sorted(fields - _CONTROL_FIELDS)))


def _set_maintainer(debian, packager):
    """alien signs as the user of this computer, with its name and host name: put the package's own maker there instead."""
    with open(os.path.join(debian, "control"), encoding="utf-8", errors="surrogateescape") as f:
        m = re.search(r"^Maintainer: (.+)$", f.read(), re.M)
    if not m:
        return
    for name in ("control", "changelog", "copyright"):
        path = os.path.join(debian, name)
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="surrogateescape") as f:
                data = f.read()
            with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
                f.write(data.replace(m.group(1), packager))


_NOT_FOUND = re.compile(r"cannot find library (\S+) needed by")


def to_deb(src, work, pkg, with_scripts, warnings):
    stage("unpack")
    packager = pkg["packager"].strip()
    if not re.fullmatch(r"[^<>\n]+ <[^<>@\s]+@[^<>\s]+>", packager):
        packager = "Unknown <nobody@localhost.invalid>"
    env = dict(ENV, EMAIL="nobody@localhost.invalid")
    state = os.path.join(work, "fakeroot.state")
    _code, out = run(["fakeroot", "-s", state, "alien", "--to-deb", "--generate", "--keep-version", "--verbose", src],
                     cwd=work, env=env)
    tree = Tree(_prepared(out, work), state)
    if os.path.isdir(tree.path + ".orig"):
        tree.remove(tree.path + ".orig")  # only for a diff
    build_id = tree.at("/usr/lib/.build-id")
    if os.path.isdir(build_id) and not os.path.islink(build_id):
        tree.remove(build_id)  # Fedora's links to debugging data, which would clash between packages
    relocate(tree, warnings)
    link_libraries(tree, warnings)
    tree.settle()
    debian = os.path.join(tree.path, "debian")
    _check_control(debian)
    _set_maintainer(debian, packager)
    for deb, _section in SCRIPTS:
        # alien may write a postinst that gives files their owners, with owner names from the package unquoted. fakeroot
        # keeps the owners in the archive anyway.
        path = os.path.join(debian, deb)
        if os.path.lexists(path):
            os.unlink(path)
    for deb, script in pkg["scripts"].items() if with_scripts else ():
        body = deb_script(deb, script)
        if body is None:
            warnings.append({"id": "lua", "script": deb})
            continue
        path = os.path.join(debian, deb)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(path, 0o755)
    rules = os.path.join(debian, "rules")
    with open(rules, encoding="utf-8") as f:
        text_ = f.read()
    # Libraries that come from no Debian package (from /usr/local…) are no reason to give up on all dependencies.
    text_ = text_.replace("\t-dh_shlibdeps\n", "\t-dh_shlibdeps -- --ignore-missing-info\n")
    with open(rules, "w", encoding="utf-8") as f:
        f.write(text_)
    os.chmod(rules, 0o755)
    stage("build")
    _code, out = run(["fakeroot", "-i", state, "-s", state, "debian/rules", "binary"], cwd=tree.path, env=env)
    own = {name for _p, _d, files in os.walk(tree.path) for name in files}
    missing = sorted({lib for lib in _NOT_FOUND.findall(out) if lib not in own})
    remove_tree(tree.path)
    found = [f for f in os.listdir(work) if f.endswith(".deb")]
    if len(found) != 1:
        raise Failure("failed", "\n".join(_lines[-120:]))
    return os.path.join(work, found[0]), missing


# ------------------------------------------------------------------ checks
def host_arches(to):
    """The architectures of packages that this system can install, in the names of format `to`."""
    if to == "deb":
        native = text(quiet(["dpkg", "--print-architecture"])[1]).split()
        foreign = text(quiet(["dpkg", "--print-foreign-architectures"])[1]).split()
        return set(native + foreign + ["all"]) if native else set()
    machine = os.uname().machine
    out = {machine, "noarch"}
    if machine == "x86_64":
        out |= {"i686", "i586", "i486", "i386"}
    return out


def target_arch(pkg, frm):
    return _DEB_ARCH.get(pkg["arch"], pkg["arch"]) if frm == "deb" else _RPM_ARCH.get(pkg["arch"], pkg["arch"])


def conflicts(out, to, name):
    """What the package manager says about files of the package that belong to other packages already."""
    if to == "rpm":
        _code, said = quiet(["rpm", "-U", "--test", "--nodeps", "--replacepkgs", "--oldpackage", out])
        return "\n".join(line.strip() for line in text(said).splitlines() if "conflicts with file from package" in line)
    paths = [member_path(m) for m, _d in tar_members(["dpkg-deb", "--fsys-tarfile", out], contents=False) if m.isfile()]
    paths = [p for p in paths if os.path.lexists(p)]
    found = []
    for i in range(0, len(paths), 400):
        _code, said = quiet(["dpkg-query", "-S", "--", *paths[i:i + 400]])
        for line in text(said).splitlines():
            owners, _sep, path = line.partition(": ")
            if not line.startswith("diversion") and path and name not in [o.strip().split(":")[0] for o in owners.split(",")]:
                found.append(f"{path}  ({owners})")
    return "\n".join(found)


def check(out, to, frm, pkg, missing_libs, system, managers):
    """file_info() of the converted file: what installing it would change, as its package manager sees it."""
    manager = next((registry.BY_ID[i] for i in formats.BY_ID[to].managers if i in [m.id for m in managers]), None)
    size = os.path.getsize(out)
    if manager is None:  # only made to be saved
        return None, file_info(pkg["name"], version=pkg["full"], summary=pkg["summary"], arch=target_arch(pkg, frm),
                               size=size, license=pkg["license"])
    try:
        info = manager.inspect_file(out, to, system)
    except Exception as exc:  # noqa: BLE001 - shown to the user
        info = file_info(pkg["name"], error="failed", detail=f"{type(exc).__name__}: {exc}")
    info["license"] = info.get("license") or pkg["license"]
    if missing_libs:
        info["needs"] = [need(lib, "missing") for lib in missing_libs] + [n for n in info["needs"] if n["status"] != "missing"]
        info["error"] = info["error"] or "missing"
    if not info["error"]:
        clash = conflicts(out, to, info["name"])
        if clash:
            info.update(error="conflict", detail=clash)
    if info["error"] == "missing" and any(re.match(r"lib(c|stdc\+\+|m)\.so\.\d+\((GLIBC|GLIBCXX|CXXABI)_", n["name"])
                                          for n in info["needs"] if n["status"] == "missing"):
        info["error"] = "too_new"
    return manager, info


# ------------------------------------------------------------------ the modes
def convert(payload):
    src = os.path.abspath(real_path(payload["path"]))
    to = payload["to"]
    frm = formats.CONVERT_TO[to]  # the other one of the two
    system = distro_info()
    managers = registry.detect(system)
    missing = [t for t in formats.CONVERT_TOOLS[to] if not which(t)]
    if missing:
        raise Failure("tools", missing=missing)
    stage("read")
    pkg = (read_deb if frm == "deb" else read_rpm)(src)
    pkg["path"] = src
    native = any(i in [m.id for m in managers] for i in formats.BY_ID[to].managers)
    arch = target_arch(pkg, frm)
    if native and arch not in host_arches(to):
        raise Failure("arch", arch=pkg["arch"], name=pkg["name"], title=pkg["name"], version=pkg["full"],
                      summary=pkg["summary"])
    with_scripts = bool(payload.get("scripts")) and bool(pkg["scripts"])
    os.makedirs(BASE, exist_ok=True)
    clean_old()
    work = tempfile.mkdtemp(prefix=re.sub(r"[^\w.+-]", "_", pkg["name"])[:40] + "-", dir=BASE)
    warnings = []
    try:
        out, missing_libs = (to_rpm if to == "rpm" else to_deb)(src, work, pkg, with_scripts, warnings)
        for name in os.listdir(work):  # only the package stays
            path = os.path.join(work, name)
            if path != out:
                remove_tree(path) if os.path.isdir(path) and not os.path.islink(path) else os.unlink(path)
        stage("check")
        manager, info = check(out, to, frm, pkg, missing_libs, system, managers)
    except BaseException:  # also when the app stopped it: then nobody wants the result
        remove_tree(work)
        raise
    tool = text(quiet(["alien", "--version"])[1]).strip().replace("alien version ", "")
    return {"path": out, "format": to, "manager": manager and manager.id, "system": system,
            "managers": [m.id for m in managers], "info": info,
            "converted": {"from": frm, "original": src, "with_scripts": with_scripts, "scripts": shown_scripts(pkg),
                          "skipped": sorted(set(pkg["extra_scripts"])), "warnings": warnings, "tool": tool,
                          "export": manager is None}}


def save(payload):
    src = os.path.realpath(payload["path"])
    if not src.startswith(os.path.realpath(BASE) + "/") or not os.path.isfile(src):
        raise Failure("gone")
    dest = real_path(payload["dest"])
    tmp = dest if dest.startswith("/run/") else dest + ".part"
    try:
        shutil.copyfile(src, tmp)
        if tmp != dest:
            os.replace(tmp, dest)
    except OSError as exc:
        if tmp != dest and os.path.exists(tmp):
            os.unlink(tmp)
        raise Failure("save", str(exc)) from exc
    return {"path": dest}


def main():
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGHUP, _stop)
    payload = json.loads(PAYLOAD_JSON)  # noqa: F821
    try:
        result = (save if payload["mode"] == "save" else convert)(payload)
    except Failure as exc:
        result = exc.result
    except Exception as exc:  # noqa: BLE001 - shown to the user
        result = {"error": "failed", "detail": "\n".join(_lines[-80:] + [f"{type(exc).__name__}: {exc}"])}
    sys.stdout.write("@@RESULT " + json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
