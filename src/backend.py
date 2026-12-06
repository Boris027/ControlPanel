"""Talks to the host system: scanning, previewing and uninstalling programs."""
import json
import os
import subprocess
from dataclasses import dataclass, field

SANDBOXED = os.path.exists("/.flatpak-info")
_HERE = os.path.dirname(os.path.abspath(__file__))


def host(argv):
    """Wrap a command so it runs on the host system, not inside our sandbox."""
    return ["flatpak-spawn", "--host", *argv] if SANDBOXED else list(argv)


def _run(argv, timeout=None):
    return subprocess.run(host(argv), capture_output=True, text=True, timeout=timeout,
                          env=dict(os.environ, LC_ALL="C.UTF-8"))


# ------------------------------------------------------------------ scanning
def scan():
    """Return the list of installed program dicts (see scanner.py)."""
    with open(os.path.join(_HERE, "scanner.py"), encoding="utf-8") as f:
        code = f.read()
    proc = _run(["python3", "-c", code], timeout=300)
    if proc.returncode != 0 and not proc.stdout:
        raise RuntimeError(proc.stderr.strip() or "The system scan failed.")
    return json.loads(proc.stdout)


def locate(items):
    """Where each program is installed and which user data it left. Returns {key: {install, data}}."""
    with open(os.path.join(_HERE, "locator.py"), encoding="utf-8") as f:
        code = f.read()
    payload = json.dumps([{"key": i.key, "source": i.source, "pkg": i.pkg, "name": i.name,
                           "kind": i.kind, "extra": i.extra} for i in items])
    proc = _run(["python3", "-c", code, payload], timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Couldn't locate files.")
    return json.loads(proc.stdout)


def open_path(path, is_dir=True):
    """Show a folder (or the folder holding a file) in the file manager, on the host."""
    subprocess.Popen(host(["xdg-open", path if is_dir else os.path.dirname(path)]),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


_HOME = os.path.expanduser("~")
_HOME_DOT_BLOCKED = {".config", ".local", ".cache", ".var", ".ssh", ".gnupg", ".mozilla", ".pki", ".steam"}


def is_safe_data_path(path):
    """Only ever delete clearly app-specific folders inside the home directory."""
    real = os.path.realpath(path)
    if real != os.path.normpath(path):
        return False
    if not real.startswith(_HOME + os.sep):
        return False
    parts = real[len(_HOME) + 1:].split(os.sep)
    if parts[0] in (".config", ".cache", "snap"):
        return len(parts) == 2
    if parts[0] == ".var":
        return len(parts) == 3 and parts[1] == "app"
    if parts[0] == ".local":
        return len(parts) == 3 and parts[1] in ("share", "state")
    return len(parts) == 1 and parts[0].startswith(".") and parts[0] not in _HOME_DOT_BLOCKED


# ------------------------------------------------------------------- preview
def preview_rpm_removal(packages):
    """Ask dnf what a removal would take with it (no root needed, nothing is changed).

    Returns a list of (package_name, role) where role is 'target', 'dependent' or 'unused'.
    """
    proc = _run(["dnf", "remove", "--assumeno", *packages], timeout=120)
    roles = {"Removing:": "target", "Removing dependent packages:": "dependent",
             "Removing unused dependencies:": "unused"}
    result, role = [], None
    for line in (proc.stdout + "\n" + proc.stderr).splitlines():
        stripped = line.strip()
        if stripped in roles:
            role = roles[stripped]
        elif line.startswith(" ") and role and stripped:
            result.append((stripped.split()[0], role))
        elif not line.startswith(" "):
            if stripped not in roles:
                role = None
    return result


# ----------------------------------------------------------------- uninstall
@dataclass
class Step:
    label: str
    argv: list
    items: list = field(default_factory=list)


@dataclass
class StepResult:
    step: Step
    ok: bool
    output: str


def build_steps(items, data_paths=None):
    """Group the chosen programs into the fewest commands (= fewest password prompts).

    data_paths maps program key -> user-data folders to delete along with it.
    """
    data_paths = data_paths or {}
    steps = []
    fp = {}
    for it in items:
        if it.source == "flatpak":
            fp.setdefault(it.extra["installation"], []).append(it)
    for inst, group in fp.items():
        flag = "--user" if inst == "user" else "--system" if inst == "system" else f"--installation={inst}"
        argv = ["flatpak", "uninstall", "-y", "--noninteractive", flag]
        if any(data_paths.get(g.key) for g in group if not g.extra.get("runtime")):
            argv.append("--delete-data")
        argv += [g.pkg for g in group]
        steps.append(Step(", ".join(g.name for g in group), argv, group))

    rpm = [i for i in items if i.source == "rpm"]
    if rpm:
        steps.append(Step(", ".join(i.name for i in rpm),
                          ["pkexec", "dnf", "remove", "-y", *[i.pkg for i in rpm]], rpm))
    snaps = [i for i in items if i.source == "snap"]
    if snaps:
        steps.append(Step(", ".join(i.name for i in snaps),
                          ["pkexec", "snap", "remove", "--purge", *[i.pkg for i in snaps]], snaps))
    for it in items:
        if it.source == "appimage":
            steps.append(Step(it.name, ["rm", "-f", "--", *it.extra["files"]], [it]))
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


def run_step(step):
    try:
        proc = _run(step.argv)
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return StepResult(step, proc.returncode == 0, out)
    except Exception as exc:
        return StepResult(step, False, str(exc))


def remove_unused_flatpak_runtimes():
    return run_step(Step("Unused Flatpak runtimes",
                         ["flatpak", "uninstall", "--unused", "-y", "--noninteractive"]))
