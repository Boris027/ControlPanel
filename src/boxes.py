# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Distrobox: other Linux distributions in containers ("boxes"), used by the window and the background service. No GTK.

Distrobox itself is part of our Flatpak; only the container engine (Podman or Docker) belongs to the system. Its scripts
have to run on the host, and every box has them mounted, so they need a place there that never moves: our data folder.
What needs a look at the host is in boxinfo.py.
"""
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass

from gi.repository import GLib

import backend
import state
from i18n import N_
from pm import registry

BUNDLED = "/app/share/distrobox"
# id of a distribution: (name, colour of its tile), in the order in which they are offered. Others that distros.py finds come last.
KNOWN = {
    "fedora": ("Fedora", "blue"), "ubuntu": ("Ubuntu", "orange"), "debian": ("Debian", "pink"), "arch": ("Arch Linux", "teal"),
    "opensuse": ("openSUSE Tumbleweed", "green"), "almalinux": ("AlmaLinux", "purple"), "rockylinux": ("Rocky Linux", "green"),
    "centos": ("CentOS", "purple"), "alpine": ("Alpine Linux", "blue"), "kali": ("Kali Linux", "purple"),
    "void": ("Void Linux", "green"), "amazonlinux": ("Amazon Linux", "orange"), "wolfi": ("Wolfi", "pink"),
}
# [(version, address)]. These have one image that is always current:
ROLLING = {
    "opensuse": [("", "registry.opensuse.org/opensuse/distrobox:latest")],
    "kali": [("", "docker.io/kalilinux/kali-rolling:latest")],
    "void": [("", "ghcr.io/void-linux/void-glibc-full:latest")],
}
# The versions of the others are looked up (distros.py). Only until that worked once:
FIRST = {
    "fedora": [("", "registry.fedoraproject.org/fedora-toolbox:latest")],
    "ubuntu": [("26.04 LTS", "quay.io/toolbx/ubuntu-toolbox:26.04"), ("24.04 LTS", "quay.io/toolbx/ubuntu-toolbox:24.04")],
    "arch": [("", "quay.io/toolbx/arch-toolbox:latest")],
    **{i: [("", f"quay.io/toolbx-images/{i}-toolbox:latest")] for i in ("debian", "almalinux", "rockylinux", "alpine")},
}
LOOK_AGAIN = 6 * 3600
NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,59}"
IMAGE = r"[a-z0-9][A-Za-z0-9_./:@-]*"


@dataclass
class Box:
    name: str
    image: str
    running: bool
    created: str
    size: int
    home: str
    own_home: bool
    home_size: int
    deletable: bool  # its home folder is its own, and safe to delete
    isolated: bool = False  # made by create_step(isolated=True): it can't see the user's files

    @property
    def system(self):
        """(name of the distribution, tile colour)"""
        found = distro_of(self.image)
        tag = self.image.rsplit(":", 1)[1] if ":" in self.image.split("/")[-1] else ""
        if found not in KNOWN:
            return self.image.split("/")[-1], "teal"
        name, colour = KNOWN[found]
        version = "" if tag == "latest" or found in ROLLING else re.sub("^stream", "Stream ", tag)
        return f"{name} {version}".strip(), colour


@dataclass
class Distro:
    id: str
    versions: list  # [(version, address)], the newest first; the version is "" if there is only one

    @property
    def title(self):
        return KNOWN[self.id][0] if self.id in KNOWN else self.id.capitalize()


def distro_of(image):
    """"quay.io/toolbx/ubuntu-toolbox:26.04" -> "ubuntu" (a key of KNOWN, or whatever else the image is called)"""
    name = re.sub(r"-(toolbox|rolling|glibc-full)$", "", image.split("/")[-1].split(":")[0].split("@")[0])
    return {"distrobox": "opensuse"}.get(name, name)


# ----------------------------------------------------------- distributions
def _catalogue_path():
    return os.path.join(GLib.get_user_data_dir(), "distributions.json")


def _read_catalogue():
    """(when it was read, {id: versions})"""
    try:
        with open(_catalogue_path(), encoding="utf-8") as f:
            data = json.load(f)
        return float(data["time"]), _valid(data["distros"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return 0, {}


def _valid(distros):
    """What can be used of an answer; none of it was written by us."""
    out = {}
    for name, versions in distros.items():
        good = [(str(v), image) for v, image in versions if is_image(image)]
        if good and re.fullmatch(r"[a-z0-9]+", name):
            out[name] = good
    return out


def distros():
    """What a box can be made from, as far as we know without asking: [Distro]."""
    found = {**(_read_catalogue()[1] or FIRST), **ROLLING}
    order = list(KNOWN)
    return [Distro(i, found[i]) for i in sorted(found, key=lambda i: (order.index(i) if i in KNOWN else len(order), i))]


def distros_due():
    return not 0 <= time.time() - _read_catalogue()[0] < LOOK_AGAIN


def look_for_distros():
    """Ask the servers for new versions. Whatever can't be reached stays as it was."""
    proc = backend.run_on_host([backend.host_python(), "-"], timeout=300, input=backend.bundle("distros.py"))
    answer = _answer(proc)
    found, failed = _valid(answer["distros"]), answer["failed"]
    if not found:
        raise RuntimeError("The distributions couldn't be looked up.")
    for name, versions in (_read_catalogue()[1] or FIRST).items():
        if name in failed or "toolbox" in failed:
            found.setdefault(name, versions)
    # With something missing, ask again next time.
    os.makedirs(GLib.get_user_data_dir(), exist_ok=True)
    state.write(_catalogue_path(), json.dumps({"time": 0 if failed else time.time(), "distros": found}))


# --------------------------------------------------------------- distrobox
def folder():
    return os.path.join(GLib.get_user_data_dir(), "distrobox")


def script():
    """Path of the distrobox program on the host: our copy, or the system's if that is newer (it is updated with the system).
    Ours is put in place anyway, since boxes made with it use its files. None: run from source, and there is none."""
    proc = backend.run_on_host(["sh", "-c", 'P=$(command -v distrobox) && echo "$P" && "$P" version'], timeout=30)
    lines = proc.stdout.splitlines()
    system = lines[0].strip() if lines and lines[0].startswith("/") else None
    if not os.path.isdir(BUNDLED):
        return system
    _deploy(BUNDLED, folder())
    ours = os.path.join(folder(), "distrobox")
    if system and newer(version_of("\n".join(lines[1:])), bundled_version()):
        return system
    return ours


def version_of(text):
    """(1, 8, 2, 6) from "distrobox: 1.8.2.6" or 'version="1.8.2.6"', else ()."""
    m = re.search(r"""(?:distrobox:\s*|^version=["']?)(\d+(?:\.\d+)*)""", text, re.M)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def bundled_version():
    try:
        with open(os.path.join(BUNDLED, "distrobox"), encoding="utf-8", errors="replace") as f:
            return version_of(f.read(4096))
    except OSError:
        return ()


def newer(a, b):
    return bool(a) and a > b


def _deploy(source, target):
    """Copy what has changed. Each file is replaced at once, and running boxes keep the old one."""
    os.makedirs(target, exist_ok=True)
    for name in os.listdir(source):
        new, old = os.path.join(source, name), os.path.join(target, name)
        with open(new, "rb") as f:
            data = f.read()
        try:
            with open(old, "rb") as f:
                if f.read() == data and os.access(old, os.X_OK):
                    continue
        except OSError:
            pass
        temp = f"{old}.{os.getpid()}"
        with open(temp, "wb") as f:
            f.write(data)
        os.chmod(temp, 0o755)
        os.replace(temp, old)


# --------------------------------------------------------------- questions
def _ask(payload, timeout=600):
    proc = backend.run_on_host([backend.host_python(), "-"], timeout=timeout, input=backend.bundle("boxinfo.py", payload))
    return _answer(proc)


def _answer(proc):
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.strip() or "The boxes couldn't be read.")
    data = json.loads(proc.stdout)
    if data.get("error"):
        raise RuntimeError(data["error"])
    return data


def load():
    """{"engine": "podman", "docker" or None, "distrobox": path or None, "boxes": [Box], "nvidia": bool, "apart": bool}
    "apart": an isolated box really can't see the user's files (not on systems with /var/home, see boxinfo.py)."""
    path = script()  # first: boxes can't even be started if their scripts are missing
    data = _ask({"mode": "list"})
    return dict(data, distrobox=path, boxes=[Box(**b) for b in data["boxes"]])


def check_name(name, boxes):
    """What is wrong with the name of a new box (marked for translation), or None."""
    if not re.fullmatch(NAME, name, re.A):
        return N_("Use only letters, digits, “-”, “_” and “.”, and start with a letter or digit.")
    if any(b.name.lower() == name.lower() for b in boxes):
        return N_("There already is a box with this name.")
    return None


def is_image(address):
    return re.fullmatch(IMAGE, address, re.A) is not None


def suggest_name(image, boxes):
    """A free name for a box of this image: "debian", "debian-2"…"""
    name = re.sub(r"[^A-Za-z0-9_.-]", "", distro_of(image)).lstrip("_.-")[:50] or "box"
    number, out = 2, name
    while check_name(out, boxes):
        out, number = f"{name}-{number}", number + 1
    return out


def home_for(name):
    return os.path.join(GLib.get_home_dir(), "distrobox", name)


# ---------------------------------------------------------------- commands
_START = 'D=$1; E=$2; N=$3; export DBX_CONTAINER_MANAGER="$E" DBX_NON_INTERACTIVE=1; '
_EXISTS = '"$E" inspect --type container --format "{{.State.Running}}" "$N" 2>/dev/null'
# Ubuntu since 26.10 (and Debian one day): a package wants to change the owner of the computer's TPM chip, which a box may not do, and
# then the whole setup fails. An empty file of the same name in /etc switches that off. No quotes: Distrobox evaluates it.
_HOOK = ("if [ -d /etc/apt ]; then mkdir -p /etc/tmpfiles.d; "
         "ln -sf /dev/null /etc/tmpfiles.d/tpm-udev.conf; ln -sf /dev/null /etc/tmpfiles.d/tpm2-tss-fapi.conf; fi")
# An isolated box ($X): Distrobox always mounts $HOME into a box, even with --home, and the whole computer under /run/host. So it is
# made with HOME set to the box's own folder (that is what gets mounted), and empty folders cover the user's home folder and drives
# under /run/host. Only the folders for launchers and icons are let through, so that distrobox-export can still add programs to the
# menu (it writes to /run/host$DISTROBOX_HOST_HOME, icons sometimes to $DISTROBOX_HOST_HOME, and commands to the box's own
# ~/.local/bin). The flags are evaluated by Distrobox, hence the strict check of the paths.
_APART = """  R=$(realpath "$HOME") && U=$(id -un) || exit 1
  for p in "$R" "$H" "$U"; do
    case $p in ""|*[!A-Za-z0-9._/@+-]*) echo "A box can't be kept apart from a home folder whose path contains “$p”."; exit 1;; esac
  done
  mkdir -p "$H" "$R/.local/share/applications" "$R/.local/share/icons" || exit 1
  # Podman would copy what is there into the empty folder. The box must be able to walk through it to the folders let through.
  C=,tmpfs-mode=0755,notmpcopyup; case ${E##*/} in docker*) C=,tmpfs-mode=0755 ;; esac
  A="--label controlpanel.isolated=1 --env DISTROBOX_HOST_HOME=$R --env DISTROBOX_EXPORT_PATH=$H/.local/bin"
  A="$A --mount type=tmpfs,destination=/run/host$R$C"
  for d in "/run/media/$U" /media /mnt; do [ -d "$d" ] && A="$A --mount type=tmpfs,destination=/run/host$d$C"; done
  for d in applications icons; do A="$A --volume $R/.local/share/$d:/run/host$R/.local/share/$d"; done
  A="$A --volume $R/.local/share/icons:$R/.local/share/icons"  # distrobox-export uses this path too
  set -- "$@" --additional-flags "$A"
"""
# The first start sets the box up, which takes a while; better now than in the first terminal.
_CREATE = _START + f"""I=$4; H=$5; V=$6; X=$7
if {_EXISTS} >/dev/null; then echo "There already is a box called $N."; exit 1; fi
# Distrobox would use an image that is here already, however old it is. Without a connection, that is fine.
"$E" pull "$I" || "$E" image inspect "$I" >/dev/null 2>&1 || exit 1
set -- --yes --no-entry --image "$I" --name "$N" --pre-init-hooks "{_HOOK}"
# Launchers that are exported from the box start it with this path; Distrobox would write "distrobox-enter", which may not be installed.
P=$(dirname "$D")/distrobox-enter
case $P in *[!A-Za-z0-9._/@+-]*) ;; *) set -- "$@" --additional-flags "--env DISTROBOX_ENTER_PATH=$P" ;; esac
if [ -n "$X" ]; then
{_APART}elif [ -n "$H" ]; then
  set -- "$@" --home "$H"
fi
[ -z "$V" ] || set -- "$@" --nvidia
if [ -n "$X" ]; then
  # Podman and Docker find their containers and settings through HOME: those stay where they are.
  O=$HOME
  HOME=$H XDG_DATA_HOME=${{XDG_DATA_HOME:-$O/.local/share}} XDG_CONFIG_HOME=${{XDG_CONFIG_HOME:-$O/.config}} \
    XDG_CACHE_HOME=${{XDG_CACHE_HOME:-$O/.cache}} DOCKER_CONFIG=${{DOCKER_CONFIG:-$O/.docker}} "$D" create "$@"
else
  "$D" create "$@"
fi && {_EXISTS} >/dev/null || exit 1
"$D" enter --name "$N" --no-workdir --no-tty -- true && exit 0
# Distrobox only says that "an error occurred"; the reason is in the log of the box (lines with "+" are commands).
echo; "$E" logs --tail 80 "$N" 2>&1 | grep -v "^+" | tail -n 20
exit 1
"""
# Distrobox would ask to create a box that doesn't exist (any more). One that wasn't in use is stopped again.
_UPDATE = _START + f"""
WAS=$({_EXISTS}) || {{ echo "There is no box called $N."; exit 1; }}
"$D" upgrade "$N"; CODE=$?
if [ "$WAS" != true ] && [ "$("$E" inspect --type container --format '{{{{len .ExecIDs}}}}' "$N" 2>/dev/null)" = 0 ]; then
  "$E" stop -t 5 "$N" >/dev/null
fi
exit $CODE
"""
# Podman reports an error if a terminal was open in the box, although it did stop it.
_STOP = _START + f"""
"$E" stop -t 5 "$N"
[ "$({_EXISTS})" = false ]
"""
# "distrobox rm" reports success even if there was nothing. The image stays if anything else uses it. Its address may belong to
# a newer one by now, so it is deleted by its id; by its address only if that still means the same one (and others do too).
_REMOVE = _START + f"""I=$4
{_EXISTS} >/dev/null || {{ echo "There is no box called $N."; exit 1; }}
OLD=$("$E" inspect --type container --format '{{{{.Image}}}}' "$N")
"$D" rm --force "$N"
if {_EXISTS} >/dev/null; then exit 1; fi
if [ -n "$I" ] && [ -n "$OLD" ] && ! "$E" image rm "$OLD"; then
  [ "$("$E" image inspect --format '{{{{.Id}}}}' "$I" 2>/dev/null)" != "$OLD" ] || "$E" image rm "$I" || true
fi
"""


# Installing a package file in a box: the distributions whose package manager takes a file of a format, the one for a new box first
# (most .deb files that are offered for download are made for Ubuntu).
FOR_FORMAT = {"deb": ("ubuntu", "debian", "kali"), "rpm": ("fedora", "almalinux", "rockylinux", "centos", "amazonlinux", "opensuse"),
              "pacman": ("arch",), "apk": ("alpine",), "xbps": ("void",)}
# Runs inside the box, with the file as $1: installs it with the box's package manager and puts the launchers that came with it
# into the menu of the computer ("@@EXPORTED name"). The file is in a home folder that the box sees, or under /run/host. The launchers
# start the box with $2, the computer's distrobox-enter (Distrobox would write "distrobox-enter", which may not be installed), and
# the flags $3.
_IN_BOX = r"""F=$1
[ -r "$F" ] || F=/run/host$1
[ -r "$F" ] || { echo "The box can't read $1."; exit 1; }
S="sudo -n"; [ "$(id -u)" = 0 ] && S=
A=/usr/share/applications
BEFORE=$(ls "$A" 2>/dev/null)
if command -v apt-get >/dev/null 2>&1; then
  $S apt-get update -q; $S env DEBIAN_FRONTEND=noninteractive apt-get install -y "$F"
elif command -v dnf >/dev/null 2>&1; then $S dnf install -y "$F"
elif command -v zypper >/dev/null 2>&1; then $S zypper --non-interactive install --allow-unsigned-rpm "$F"
elif command -v pacman >/dev/null 2>&1; then $S pacman -U --noconfirm "$F"
elif command -v apk >/dev/null 2>&1; then $S apk add --allow-untrusted "$F"
elif command -v xbps-install >/dev/null 2>&1; then
  R=$(mktemp -d) && cp "$F" "$R/" && xbps-rindex -a "$R"/*.xbps &&
  P=$(xbps-uhelper getpkgname "$(basename "$F" | sed 's/\.[^.]*\.xbps$//')") && $S xbps-install -Sy --repository "$R" "$P"
else
  echo "This box has no package manager for this file."; false
fi || exit 1
ls "$A" 2>/dev/null | while read -r f; do
  case $f in *.desktop) ;; *) continue ;; esac
  printf '%s\n' "$BEFORE" | grep -Fxq -e "$f" && continue
  DISTROBOX_ENTER_PATH=${2:-distrobox-enter} distrobox-export --app "${f%.desktop}" ${3:+--enter-flags "$3"} >/dev/null 2>&1 &&
    echo "@@EXPORTED ${f%.desktop}"
done
exit 0
"""
# An isolated box can't see the file: it is copied into the box's home folder ($P) for the time of the installation.
_INSTALL_FILE = _START + f"""F=$4; P=$5
{_EXISTS} >/dev/null || {{ echo "There is no box called $N."; exit 1; }}
if [ -n "$P" ]; then
  T=$(mktemp -d "$P/.controlpanel-install.XXXXXX") || exit 1
  trap 'rm -rf "$T"' EXIT
  cp "$F" "$T/" || exit 1
  F=$T/$(basename "$F")
fi
"$D" enter --name "$N" --no-workdir --no-tty -- sh -s "$F" "$(dirname "$D")/distrobox-enter" "${{P:+--no-workdir}}" <<'CONTROLPANEL_IN_BOX'
""" + _IN_BOX + "CONTROLPANEL_IN_BOX\n"


def box_for(fmt, found, catalogue):
    """Where a file of format `fmt` can be installed: (a box of a fitting distribution, None), else (None, the image for a new
    one), else (None, None). `found`: [Box]; `catalogue`: distros()."""
    ids = FOR_FORMAT.get(fmt, ())
    fitting = [b for b in found if distro_of(b.image) in ids]
    if fitting:
        return min(fitting, key=lambda b: (not b.isolated, not b.running, ids.index(distro_of(b.image)))), None
    for d in sorted((d for d in catalogue if d.id in ids), key=lambda d: ids.index(d.id)):
        lts = [image for version, image in d.versions if "LTS" in version]
        return None, (lts or [d.versions[0][1]])[0]
    return None, None


def install_file_step(info, name, path, isolated_home=""):
    """Install a package file in the box `name`, with its package manager, and add its launchers to the menu. For an isolated box,
    `isolated_home` is its home folder."""
    for p in filter(None, (path, isolated_home)):
        if not os.path.isabs(p) or "\n" in p:
            raise ValueError(f"Unexpected path: {p}")
    return _step(_INSTALL_FILE, info, name, path, isolated_home)


def exported(output):
    """The launchers that install_file_step() added to the menu."""
    return [line[len("@@EXPORTED "):] for line in output.splitlines() if line.startswith("@@EXPORTED ")]


def _step(code, info, name, *more):
    if not re.fullmatch(NAME, name, re.A):
        raise ValueError(f"Unexpected name: {name}")
    return backend.Step(name, ["sh", "-c", code, "sh", info["distrobox"], info["engine"], name, *more])


def create_step(info, name, image, home="", nvidia=False, isolated=False):
    """A new box. With `home`, a folder of its own is its home; `isolated` (needs `home`) also hides the user's files from it."""
    if not is_image(image):
        raise ValueError(f"Unexpected address: {image}")
    if isolated and not home:
        raise ValueError("An isolated box needs a home folder of its own")
    return _step(_CREATE, info, name, image, home, "1" if nvidia else "", "1" if isolated else "")


def update_steps(info, boxes):
    return [_step(_UPDATE, info, b.name) for b in boxes]


def remove_step(info, box, image):
    """`image`: also delete the image it was made from, if nothing else needs it."""
    return _step(_REMOVE, info, box.name, box.image if image else "")


def stop_step(info, box):
    return _step(_STOP, info, box.name)


def engine_step():
    """Command that installs Podman with the package manager of this system, or None."""
    m = next((registry.BY_ID[i] for i in backend.AVAILABLE if registry.BY_ID[i].system and registry.BY_ID[i].install_cmd), None)
    return m and backend.Step("Podman", backend.elevate([*m.install_cmd, "podman"], m.root))


def delete_data(box):
    """Empty the home folder of a box, or delete it if the box is gone. boxinfo.py checks again that this is allowed."""
    _ask({"mode": "delete", "name": box.name, "home": box.home}, timeout=1900)


def open_terminal(info, name, hint):
    """Open a terminal window in a box. Returns the name of the terminal, or None and what went wrong."""
    # Without run_on_host(): its environment (English output) would end up in the terminal.
    proc = subprocess.run(backend.host([backend.host_python(), "-"]), capture_output=True, encoding="utf-8", errors="replace", timeout=90,
                          input=backend.bundle("boxinfo.py", {"mode": "terminal", "name": name, "engine": info["engine"],
                                                              "distrobox": info["distrobox"], "hint": hint}))
    answer = _answer(proc)
    return answer["terminal"], answer.get("problem", "")


def terminal_command(info, name):
    """What to type in a terminal to get into a box."""
    path = info["distrobox"].replace(GLib.get_home_dir() + "/", "~/", 1)
    return f"{path} enter {name}"


def update_all(on_step=lambda _name: None):
    """For the background service. Returns (number of updated boxes, error texts)."""
    info = load()
    results = []
    for step in update_steps(info, info["boxes"]) if info["engine"] and info["distrobox"] else []:
        on_step(step.label)
        results.append(backend.run_step(step))
    return sum(r.ok for r in results), [f"{r.step.label}: {r.output[-1500:]}" for r in results if not r.ok]
