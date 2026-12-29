# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Shared helpers and the Manager base class every package-manager plugin extends.

This package is used in two places: by the UI (labels, uninstall commands) and, sent as source
through `python3 -`, by the host-side scanner/locator (detection, listing, file locations).
Keep it dependency-free (standard library only).
"""
import ast
import base64
import glob
import itertools
import os
import re
import shlex
import shutil
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HOME = os.path.normpath(os.path.expanduser("~"))
# UTF-8 but untranslated output. LANGUAGE must go: gettext lets it override C.UTF-8.
ENV = dict(os.environ, LC_ALL="C.UTF-8", LANGUAGE="")
MAX_ICON = 160 * 1024
SIZE_UNITS = {"bytes": 1, "B": 1, "kB": 1000, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4,
              "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}

# User-level package managers install into places a GUI session's PATH often lacks.
EXTRA_PATH = [
    f"{HOME}/.local/bin", f"{HOME}/.cargo/bin", f"{HOME}/.nix-profile/bin",
    "/nix/var/nix/profiles/default/bin", "/run/current-system/sw/bin", "/run/wrappers/bin",
    "/home/linuxbrew/.linuxbrew/bin", "/home/linuxbrew/.linuxbrew/sbin", f"{HOME}/.linuxbrew/bin",
    f"{HOME}/.guix-profile/bin", f"{HOME}/.config/guix/current/bin", "/var/guix/profiles/per-user/root/current-guix/bin",
    f"{HOME}/.volta/bin", f"{HOME}/.local/share/pnpm", "/snap/bin", "/usr/local/bin", "/usr/local/sbin",
    "/usr/sbin", "/sbin", "/bin", "/usr/games",
]
EXTRA_PATH += sorted(glob.glob(f"{HOME}/.nvm/versions/node/*/bin"),
                     key=lambda p: [int(n) for n in re.findall(r"\d+", p.split("/node/")[1])])[-1:]
ROOT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
SEARCH_PATH = os.pathsep.join(dict.fromkeys(os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep) + EXTRA_PATH))
ENV["PATH"] = SEARCH_PATH


# What Control Panel itself needs on the host, under the names that package managers give them: never removed from here.
APP_NEEDS = {"python3", "python", "dev-lang/python", "flatpak", "sys-apps/flatpak", "polkit", "polkitd", "pkexec",
             "policykit-1", "sys-auth/polkit", "xdg-desktop-portal", "sys-apps/xdg-desktop-portal"}


def N_(text):
    """Marks a string for translation (extracted into the .pot file); translated by the UI."""
    return text


def which(*names):
    """Absolute path of the first of `names` found on the extended PATH, else None."""
    for n in names:
        p = shutil.which(n, path=SEARCH_PATH)
        if p:
            return p
    return None


def run(cmd, timeout=120):
    """Run a command, return stdout ('' on any failure). It gets no stdin, so it can never wait for an answer."""
    try:
        return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", env=ENV,
                              timeout=timeout, stdin=subprocess.DEVNULL).stdout
    except Exception:
        return ""


def query(cmd, ok=(0,), timeout=600):
    """Like run(), but a failure raises: "couldn't find out" must not look like "nothing found"."""
    proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", env=ENV, timeout=timeout,
                          stdin=subprocess.DEVNULL)
    if proc.returncode not in ok:
        raise RuntimeError((proc.stderr.strip() or proc.stdout.strip())[-1500:]
                           or f"{cmd[0]} failed (exit code {proc.returncode})")
    return proc.stdout


def parse_size(text):
    parts = text.replace(",", ".").split()
    if len(parts) != 2:
        return 0
    try:
        return int(float(parts[0]) * SIZE_UNITS.get(parts[1], 1))
    except ValueError:
        return 0


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0


# Folders many programs share: never offered or deleted as "the data of" a program with the same name.
_SHARED = {"config", "local", "cache", "var", "ssh", "gnupg", "mozilla", "pki", "steam", "flatpak", "containers",
           "applications", "icons", "fonts", "themes", "keyrings", "systemd", "autostart", "dconf", "trash", "mime",
           "gtk-3.0", "gtk-4.0", "cargo", "rustup", "nvm", "volta", "nix-profile", "nix-defexpr", "guix-profile",
           "linuxbrew", "kube", "aws", "docker", "password-store"}


def is_safe_data_path(path):
    """Only ever touch clearly app-specific folders inside the home directory (and no symlinks to elsewhere)."""
    norm = os.path.normpath(path)
    if not norm.startswith(HOME + os.sep):
        return False
    rel = norm[len(HOME) + 1:]
    # Compare below $HOME only: on image-based systems /home itself is a symlink to /var/home.
    if os.path.realpath(norm) != os.path.join(os.path.realpath(HOME), rel):
        return False
    parts = rel.split(os.sep)
    if parts[0] == "snap":
        return len(parts) == 2
    if parts[0] == ".var":
        return len(parts) == 3 and parts[1] == "app"
    if parts[-1].lower().lstrip(".") in _SHARED:
        return False
    if parts[0] in (".config", ".cache"):
        return len(parts) == 2
    if parts[0] == ".local":
        return len(parts) == 3 and parts[1] in ("share", "state")
    return len(parts) == 1 and parts[0].startswith(".")


def real_path(path):
    """A sandboxed app sees the files it was given through the document portal; ask that which real file it stands for."""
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


def writable(path):
    """True if we could write into `path` (or its nearest existing parent)."""
    while path and not os.path.exists(path):
        path = os.path.dirname(path)
    return bool(path) and os.access(path, os.W_OK)


OUTDATED = N_("Your programs or package lists are out of date. Install all available updates first, then try again.")


def ostree_booted():
    return os.path.exists("/run/ostree-booted")


# --------------------------------------------------------------------- icons
ICON_DIRS = [f"{HOME}/.local/share/icons", f"{HOME}/.local/share/flatpak/exports/share/icons",
             "/var/lib/flatpak/exports/share/icons", "/usr/share/icons"]
SIZES = ["scalable", "256x256", "128x128", "512x512", "96x96", "64x64", "48x48", "192x192", "72x72", "32x32"]
THEMES = ["hicolor", "Adwaita", "breeze", "Papirus"]
_icon_cache = {}


def read_icon(path):
    try:
        if os.path.getsize(path) > MAX_ICON:
            return None
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        if ext not in ("png", "svg"):
            return None
        with open(path, "rb") as f:
            return {"ext": ext, "data": base64.b64encode(f.read()).decode()}
    except OSError:
        return None


def find_icon(name):
    if not name:
        return None
    if name in _icon_cache:
        return _icon_cache[name]
    result = None
    if os.path.isabs(name):
        result = read_icon(name) if os.path.exists(name) else None
    else:
        base = os.path.splitext(name)[0] if name.endswith((".png", ".svg")) else name
        paths = itertools.chain(
            (f"{d}/{t}/{s}/apps/{base}.{e}" for s in SIZES for d in ICON_DIRS for t in THEMES for e in ("svg", "png")),
            (f"/usr/share/pixmaps/{base}.{e}" for e in ("png", "svg")))
        for p in paths:
            if os.path.exists(p):
                result = read_icon(p)
                if result:
                    break
    _icon_cache[name] = result
    return result


def parse_desktop(path):
    entry = {}
    in_main = False
    for line in read_text(path).splitlines():
        line = line.strip()
        if line.startswith("["):
            in_main = line == "[Desktop Entry]"
        elif in_main and "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            entry.setdefault(k.strip(), v.strip())  # first (unlocalised) wins
    return entry


def visible_app(entry):
    return entry.get("Type", "Application") == "Application" and entry.get("NoDisplay") != "true"


def desktop_apps(paths):
    """{desktop path: parsed entry} for launchers that would show up in a menu."""
    out = {}
    for p in paths:
        e = parse_desktop(p)
        if visible_app(e):
            out[p] = e
    return out


def with_arch(name, arch):
    """"librtmp (i686)" for a package of another architecture than the system's: both are often installed."""
    same = {"amd64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
    return name if same in ("", "noarch", "all", "(none)", os.uname().machine) else f"{name} ({arch})"


def to_int(value):
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def item(source, pkg, name, *, summary="", version="", size=0, date=0, icon=None, kind="app",
         protected=False, extra=None, key=None):
    """Build one inventory record (the JSON the UI receives)."""
    return {"source": source, "key": key or f"{source}:{pkg}", "pkg": pkg, "name": name, "summary": summary,
            "version": version, "size": to_int(size), "date": to_int(date), "icon": icon, "kind": kind,
            "protected": protected, "extra": extra or {}}


def update(source, pkg, name, new, old="", **fields):
    """One available update. `size` is the download size. The UI adds the icon and real name of the program."""
    extra = dict(fields.pop("extra", None) or {}, old=old)
    return item(source, pkg, name, version=new, kind="update", key=f"update:{source}:{pkg}", extra=extra, **fields)


def mark_unused(it):
    """Copy of a record for the "Unused dependencies" section."""
    return dict(it, kind="unused", key="unused:" + it["key"])


def apply_launchers(it, entry):
    """Give a package record the real name/icon/comment of its launcher and mark it an app."""
    if entry:
        it["name"] = entry.get("Name", it["name"])
        it["summary"] = entry.get("Comment") or it["summary"]
        it["icon"] = find_icon(entry.get("Icon"))
        it["kind"] = "app"
    else:
        it["kind"] = "package"
    return it


# ------------------------------------------------------------------- search
MAX_RESULTS = 60  # per package manager
_DEBUG = re.compile(r"-(debuginfo|debugsource|dbginfo|dbgsym|dbg|debug)(-\w+)?$")
# Parts of other programs: still found, but listed after the programs themselves.
_HELPER = re.compile(r"^(lib|python3?-|perl-|ghc-|golang-|rust-|texlive|\w+Packages)|\.|-(devel|dev|libs?|doc|docs|common|data|core"
                     r"|lang|langpack.*|l10n.*|i18n.*|locale.*|plugins?.*|bash-completion|zsh-completion|fish-completion)$")


def rank(words, summary, *names):
    """How well a program fits the search `words` (lower case); smaller is better, None means not at all."""
    whole = "".join(words)
    best = None
    for name in filter(None, names):
        low = name.lower()
        flat = re.sub(r"[\s_.-]", "", low)
        if flat == whole or low == whole:
            return 0
        if flat.startswith(whole):
            score = 1
        elif all(re.search(r"(^|[\W_])" + re.escape(w), low) for w in words):
            score = 2
        elif all(w in low for w in words) or (len(words) > 1 and whole in flat):
            score = 3
        else:
            continue
        best = score if best is None else min(best, score)
    if best is None:
        text = " ".join([summary or "", *filter(None, names)]).lower()
        if not all(w in text for w in words):
            return None
        best = 4
    return best + (0.5 if _HELPER.search(names[0]) else 0)


def best_matches(words, rows, limit=MAX_RESULTS):
    """The best of `rows`, which are (name, summary, anything else…). Only the first row of each name counts."""
    found = {}
    for row in rows:
        name, summary = row[0], row[1]
        if name in found or _DEBUG.search(name):
            continue
        score = rank(words, summary, name)
        if score is not None:
            found[name] = (score, len(name), name, row)
    return [f[3] for f in sorted(found.values(), key=lambda f: f[:3])[:limit]]


def available(source, pkg, name, **fields):
    """One program that can be installed. `size` is the download size."""
    return item(source, pkg, name, kind="available", key=f"available:{source}:{pkg}", **fields)


PAGE = 24  # programs per page of a catalogue


def download(url, headers=None, limit=20 * 1024 * 1024):
    req = urllib.request.Request(url, headers=dict({"User-Agent": "Linux program catalogue"}, **(headers or {})))
    with urllib.request.urlopen(req, timeout=30) as answer:
        data = answer.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError(f"The answer of {req.host} is too big")
    return data


def fetch_icons(records, urls):
    """Download the icon of every record that has none. `urls`: {pkg: address}. Failures don't matter."""
    def fetch(it):
        url = urls.get(it["pkg"]) or ""
        ext = os.path.splitext(url.split("?")[0])[1].lower().lstrip(".")
        if it["icon"] or not url.startswith("https://") or ext not in ("png", "svg"):
            return
        try:
            it["icon"] = {"ext": ext, "data": base64.b64encode(download(url, limit=MAX_ICON)).decode()}
        except Exception:  # noqa: BLE001
            pass

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(fetch, records))


# ------------------------------------------------------------------ locator
SKIP_SHARE = {"doc", "man", "locale", "icons", "applications", "licenses", "bash-completion", "zsh",
              "metainfo", "appdata", "info", "help", "pixmaps", "mime", "glib-2.0", "fonts", "themes", "dbus-1",
              "polkit-1", "kconf_update", "config.kcfg", "kio", "kxmlgui5", "kxmlgui6", "knotifications5",
              "knotifications6", "knsrcfiles", "kservices5", "kservices6", "qlogging-categories5",
              "qlogging-categories6", "plasma", "vala", "gir-1.0", "pkgconfig", "fish", "thumbnailers", "systemd"}
# Folders in /usr/lib(64) that many packages put files into.
SKIP_LIB = {"qt5", "qt6", "systemd", "pkgconfig", "cmake", "girepository-1.0", "udev", "sysusers.d", "tmpfiles.d",
            "modules", "firmware", "gio", "gtk-3.0", "gtk-4.0", "debug", ".build-id"}


def size_of(path):
    try:
        if os.path.isfile(path) or os.path.islink(path):
            return os.lstat(path).st_size
        total = 0
        for root, _dirs, files in os.walk(path, followlinks=False):
            for f in files:
                try:
                    total += os.lstat(os.path.join(root, f)).st_size
                except OSError:
                    pass
        return total
    except OSError:
        return 0


def name_variants(*names):
    out = set()
    for n in names:
        if not n:
            continue
        n = n.lower().strip()
        out.update({n, n.replace(" ", "-"), n.replace(" ", ""), n.replace(" ", "_"), n.replace("-", "")})
        if n.endswith(".appimage"):
            out.add(n[:-9])
    return {v for v in out if len(v) > 2}


def home_data(variants):
    """App-specific folders in $HOME whose name exactly matches one of `variants` (conservative)."""
    found = []
    for parent in (".config", ".local/share", ".local/state", ".cache"):
        base = os.path.join(HOME, parent)
        try:
            found += [os.path.join(base, e) for e in os.listdir(base) if e.lower() in variants]
        except OSError:
            pass
    try:
        found += [os.path.join(HOME, e) for e in os.listdir(HOME)
                  if e.startswith(".") and e[1:].lower() in variants]
    except OSError:
        pass
    return [p for p in found if is_safe_data_path(p)]


def dirs_from_filelist(files, name):
    """Pick the 1-3 folders (under /opt, /usr/lib*, /usr/share…) that most likely hold a package."""
    dirs, bins = {}, []
    for f in files:
        m = re.match(r"(/opt/[^/]+|/usr/lib(?:64)?/[^/]+|/usr/libexec/[^/]+|/usr/share/([^/]+))(/|$)", f)
        if m:
            if m.group(2) and m.group(2) in SKIP_SHARE:
                continue
            top = m.group(1)
            if top.startswith("/usr/lib") and (top.rsplit("/", 1)[1] in SKIP_LIB or top.rsplit("/", 1)[1].endswith((".so", ".a"))):
                continue
            dirs[top] = dirs.get(top, 0) + 1
        elif f.startswith(("/usr/bin/", "/usr/sbin/")):
            bins.append(f)
    ranked = [d for d, _ in sorted(dirs.items(), key=lambda kv: -kv[1])
              if os.path.isdir(d) and not d.rsplit("/", 1)[1].startswith(".")]
    base = name.lower()
    named = [d for d in ranked if base.startswith(d.rsplit("/", 1)[1].lower()[:4])
             or d.rsplit("/", 1)[1].lower().startswith(base[:4])]
    ranked = (named or ranked)[:3]
    if not ranked and bins:
        ranked = [bins[0]]
    return ranked


# ---------------------------------------------------------- terminal commands
_BIN = re.compile(r"/(?:usr/(?:local/)?(?:s?bin|games)|s?bin)/([^/]+)$")


def _on_path(program):
    """The shortest way to call a program: its name if a terminal finds exactly this file, else the whole path."""
    name = os.path.basename(program)
    found = which(name)
    return name if found and os.path.realpath(found) == os.path.realpath(program) else program


def exec_command(entry):
    """The command line of a launcher, as it can be typed in a terminal ("" if it has none)."""
    try:
        # Such files also escape "$" and "`" in quotes, which shlex doesn't undo.
        words = shlex.split(re.sub(r"\\([$`])", r"\1", entry.get("Exec", "").replace("\\\\", "\\")))
    except ValueError:
        return ""
    words = [w.replace("%%", "%") for w in words if not re.fullmatch(r"%[a-zA-Z]|@@u?", w)]
    if words[:1] == ["env"] and len(words) > 1 and "=" not in words[1]:
        words = words[1:]
    if words and os.path.isabs(words[0]):
        words[0] = _on_path(words[0])
    return shlex.join(words)


def launchers_in(files):
    return sorted(p for p in files if re.match(r"/(usr/(local/)?share|opt/.+)/applications/.+\.desktop$", p))


def commands_from_files(files, name=""):
    """What can be typed in a terminal to start a package with these files: its launcher first, then its programs."""
    commands = [exec_command(e) for e in desktop_apps(launchers_in(files)).values()]
    programs = [f for f in files if _BIN.search(f) and os.access(f, os.X_OK) and not os.path.isdir(f)]
    base = name.lower()
    programs.sort(key=lambda f: (os.path.basename(f).lower() != base, not os.path.basename(f).lower().startswith(base), f))
    return list(dict.fromkeys(filter(None, commands + [_on_path(f) for f in programs])))


def commands_in(folder, name=""):
    """The programs in a folder, the one called like the package first."""
    try:
        files = sorted(os.listdir(folder), key=lambda f: (f != name, f))
    except OSError:
        return []
    return [_on_path(f"{folder}/{f}") for f in files if os.access(f"{folder}/{f}", os.X_OK) and not os.path.isdir(f"{folder}/{f}")]


# ------------------------------------------------------------- package files
def need(name, status, version="", size=0, **fields):
    """Another package that a package file needs or changes. `status`: install, upgrade, downgrade, remove or missing."""
    return dict(fields, name=name, status=status, version=version, size=to_int(size))


def file_info(name, *, title="", version="", summary="", arch="", size=0, icon=None, **fields):
    """What a package file contains, for the dialog that installs it. Optional fields:
    installed  the version that is installed now     relation  new, newer, same or older than that one
    needs      [need(…)]                             error     why it can't be installed: damaged, arch, missing, conflict,
    detail     what the package manager said                   source or failed
    signed     True, False or None (doesn't say)     facts     what file_steps() has to know
    """
    return dict({"name": name, "title": title or name, "version": version, "summary": summary, "arch": arch,
                 "size": to_int(size), "icon": icon, "installed": "", "relation": "new", "needs": [], "error": "",
                 "detail": "", "signed": None, "facts": {}, "license": "", "publisher": ""}, **fields)


def ask(cmd, timeout=300):
    """(exit code, everything it printed) of a dry run, whose messages matter more than its success."""
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                              env=ENV, timeout=timeout, stdin=subprocess.DEVNULL)
        return proc.returncode, proc.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)


def crashed_program(name):
    """The program in the name of a crash report: "core.NAME.UID.BOOT.PID.TIME.zst", where systemd writes dots in NAME as
    "\\x2e", or Apport's "_usr_bin_name.UID.crash"."""
    if name.endswith(".crash"):
        return name[:-len(".crash")].rsplit(".", 1)[0].replace("_", "/")
    return re.sub(r"\\x([0-9a-f]{2})", lambda m: chr(int(m.group(1), 16)), name.split(".")[1])


# What package managers say if a file needs something that no source has.
_MISSING = re.compile(r"nothing provides '?(.+?)'? needed by|^ *\S+ : (?:Pre-)?Depends: (\S+(?: \([^)]*\))?) but|cannot resolve \"([^\"]+)\""
                      r"|^  (\S+) \(no such package\)|(\S+) \(missing\)|MISSING: (\S+)|unresolvable dependency '?([^\s']+)", re.M)


def diagnose(output):
    """(error, needs) for the output of an installation that isn't possible."""
    missing = list(dict.fromkeys(next(filter(None, m)) for m in _MISSING.findall(output)))
    if missing:
        return "missing", [need(name, "missing") for name in missing]
    if re.search(r"does not have a compatible arch|does not match system|wrong architecture|invalid architecture"
                 r"|architecture is not valid|different architecture", output, re.I):
        return "arch", []
    if re.search(r"conflicts? with|file conflicts|are in conflict|obsoletes|but .* is (?:to be )?installed", output, re.I):
        return "conflict", []
    if re.search(r"unexpected EOF|not an rpm|not a Debian format|could not open|invalid or corrupted|BAD signature|damaged"
                 r"|truncated|digest mismatch|invalid checksum", output, re.I):
        return "damaged", []
    return "failed", []


# ------------------------------------------------------------------ Manager
class Manager:
    """One package manager. Subclass, fill in the class attributes, implement scan() and remove_cmd or steps().

    Host-side (run by scanner/locator/updates/search/package): detect(), scan(), scan_unused(), check_updates(),
    restart_pending(), search(), file_list(), install_paths(), data_paths(), run_commands(), launchers(),
    inspect_file().
    UI-side (pure, must not look at the file system): steps(), clean_steps(), install_steps(), update_steps(), get_steps(),
    file_steps(), can_search(), needs_root*(), preview_*, labels.
    `system` is the dict from distro_info(); scan() may add facts to it that the UI-side methods need later.
    """
    id = ""
    label = ""
    icon = "cp-package-symbolic"
    system = False         # the distribution's own package database (a "System packages" section lists it)
    app_detect = False     # scan() marks items with a launcher as kind "app", others as "package"
    cat_title = None       # sidebar title override
    blurb = ""             # shown above the list
    note = ""              # shown in the uninstall confirmation
    root = False           # removal needs administrator rights
    windowed = False       # run_commands() opens a window of its own, so it needs no terminal
    programs = True        # it has installed programs to list (False: it only finds updates)
    requires = ()          # executables of which at least one must exist (default detect())
    preview_supported = False

    # -- detection / inventory (host) --------------------------------------------------
    def detect(self, system):
        return bool(which(*self.requires)) if self.requires else False

    def scan(self, system):
        return []

    def scan_unused(self, items, system):
        """Records from `items` (this manager's own) that nothing needs any more; see mark_unused()."""
        return []

    # -- removal (pure) ------------------------------------------------------------------
    remove_cmd = ()        # default command; package names are appended

    def needs_root(self, items):
        return self.root

    # Can one program's data be deleted while it stays installed? Only where all of it is in one known folder.
    def can_reset(self, e):
        """(pure)"""
        return False

    # Can a removal take along the dependencies that nothing else needs? Then `clean` says if it should: either
    # steps() does it, or clean_steps() returns further commands [(argv, root)] that run after the removal.
    cleans = False

    def steps(self, items, data_paths=None, clean=True):
        """Removal commands (no privilege escalation) as [(argv, items_it_removes)]."""
        return [(list(self.remove_cmd) + self.names(items), items)]

    def clean_steps(self, items):
        return []

    def refused(self, output):
        """True if the removal command exited successfully but says it removed nothing."""
        return False

    def pkg_name(self, it):
        """Name as the package manager prints it (used to recognise targets in a preview)."""
        return it.pkg

    def preview_argv(self, items, clean=True):
        return None

    def parse_preview(self, text):
        """-> [(name, role)] with role in target / dependent / unused."""
        return []

    # -- updates -------------------------------------------------------------------------
    updates = False        # check_updates() is implemented
    updates_os = False     # …and the operating system itself is updated with it
    refresh_cmd = None     # needs root: downloads the package lists, where check_updates() can't do it by itself
    update_cmd = ()        # updates the packages whose names are appended
    update_all_cmd = ()    # updates everything
    update_note = ""       # shown in the confirmation
    by_hand = False        # only installed from the window, after its note was read; never by "Update Everything" of the tray icon
    ok_codes = (0,)        # exit codes of the update command that mean success

    def check_updates(self, system, fresh):
        """(host) Available updates, as update() records. Raises if it can't tell."""
        return []

    def restart_pending(self):
        """(host) True if an update is installed but waits for a restart."""
        return False

    def can_pick(self, system):
        """(pure) False where single packages must not be updated without all the others."""
        return bool(self.update_cmd)

    def update_steps(self, items, everything, system):
        """(pure) Update commands (no privilege escalation) as [(argv, items_it_updates)]."""
        if everything or not self.can_pick(system):
            return [(list(self.update_all_cmd), items)]
        return [(list(self.update_cmd) + self.names(items), items)]

    def needs_restart(self, items, output):
        """(pure) Did this update change something that is only used after a restart?"""
        return any(re.match(r"(kernel|linux\d|linux-image|linux-(lts|zen|hardened|cachyos)|linux$|systemd|glibc|libc6"
                            r"|dbus|akmod-nvidia|nvidia)", i.pkg.split("/")[-1]) for i in items)

    # -- installing (pure): used by "Import programs" ------------------------------------
    install_cmd = None     # default install command; package names are appended
    # What an installable name looks like. Import files are untrusted input and these names end up in commands
    # run as root: no leading "-" (an option), no "/" (a local file), no trailing "-" (apt: "remove this").
    name_re = r"[A-Za-z0-9_]([A-Za-z0-9_.+:~@-]*[A-Za-z0-9_.+~])?"

    def install_name(self, e):
        return str(e.extra.get("package") or e.pkg)

    def can_install(self, e):
        """Can this manifest entry be reinstalled without help?"""
        return (self.install_cmd is not None and not e.extra.get("local")
                and re.fullmatch(self.name_re, self.install_name(e)) is not None)

    def needs_root_install(self, entries, system):
        return self.root

    def install_steps(self, entries, system):
        """Commands (no privilege escalation) that reinstall `entries`: [(command, names, entries)]."""
        return [(list(self.install_cmd), [self.install_name(e) for e in entries], entries)]

    # -- finding new programs --------------------------------------------------------------
    def can_search(self, system):
        """(pure) Can search() find programs, and can they be installed on this system?"""
        return False

    def search(self, words, system):
        """(host) Programs matching all `words` (lower case), as available() records. Only what this system's own
        sources offer for its architecture. Raises if it can't tell."""
        return []

    # A catalogue to look through without searching: ((id, title), …), and {category: name of it in this catalogue}
    sections = ()
    categories = {}

    def can_browse(self, system):
        """(pure) Is the catalogue of this manager usable here?"""
        return False

    def browse(self, section, page, system):
        """(host) (available() records, number of pages) of one page (from 1) of a section or "category/<name>"."""
        return [], 0

    def can_get(self, e):
        """(pure) Is this search result safe to hand to get_steps()? Names come from the network."""
        return self.can_install(e)

    def get_steps(self, e, system):
        """(pure) Commands that install one search result: [(command, names, entries)], like install_steps()."""
        return self.install_steps([e], system)

    get_note = ""          # shown in the confirmation

    def install_hint(self, output):
        """(pure) Advice (marked for translation) for a failed installation, or ""."""
        return ""

    # -- package files (.rpm, .deb…) that the user opens; see formats.py ---------------------
    def inspect_file(self, path, fmt, system):
        """(host) file_info() of a package file. Only reads it: nothing is installed, and nothing in it is run."""
        raise NotImplementedError

    def file_steps(self, path, info, system):
        """(pure) Commands that install the file that inspect_file() described, as [(argv, needs root)]."""
        return []

    # -- locations (host) ----------------------------------------------------------------
    def file_list(self, it):
        """All files of an installed package, where the package manager knows them."""
        return []

    def install_paths(self, it):
        files = self.file_list(it)
        return dirs_from_filelist(files, it["extra"].get("package") or it["pkg"].split("/")[-1]) if files else []

    def run_commands(self, it):
        """What to type in a terminal to start the program; the most likely command first."""
        return commands_from_files(self.file_list(it), it["extra"].get("package") or it["pkg"].split("/")[-1])

    def launchers(self, it):
        """The .desktop files that may start the program."""
        return launchers_in(self.file_list(it))

    def data_paths(self, it):
        if it.get("kind") == "app":
            return home_data(name_variants(it.get("extra", {}).get("package"), it.get("pkg"), it.get("name")))
        return []

    # -- helpers --------------------------------------------------------------------------
    @staticmethod
    def names(items):
        return [i.pkg for i in items]


def distro_info():
    """Describe the running distribution from os-release."""
    data = {}
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        txt = read_text(path)
        if txt:
            for line in txt.splitlines():
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    data[k] = v.strip().strip('"').strip("'")
            break
    did = data.get("ID", "linux").lower()
    like = data.get("ID_LIKE", "").lower().split()
    ids = [did] + like
    families = [("debian", ("debian", "ubuntu")), ("rpm", ("fedora", "rhel", "centos")),
                ("arch", ("arch",)), ("suse", ("suse", "opensuse", "sles")), ("alpine", ("alpine",)),
                ("void", ("void",)), ("gentoo", ("gentoo",)), ("solus", ("solus",)), ("nix", ("nixos",)),
                ("slackware", ("slackware",)), ("guix", ("guix",))]
    family = next((fam for fam, members in families if any(i in members for i in ids)), "unknown")
    pretty = data.get("PRETTY_NAME") or data.get("NAME", "Linux")
    if data.get("VERSION_ID") and not re.search(r"\d", pretty):
        pretty += " " + data["VERSION_ID"]
    return {"id": did, "like": like, "name": data.get("NAME", "Linux"), "pretty": pretty,
            "version": data.get("VERSION_ID", ""), "variant": data.get("VARIANT_ID", ""),
            "family": family, "immutable": ostree_booted() or did == "nixos",
            "root": os.geteuid() == 0, "pkexec": which("pkexec"), "path": SEARCH_PATH}
