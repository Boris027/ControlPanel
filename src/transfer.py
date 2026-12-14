#!/usr/bin/env python3
"""Host-side: write and read ".cpbackup" files (a gzip'd tar with a manifest and, optionally, app data).

Layout:  manifest.json                         first member, so inspecting a big file is instant
         data/<n>/<path relative to $HOME>     user data of entry n (only with "include data")
         files/<n>/<name>                      the program file itself (AppImage)
backend.py prepends PAYLOAD_JSON = '...' ({mode, ...}) to this script; the result is printed as JSON.

A .cpbackup may come from anywhere, so reading one treats every field as untrusted.
"""
import ast
import io
import json
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import time

from pm import registry
from pm.base import HOME, distro_info, is_safe_data_path, run

PAYLOAD = json.loads(PAYLOAD_JSON)  # noqa: F821
APPIMAGE_DIR = os.path.join(HOME, "Applications")
EXT = ".cpbackup"


class UserError(Exception):
    """A problem with a message that is meant for the user."""


def real_path(path):
    """A sandboxed file chooser returns a document-portal path; ask the portal which real file it stands for."""
    m = re.match(r"/run/(?:user/\d+/doc|flatpak/doc)/([^/]+)/([^/]+)$", path)
    if not m:
        return path
    out = run(["gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Documents", "--object-path",
               "/org/freedesktop/portal/documents", "--method", "org.freedesktop.portal.Documents.Info", m.group(1)],
              timeout=15)
    lit = re.match(r"""\((b(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"))""", out)
    if lit:
        real = os.fsdecode(ast.literal_eval(lit.group(1)).rstrip(b"\0"))
        if os.path.basename(real) == m.group(2):
            return real
    return path


# ------------------------------------------------------------------- export
class _Exactly:
    """Reads exactly `size` bytes: a file that shrinks while being saved must not corrupt the archive."""

    def __init__(self, f, size):
        self.f, self.left = f, size

    def read(self, n=-1):
        n = self.left if n < 0 else min(n, self.left)
        data = self.f.read(n)
        self.left -= n
        return data + b"\0" * (n - len(data))


def _walk(top):
    """Every file, folder and link below `top` (itself included), without Flatpak's per-app cache folder."""
    yield top
    if os.path.isdir(top) and not os.path.islink(top):
        for root, dirs, files in os.walk(top):
            if root == top and os.path.dirname(top) == os.path.join(HOME, ".var", "app"):
                dirs[:] = [d for d in dirs if d != "cache"]
            for name in dirs + files:
                yield os.path.join(root, name)


def _size(paths):
    total = 0
    for p in paths:
        try:
            st = os.lstat(p)
            total += st.st_size if stat.S_ISREG(st.st_mode) else 0
        except OSError:
            pass
    return total


def _add(tar, path, arcname):
    """Add one file, folder or symlink. Returns False if it can't be read (or is a socket, a pipe…)."""
    try:
        tar.inodes.clear()  # store hard-linked files in full instead of as a reference to another member
        info = tar.gettarinfo(path, arcname)
        if info is None or not (info.isfile() or info.isdir() or info.issym()):
            return False
        if not info.isfile():
            tar.addfile(info)
            return True
        source = open(path, "rb")
    except OSError:
        return False
    with source:
        tar.addfile(info, _Exactly(source, info.size))
    return True


def do_export():
    entries, jobs = [], []
    for it in PAYLOAD["items"]:
        m = registry.BY_ID.get(it["source"])
        if m is None:
            continue
        data = []
        if PAYLOAD["with_data"]:
            data = [os.path.relpath(p, HOME) for p in m.data_paths(it) if os.path.exists(p) and is_safe_data_path(p)]
            data = [r for r in data if not r.startswith(".cache" + os.sep)]
        files = [f for f in it["extra"].get("files", []) if f.lower().endswith(".appimage") and os.path.isfile(f)] \
            if it["source"] == "appimage" else []
        entries.append({k: it[k] for k in ("source", "pkg", "name", "version", "kind", "summary", "extra")})
        entries[-1].update(data=data, data_size=sum(_size(_walk(os.path.join(HOME, r))) for r in data),
                           files=[os.path.basename(f) for f in files])
        jobs.append((data, files))
    system = distro_info()
    manifest = json.dumps({"format": 1, "created": int(time.time()), "with_data": bool(PAYLOAD["with_data"]),
                           "system": {k: system[k] for k in ("id", "pretty", "family")}, "entries": entries}).encode()

    out = real_path(PAYLOAD["path"])
    portal = out.startswith("/run/")  # unresolved: only exactly this file name may be written
    if not portal and not out.endswith(EXT) and not os.path.exists(out + EXT):
        out += EXT
    os.umask(0o077)  # the file can contain logins and other private settings
    tmp = out if portal else out + ".part"
    skipped = 0
    try:
        with tarfile.open(tmp, "w:gz", compresslevel=4) as tar:  # half the time of level 9, about the same size
            info = tarfile.TarInfo("manifest.json")
            info.size = len(manifest)
            tar.addfile(info, io.BytesIO(manifest))
            for n, (data, files) in enumerate(jobs):
                for rel in data:
                    for path in _walk(os.path.join(HOME, rel)):
                        skipped += not _add(tar, path, f"data/{n}/{os.path.relpath(path, HOME)}")
                for f in files:
                    skipped += not _add(tar, f, f"files/{n}/{os.path.basename(f)}")
        if tmp != out:
            os.replace(tmp, out)
    except BaseException:
        if tmp != out and os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return {"path": out, "entries": len(entries), "size": os.path.getsize(out), "skipped": skipped}


# ------------------------------------------------------------------- import
def _valid_entry(e):
    def strings(v):
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    return (isinstance(e, dict) and all(isinstance(e.get(k), str) and e[k] for k in ("source", "pkg", "name"))
            and isinstance(e.setdefault("version", ""), str) and isinstance(e.setdefault("extra", {}), dict)
            and strings(e.setdefault("data", [])) and strings(e.setdefault("files", []))
            and isinstance(e.setdefault("data_size", 0), int))


def open_backup(path):
    """Open a .cpbackup and return (tar, checked manifest)."""
    try:
        tar = tarfile.open(path, "r:gz")
        member = tar.next()
        if member is None or member.name != "manifest.json" or not member.isfile():
            raise ValueError
        manifest = json.load(tar.extractfile(member))
        if not isinstance(manifest, dict) or "format" not in manifest:
            raise ValueError
    except (tarfile.TarError, EOFError, ValueError):
        raise UserError("This is not a Control Panel export file, or it is damaged.")
    if manifest["format"] != 1:
        raise UserError("This file was made by a newer version of Control Panel.")
    if not isinstance(manifest.get("entries"), list) or not all(_valid_entry(e) for e in manifest["entries"]):
        raise UserError("This export file is damaged.")
    if not isinstance(manifest.get("system"), dict):
        manifest["system"] = {}
    if not isinstance(manifest.get("created"), int):
        manifest["created"] = 0
    return tar, manifest


def do_inspect():
    tar, manifest = open_backup(real_path(PAYLOAD["path"]))
    tar.close()
    return manifest


def _write(tar, member, dest, mode):
    """Extract a file next to `dest`, then swap it in: never half-written, works while the old one is in use."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), prefix=".cpbackup-")
    try:
        with os.fdopen(fd, "wb") as out:
            shutil.copyfileobj(tar.extractfile(member), out, 1024 * 1024)
        os.chmod(tmp, mode)
        os.utime(tmp, (member.mtime, member.mtime))
        os.replace(tmp, dest)
    except BaseException:
        os.unlink(tmp)
        raise


def _restore_appimage(tar, member, name):
    os.makedirs(APPIMAGE_DIR, exist_ok=True)
    base, ext = os.path.splitext(name)
    dest, i = os.path.join(APPIMAGE_DIR, name), 2
    while os.path.lexists(dest):
        if os.path.getsize(dest) == member.size:
            return  # already there
        dest = os.path.join(APPIMAGE_DIR, f"{base} ({i}){ext}")
        i += 1
    _write(tar, member, dest, 0o755)


def do_restore():
    tar, manifest = open_backup(real_path(PAYLOAD["path"]))
    entries = manifest["entries"]
    want_data, want_files = set(PAYLOAD["data"]), set(PAYLOAD["files"])
    roots = {n: [r for r in entries[n]["data"] if ".." not in r.split("/") and is_safe_data_path(os.path.join(HOME, r))]
             for n in want_data}
    home = os.path.realpath(HOME)
    parents = {}  # folder -> its real path; stays valid because links are only created at the very end
    links = []
    restored = skipped = 0

    def real(folder):
        if folder not in parents:
            parents[folder] = os.path.realpath(folder)
        return parents[folder]

    def inside(path, root):
        return path == root or path.startswith(root + os.sep)

    with tar:
        for member in tar:
            kind, num, rel = (member.name.split("/", 2) + ["", ""])[:3]
            if not num.isdigit() or not rel:
                continue
            n = int(num)
            try:
                if kind == "files" and n in want_files:
                    if member.isfile() and rel in entries[n]["files"] and "/" not in rel \
                            and rel.lower().endswith(".appimage"):
                        _restore_appimage(tar, member, rel)
                        restored += 1
                    else:
                        skipped += 1
                elif kind == "data" and n in want_data:
                    root = next((r for r in roots[n] if inside(rel, r)), None)
                    if root is None or ".." in rel.split("/"):
                        skipped += 1
                        continue
                    dest, top = os.path.join(HOME, rel), os.path.join(home, root)
                    # A link that already exists inside the program's folder must not lead us out of it.
                    if rel != root and not inside(real(os.path.dirname(dest)), top):
                        skipped += 1
                    elif member.isdir():
                        if os.path.islink(dest):
                            skipped += 1
                        else:
                            os.makedirs(dest, exist_ok=True)
                            os.chmod(dest, member.mode & 0o777 | 0o700)
                    elif member.isfile():
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        _write(tar, member, dest, member.mode & 0o777 | 0o600)
                        restored += 1
                    elif member.issym():
                        links.append((dest, member.linkname, top))
                    else:
                        skipped += 1
            except OSError:
                skipped += 1
    for dest, target, top in links:
        try:
            parent = os.path.realpath(os.path.dirname(dest))
            if os.path.isabs(target) or not inside(parent, top) \
                    or not inside(os.path.realpath(os.path.join(parent, target)), top):
                skipped += 1
                continue
            if os.path.lexists(dest):
                os.unlink(dest)
            os.symlink(target, dest)
            restored += 1
        except OSError:
            skipped += 1
    return {"restored": restored, "skipped": skipped}


if __name__ == "__main__":
    try:
        result = {"export": do_export, "inspect": do_inspect, "restore": do_restore}[PAYLOAD["mode"]]()
    except UserError as exc:
        result = {"error": str(exc)}
    except Exception as exc:  # reported to the user
        result = {"error": f"{type(exc).__name__}: {exc}"}
    json.dump(result, sys.stdout)
