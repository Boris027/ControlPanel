"""Talks to the host system: scanning, previewing and uninstalling programs."""
import glob
import json
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field

from live import NVIDIA_QUERY, parse_nvidia
from pm import formats, registry
from pm.base import EXTRA_PATH, is_safe_data_path  # noqa: F401 (re-exported)

SANDBOXED = os.path.exists("/.flatpak-info")
_HERE = os.path.dirname(os.path.abspath(__file__))


def host(argv):
    """Wrap a command so it runs on the host system, not inside our sandbox."""
    return ["flatpak-spawn", "--host", *argv] if SANDBOXED else list(argv)


# Filled in by scan(): the detected distribution (see pm.base.distro_info) and package managers.
SYSTEM = {"root": False, "pkexec": None}
AVAILABLE = []


def run_on_host(argv, timeout=None, input=None):
    """Run a command on the host with a predictable environment.

    The variables are set by a shell on the host because flatpak-spawn doesn't forward ours: PATH also covers
    per-user tools (cargo, brew, nix…), and output is untranslated so that it can be parsed. Without `input` the
    command gets no stdin, so it fails instead of waiting for an answer nobody can give.
    """
    stdin = {"input": input} if input is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(_wrapped(argv), capture_output=True, encoding="utf-8", errors="replace",
                          timeout=timeout, **stdin)


def _wrapped(argv):
    path = SYSTEM.get("path") or ":".join(EXTRA_PATH)
    wrapper = ["sh", "-c", 'PATH="$PATH:$1" LC_ALL=C.UTF-8 LANGUAGE=; export PATH LC_ALL LANGUAGE; shift; exec "$@"',
               "sh", path]
    return host(wrapper + list(argv))


_loader_cache = {}


def bundle(entry, payload=None):
    """One self-contained script: the `pm` package + an entry script, run with `python3 -` on the host."""
    if entry not in _loader_cache:  # the sources never change while the app runs
        _loader_cache[entry] = _read_bundle(entry)
    code = _loader_cache[entry]
    inject = f"PAYLOAD_JSON = {json.dumps(payload)!r}\n" if payload is not None else ""
    return code[0] + "\n" + inject + code[1]


def _read_bundle(entry):
    sources = {}
    for path in sorted(glob.glob(os.path.join(_HERE, "pm", "*.py"))):
        mod = os.path.basename(path)[:-3]
        if mod != "__init__":
            with open(path, encoding="utf-8") as f:
                sources[mod] = f.read()
    order = ["base"] + [m for m in sources if m not in ("base", "registry")] + ["registry"]
    with open(os.path.join(_HERE, entry), encoding="utf-8") as f:
        main = f.read()
    return _LOADER.format(sources=json.dumps(sources), order=json.dumps(order)), main


_LOADER = """\
import json as _json, sys as _sys, types as _types
_src = _json.loads({sources!r})
_pkg = _types.ModuleType("pm"); _pkg.__path__ = []; _sys.modules["pm"] = _pkg
for _n in {order}:
    _m = _types.ModuleType("pm." + _n); _m.__package__ = "pm"; _sys.modules["pm." + _n] = _m
    setattr(_pkg, _n, _m)
    exec(compile(_src[_n], "pm/" + _n + ".py", "exec"), _m.__dict__)
"""


# ------------------------------------------------------------------ scanning
def scan():
    """Detect the system and its package managers and list what is installed.

    Returns {"items", "system", "managers", "errors"} (see scanner.py) and fills in SYSTEM / AVAILABLE.
    """
    proc = run_on_host(["python3", "-"], timeout=600, input=bundle("scanner.py"))
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.strip() or "The system scan failed.")
    data = json.loads(proc.stdout)
    SYSTEM.clear()
    SYSTEM.update(data["system"])
    AVAILABLE[:] = data["managers"]
    return data


def locate(items):
    """Where each program is installed, which user data it left and how to start it in a terminal.
    Returns {key: {install, data, run}}."""
    payload = [{"key": i.key, "source": i.source, "pkg": i.pkg, "name": i.name,
                           "kind": i.kind, "extra": i.extra} for i in items]
    proc = run_on_host(["python3", "-"], timeout=120, input=bundle("locator.py", payload))
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Couldn't locate files.")
    return json.loads(proc.stdout)


def can_run(p):
    """Is this something to start, not a library or a runtime?"""
    return p.kind == "app" and not p.extra.get("runtime") and not p.extra.get("cask")


def run_program(p, hint, token=""):
    """Start a program on the host. `hint`: what a terminal says when a program without a window has ended.
    Returns None, or what went wrong ("" if there is nothing to start)."""
    it = {"key": p.key, "source": p.source, "pkg": p.pkg, "name": p.name, "kind": p.kind, "extra": p.extra}
    # Without run_on_host(): the program would inherit its environment (English output).
    proc = subprocess.run(host(["python3", "-"]), capture_output=True, encoding="utf-8", errors="replace", timeout=120,
                          input=bundle("runner.py", {"item": it, "hint": hint, "token": token}))
    if proc.returncode != 0 or not proc.stdout:
        return proc.stderr.strip()[-1500:] or "The program couldn't be started."
    return json.loads(proc.stdout).get("error")


def open_path(path, is_dir=True):
    """Show a folder (or the folder holding a file) in the file manager, on the host."""
    subprocess.Popen(host(["xdg-open", path if is_dir else os.path.dirname(path)]),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# -------------------------------------------------------- system information
def system_info(session):
    """Hardware, drivers and system facts (see sysinfo.py). `session`: live.current_session()."""
    proc = run_on_host(["python3", "-"], timeout=90, input=bundle("sysinfo.py", session))
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.strip() or "Couldn't read the system information.")
    return json.loads(proc.stdout)


def nvidia_readings():
    """Current load, temperature and memory of NVIDIA cards: {PCI slot: dict}."""
    return parse_nvidia(run_on_host(NVIDIA_QUERY, timeout=10).stdout)


# ------------------------------------------------------------------- updates
def update_managers():
    """The package managers on this system whose updates we can show."""
    own_updater = ("pacman", "aur") if SYSTEM.get("id") == "steamos" else ()  # its system image isn't pacman's
    return [registry.BY_ID[i] for i in AVAILABLE if registry.BY_ID[i].updates and i not in own_updater]


def can_update_os():
    """Is this an operating system we know how to update? The Updates section is only offered if so."""
    return any(m.updates_os for m in update_managers())


def build_refresh_steps():
    """Commands that download new package lists, for managers where only the administrator may do that."""
    return [Step(m.label, elevate(list(m.refresh_cmd), True)) for m in update_managers() if m.refresh_cmd]


def check_updates(fresh):
    """{"updates": records, "errors": {manager: text}, "restart": bool} (see updates.py)."""
    payload = {"managers": [m.id for m in update_managers()], "system": SYSTEM, "fresh": fresh}
    proc = run_on_host(["python3", "-"], timeout=1800, input=bundle("updates.py", payload))
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.strip() or "The update check failed.")
    return json.loads(proc.stdout)


def complete_selection(items, updates):
    """The updates that will really be installed: where single packages can't be picked, all of that manager."""
    whole = {i.source for i in items if not _manager(i.source).can_pick(SYSTEM)}
    chosen = {i.key for i in items}
    return [u for u in updates if not u.protected and (u.key in chosen or u.source in whole)]


def build_update_steps(items, updates):
    """Commands that install `items`, which are some or all of the available `updates`."""
    steps = []
    for m in registry.MANAGERS:
        group = [i for i in items if i.source == m.id]
        if group:
            everything = len(group) == sum(1 for u in updates if u.source == m.id and not u.protected)
            for argv, done in m.update_steps(group, everything, SYSTEM):
                steps.append(Step(m.label, elevate(argv, m.needs_root(done)), done, update=True, ok_codes=m.ok_codes))
    return steps


def is_silent(step):
    """Can this update run without ever asking for a password?"""
    return step.argv[0] != "pkexec" and not any(i.source == "aur" for i in step.items)


def needs_restart(result):
    """Does this finished update only take full effect after a restart?"""
    return result.ok and _manager(result.step.items[0].source).needs_restart(result.step.items, result.output)


# ------------------------------------------------------- finding new programs
def search_managers():
    """The package managers on this system that new programs can be installed from."""
    return [registry.BY_ID[i] for i in AVAILABLE if registry.BY_ID[i].can_search(SYSTEM)]


def search(manager, words):
    """Records of the programs `manager` (an id) offers for this system that match all `words`."""
    return _ask_catalogue(manager, words=words)["results"]


def browse_managers():
    """The package managers with a catalogue to look through (popular, new…)."""
    return [m for m in search_managers() if m.can_browse(SYSTEM)]


def browse(manager, section, page):
    """One page of a section or category: (records, number of pages)."""
    data = _ask_catalogue(manager, section=section, page=page)
    return data["results"], data["pages"]


def _ask_catalogue(manager, **what):
    proc = run_on_host(["python3", "-"], timeout=900, input=bundle("search.py", dict(what, manager=manager, system=SYSTEM)))
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.strip() or "The search failed.")
    data = json.loads(proc.stdout)
    if data.get("error"):
        raise RuntimeError(data["error"])
    return data


def build_get_steps(p):
    """Commands that install one search result."""
    m = _manager(p.source)
    if not m.can_get(p):
        raise ValueError(f"Unexpected package name: {p.pkg}")
    return [Step(p.name, elevate([*cmd, *names], m.needs_root_install(done, SYSTEM)), done, names)
            for cmd, names, done in m.get_steps(p, SYSTEM)]


def asks_password(p):
    """Will installing this search result ask for the administrator password?"""
    return p.source == "aur" or any(s.argv[0] == "pkexec" for s in build_get_steps(p))


def lacks_flathub():
    """Flatpak works here, but its main source of programs isn't set up (as on a fresh Debian or Ubuntu)."""
    return "flatpak" in AVAILABLE and SYSTEM.get("flathub") is False


def flatpak_sources():
    """Flatpak remotes as [{"name", "title", "url", "installation", "filtered", "unsigned"}]. Also refreshes SYSTEM["flathub"]."""
    proc = run_on_host(["flatpak", "remotes", "--columns=name,title,url,options,filter"], timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Couldn't read the Flatpak sources.")
    out = registry.BY_ID["flatpak"].parse_remotes(proc.stdout)
    SYSTEM["flathub"] = any("dl.flathub.org/repo" in s["url"] for s in out)
    return out


def source_name(url):
    """Name for a source added by address ("https://x.org/foo.flatpakrepo" -> "foo"), or None for an unusable address."""
    m = re.fullmatch(r"https://[A-Za-z0-9.-]+(?::\d+)?/(?:[\w.~%+-]+/)*([\w.~%+-]+)\.flatpakrepo", url, re.A)
    if not m:
        return None
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", m.group(1)).strip("-_")
    if name.lower() in ("", "repo", "index", "flatpak"):  # says nothing: use the server's name
        name = re.sub(r"[^A-Za-z0-9-]+", "-", url.split("/")[2].split(":")[0]).strip("-")
    return name or None


def add_flatpak_source(name, url):
    """Add a remote for this user only (needs no password). Returns the new list of sources."""
    if not source_name(url) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
        raise ValueError("Unusable address")
    if any(s["name"] == name for s in flatpak_sources()):
        raise RuntimeError(f"A source with the name {name} already exists.")
    result = run_step(Step(name, ["flatpak", "remote-add", "--user", name, url]))
    if not result.ok:
        raise RuntimeError(result.output or "The source couldn't be added.")
    # Names, descriptions and icons of its programs. Not every source has them, so a failure doesn't matter.
    run_step(Step(name, ["flatpak", "update", "--user", "--appstream", name]))
    return flatpak_sources()


def remove_flatpak_source(name, installation):
    """Flatpak refuses if something installed comes from it."""
    result = run_step(Step(name, registry.BY_ID["flatpak"].remove_remote_argv(name, installation)))
    if not result.ok:
        raise RuntimeError(result.output or "The source couldn't be removed.")
    return flatpak_sources()


# ------------------------------------------------------------------- preview
def _manager(source):
    return registry.BY_ID[source]


def _norm(name):
    return name.split(":")[0]


def can_clean(items):
    """Can removing these programs also remove the dependencies that nothing else needs?"""
    return any(_manager(i.source).cleans and i.kind != "unused" for i in items)


def preview_removal(items, clean=True):
    """Ask the package managers what else a removal would take along (nothing is changed).

    Returns [(package_name, role)] for packages beyond the chosen ones (role 'dependent' or 'unused'),
    or None if a preview could not be produced.
    """
    extras, ok = [], True
    for source in dict.fromkeys(i.source for i in items):
        m = _manager(source)
        group = [i for i in items if i.source == source]
        argv = m.preview_argv(group, clean) if m.preview_supported else None
        if not argv:
            continue
        try:
            proc = run_on_host(argv, timeout=120)
        except Exception:
            ok = False
            continue
        chosen = {_norm(m.pkg_name(i)) for i in group}
        parsed = m.parse_preview(proc.stdout + "\n" + proc.stderr)
        if not parsed and proc.returncode != 0:
            ok = False
        extras += [(n, r) for n, r in parsed if r != "target" and _norm(n) not in chosen]
    return extras if ok else None


# ----------------------------------------------------------------- uninstall
@dataclass
class Step:
    label: str
    argv: list
    items: list = field(default_factory=list)
    names: list = field(default_factory=list)  # install steps: the package name of each item
    update: bool = False
    ok_codes: tuple = (0,)


@dataclass
class StepResult:
    step: Step
    ok: bool
    output: str
    done: list  # the items that were really removed / installed


def elevate(argv, root):
    return ["pkexec", *argv] if root and not SYSTEM.get("root") else argv


def needs_root(items):
    """True if removing these will ask for the administrator password."""
    if SYSTEM.get("root"):
        return False
    return any(_manager(s).needs_root([i for i in items if i.source == s]) for s in {i.source for i in items})


def build_steps(items, data_paths=None, clean=True):
    """Group the chosen programs into the fewest commands (one password prompt per command that needs root).

    data_paths maps program key -> user-data folders to delete along with it.
    clean: also remove the dependencies that nothing else needs (see build_clean_steps() for the rest of it).
    """
    steps = []
    for m in registry.MANAGERS:
        group = [i for i in items if i.source == m.id]
        if not group:
            continue
        for argv, done in m.steps(group, data_paths or {}, clean):
            steps.append(Step(", ".join(i.name for i in done), elevate(argv, m.needs_root(done)), done))
    return steps


def build_clean_steps(items):
    """Commands that remove the dependencies which nothing needs any more, now that `items` are gone. Only for the package
    managers that don't do it during the removal."""
    steps = []
    for m in registry.MANAGERS:
        group = [i for i in items if i.source == m.id and i.kind != "unused"]
        steps += [Step(m.label, elevate(argv, root)) for argv, root in (m.clean_steps(group) if group else [])]
    return steps


def build_data_step(items, data_paths):
    """Final step: delete leftover user data of programs that were removed (not Flatpak: it does it itself)."""
    paths = []
    for it in items:
        if it.source == "flatpak":
            continue
        paths += [p for p in data_paths.get(it.key, []) if is_safe_data_path(p)]
    if not paths:
        return None
    return Step("leftover data", ["rm", "-rf", "--", *dict.fromkeys(paths)], [])


# Checked right before deleting: a program that is open would write its old settings again.
_RESET = ('if flatpak ps --columns=application | grep -Fxq -e "$1"; then echo RUNNING; exit 3; fi; '
          'exec rm -rf -- "$2"')


def can_reset(p):
    """Can the data of this installed program be deleted on its own? Not our own: we are running."""
    return p.kind == "app" and p.pkg != os.environ.get("FLATPAK_ID") and _manager(p.source).can_reset(p)


def reset_info(p):
    """({"path", "size"} of its data folder or None, is the program open?)"""
    data = locate([p])[p.key]["data"]
    running = run_on_host(["flatpak", "ps", "--columns=application"], timeout=30).stdout.split()
    return (data[0] if data else None), p.pkg in running


def reset(p, path):
    """Delete the program's data folder, so that it starts like the first time. False: it is open, nothing was deleted."""
    if not can_reset(p) or not is_safe_data_path(path) or os.path.basename(path) != p.pkg:
        raise ValueError(f"Refusing to delete {path}")
    proc = run_on_host(["sh", "-c", _RESET, "sh", p.pkg, path])
    if proc.returncode == 3 and proc.stdout.strip() == "RUNNING":
        return False
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip() or "The folder couldn't be deleted.")
    return True


_COLOURS = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _stream(argv, on_line):
    """Like run_on_host(), but hands over the output while the command is still running."""
    with subprocess.Popen(_wrapped(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace", bufsize=1) as proc:
        lines = []
        for line in proc.stdout:  # progress bars end in "\r", which counts as a new line here
            line = _COLOURS.sub("", line).rstrip()
            if line:
                lines.append(line)
                on_line(line)
                del lines[:-5000]
    return subprocess.CompletedProcess(argv, proc.returncode, "\n".join(lines), "")


def run_step(step, on_line=None):
    if step.argv[0] == "pkexec" and not SYSTEM.get("pkexec"):
        return StepResult(step, False, "Administrator rights are needed but pkexec (polkit) is not installed. "
                                       "Use a terminal instead.", [])
    try:
        proc = _stream(step.argv, on_line) if on_line else run_on_host(step.argv)
    except Exception as exc:
        return StepResult(step, False, str(exc), [])
    out = _COLOURS.sub("", proc.stdout + "\n" + proc.stderr).strip()
    ok = proc.returncode in step.ok_codes
    if ok and not step.names and not step.update and step.items and _manager(step.items[0].source).refused(out):
        ok = False
    done = step.items if ok else []
    if not ok and step.names:  # an install that fell back to one by one reports which names failed
        failed = {line[len(_FAILED):] for line in out.splitlines() if line.startswith(_FAILED)}
        if failed:
            done = [i for i, name in zip(step.items, step.names) if name not in failed]
    return StepResult(step, ok, out, done)


def remove_unused_flatpak_runtimes():
    return run_step(Step("Unused Flatpak runtimes",
                         ["flatpak", "uninstall", "--unused", "-y"]))  # the desktop may ask for the password


# ------------------------------------------------------------- package files
def inspect_file(path):
    """What a package file is and what installing it would change: {"path", "format", "manager", "info"…} (see package.py)."""
    proc = run_on_host(["python3", "-"], timeout=900, input=bundle("package.py", {"path": path}))
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.strip() or "The file couldn't be read.")
    data = json.loads(proc.stdout)
    if not SYSTEM.get("path"):  # the window was just opened with this file, and the scan takes longer
        SYSTEM.update(data["system"])
    return data


def build_file_steps(data, item):
    """Commands that install a file which inspect_file() has described. `item`: the Program that stands for it."""
    info, steps = data["info"], []
    for n in info["needs"]:
        if n.get("manager") and n["status"] == "install":  # from another package manager than the file's own
            m = _manager(n["manager"])
            steps.append(Step(n["name"], elevate([*m.install_cmd, n["name"]], m.root)))
    return steps + [Step(item.name, elevate(argv, root), [item], update=True)
                    for argv, root in _manager(data["manager"]).file_steps(data["path"], info, SYSTEM)]


def file_types(mode, previous=None):
    """Ask if package files are opened with this app ("status"), or change it ("on", "off"). See filetypes.py."""
    payload = {"mode": mode, "app": "dev.controlpanel.Programs.desktop", "types": formats.mime_types(AVAILABLE),
               "previous": previous or {}}
    proc = run_on_host(["python3", "-"], timeout=30, input=bundle("filetypes.py", payload))
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.strip() or "The file types couldn't be changed.")
    return json.loads(proc.stdout)


# ------------------------------------------------------------ Nobara's updater
def can_repair():
    """Is this Nobara, with an updater that can repair a failed update?"""
    return "rpm" in AVAILABLE and bool(SYSTEM.get("nobara_repair"))


def build_repair_step(action):
    if action not in ("retry-update", "repair"):
        raise ValueError(action)
    return Step(f"nobara-sync {action}", elevate(["nobara-sync", action], True), update=True)


def repair_needs_restart(result):
    return result.ok and _manager("rpm").needs_restart([], result.output)


def update_report():
    """What Nobara's updater wrote about the last update that failed."""
    proc = run_on_host(["nobara-sync", "recovery-report"], timeout=60)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip() or "The report couldn't be read.")
    return proc.stdout.strip()


# ------------------------------------------------------------- export / import
def _transfer(payload, timeout):
    proc = run_on_host(["python3", "-"], timeout=timeout, input=bundle("transfer.py", payload))
    if not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or "The operation failed.")
    data = json.loads(proc.stdout)
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(data["error"])
    return data


def exportable(p):
    """Worth listing in an export file? (Some can only be reinstalled by hand, but their data can be saved.)"""
    return not p.protected and p.kind in ("app", "package")


def export_bundle(items, with_data, path):
    items = [{"source": i.source, "pkg": i.pkg, "name": i.name, "version": i.version, "kind": i.kind,
              "summary": i.summary, "extra": i.extra} for i in items]
    return _transfer({"mode": "export", "items": items, "with_data": with_data, "path": path}, None)


def inspect_bundle(path):
    """The manifest of an export file, with `entries` as Entry objects."""
    manifest = _transfer({"mode": "inspect", "path": path}, 300)
    manifest["entries"] = [Entry(n, e["source"], e["pkg"], e["name"], e["version"], e["extra"], e["data"],
                                 e["data_size"], e["files"]) for n, e in enumerate(manifest["entries"])]
    return manifest


def restore_bundle(path, data, files):
    """Put back the data folders / program files of the entries with these numbers."""
    return _transfer({"mode": "restore", "path": path, "data": data, "files": files}, None)


@dataclass
class Entry:
    """One program in an export file. Has the attributes of a Program that install_steps() needs."""
    index: int
    source: str
    pkg: str
    name: str
    version: str
    extra: dict
    data: list
    data_size: int
    files: list
    status: str = ""


def set_import_status(entries, programs):
    """Set entry.status: 'installed', 'file' (AppImage inside the export), 'install', 'manual' or 'unavailable'."""
    have = set()
    for p in programs:
        if p.kind != "unused":
            have.add((p.source, p.pkg))
            if p.extra.get("package"):
                have.add((p.source, p.extra["package"]))
    for e in entries:
        m = registry.BY_ID.get(e.source)
        if (e.source, e.pkg) in have or (e.extra.get("package") and (e.source, str(e.extra["package"])) in have):
            e.status = "installed"
        elif e.source == "appimage" and e.files:
            e.status = "file"
        elif m is None or e.source not in AVAILABLE:
            e.status = "unavailable"
        else:
            e.status = "install" if m.can_install(e) else "manual"


_FAILED = "@@FAILED "


def _install_argv(cmd, names):
    """Install everything in one transaction; if that fails (one unknown name is enough), try one by one."""
    if len(names) == 1:
        return [*cmd, *names]
    c = shlex.join(cmd)
    script = (f'{c} "$@" && exit 0\nrc=0\n'
              f'for p in "$@"; do {c} "$p" || {{ echo; echo "{_FAILED}$p"; rc=1; }}; done\nexit $rc')
    return ["sh", "-c", script, "sh", *names]


def build_install_steps(entries):
    """Commands that install the entries with status 'install', grouped per manager."""
    steps = []
    for m in registry.MANAGERS:
        group = [e for e in entries if e.source == m.id and e.status == "install"]
        if not group:
            continue
        for cmd, names, done in m.install_steps(group, SYSTEM):
            argv = elevate(_install_argv(cmd, names), m.needs_root_install(done, SYSTEM))
            steps.append(Step(", ".join(e.name for e in done), argv, done, names))
    return steps
