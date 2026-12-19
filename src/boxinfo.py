#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: everything about Distrobox containers ("boxes") that needs a look at the real system.

Runs like scanner.py. boxes.py prepends PAYLOAD_JSON = '{"mode": …}':
  list                            the container engine and all boxes
  delete    {"name", "home"}      delete what is in the box's own home folder; also the folder itself if the box is gone
  terminal  {"name", "engine", "distrobox", "hint"}   open a terminal window inside the box
Prints one JSON document; {"error": text} if it didn't work.
"""
import json
import os
import pwd
import sys

from pm.base import HOME, ask, query, run, size_of, which
from pm.terminals import open_terminal

ENGINES = ("podman", "docker")  # the order in which Distrobox looks for them


# ------------------------------------------------------------------- boxes
def engine():
    return next((e for e in ENGINES if which(e)), None)


def boxes(eng, sizes=True):
    names = query([eng, "ps", "-a", "--filter", "label=manager=distrobox", "--format", "{{.Names}}"], timeout=120).split()
    if not names:
        return []
    # One that disappears right now makes this fail, but the others are still printed.
    out = run([eng, "inspect", *(["--size"] if sizes else []), "--type", "container", *names], timeout=300)
    found = [describe(c, sizes) for c in json.loads(out or "[]")]
    for b in found:
        b["deletable"] = b["own_home"] and deletable(b["home"], [o["home"] for o in found if o["name"] != b["name"]])
    return sorted(found, key=lambda b: b["name"].lower())


def describe(c, sizes=True):
    """The facts about one container, from the output of "inspect"."""
    env = dict(e.split("=", 1) for e in c["Config"].get("Env") or [] if "=" in e)
    home = os.path.normpath(env.get("HOME") or HOME)
    own = os.path.realpath(home) != os.path.realpath(HOME)
    return {"name": c["Name"].lstrip("/"), "image": c.get("ImageName") or c["Config"].get("Image", ""),
            "running": bool(c["State"].get("Running")), "created": c.get("Created", "")[:10], "size": c.get("SizeRootFs") or 0,
            "home": home, "own_home": own, "home_size": size_of(home) if own and sizes else 0,
            "isolated": (c["Config"].get("Labels") or {}).get("controlpanel.isolated") == "1"}


def deletable(home, others=()):
    """May this home folder of a box be emptied? Only a folder of its own that lies at least two levels below the user's
    home, isn't hidden, isn't reached through a link, and doesn't overlap with the home of another box."""
    home = os.path.normpath(home)
    if not home.startswith(HOME + os.sep):
        return False
    rel = home[len(HOME) + 1:]
    if os.path.realpath(home) != os.path.join(os.path.realpath(HOME), rel):
        return False
    inside = (o + os.sep for o in map(os.path.normpath, others) if o != HOME)
    if any((home + os.sep).startswith(o) or o.startswith(home + os.sep) for o in inside):
        return False
    return len(rel.split(os.sep)) >= 2 and not rel.startswith(".")


def stop(eng, name):
    """Podman stops a box with an open terminal, but reports an error. So what counts is whether it still runs."""
    _code, text = ask([eng, "stop", "-t", "5", name], timeout=120)
    if run([eng, "inspect", "--type", "container", "--format", "{{.State.Running}}", name], timeout=60).strip() != "false":
        raise RuntimeError(text.strip()[-1500:] or f"{name} couldn't be stopped.")


_OPEN_UP = 'find "$1" -xdev -type d ! -perm -u=rwx -exec chmod u+rwx {} \\; 2>/dev/null; '
# As administrator: the box can write into its folder, so the check that it isn't behind a link is made again, by the
# process that deletes, from inside the folder. "find" never follows links below it.
_AS_ROOT = '''cd -P -- "$1" && [ "$(pwd -P)" = "$2" ] || { echo "Refusing to delete $1"; exit 1; }
if [ -n "$3" ]; then exec find . -xdev -mindepth 1 -delete; fi
cd .. && exec find "./${2##*/}" -xdev -delete'''


def delete(name, home):
    """The folder of a box that still exists is only emptied: without it, the box couldn't start."""
    eng = engine()
    found = boxes(eng, sizes=False) if eng else []
    mine = next((b for b in found if b["name"] == name), None)
    if (mine and mine["home"] != os.path.normpath(home)) or not deletable(home, [b["home"] for b in found if b is not mine]):
        raise RuntimeError(f"Refusing to delete {home}")
    if not os.path.isdir(home):
        return
    if mine and mine["running"]:
        stop(eng, name)
    # Files made by the box's administrator belong to another user here; "podman unshare" may delete them.
    # -xdev: something that is mounted in there isn't ours. Without it, folders without write permission are opened up first.
    keep = ["-mindepth", "1"] if mine else []
    argv = ["sh", "-c", _OPEN_UP + 'H=$1; shift; exec find "$H" -xdev "$@" -delete', "sh", home, *keep]
    code, text = ask([eng, "unshare", "find", home, "-xdev", *keep, "-delete"] if eng == "podman" else argv, timeout=1800)
    if code != 0 and os.path.lexists(home) and os.geteuid() != 0 and which("pkexec"):
        # Left are files of the real administrator (made with "sudo" outside the box): ask for the password.
        code, text = ask(["pkexec", "sh", "-c", _AS_ROOT, "sh", home, os.path.realpath(home), "1" if mine else ""],
                         timeout=1800)
    if code != 0:
        raise RuntimeError(text.strip()[-1500:] or "The folder couldn't be deleted.")
    if not mine:
        parent = os.path.dirname(home)
        if parent == f"{HOME}/distrobox" and not os.listdir(parent):  # the folder that we make for all of them
            os.rmdir(parent)


# ---------------------------------------------------------------- terminal
# If the box doesn't start, the window would close before anybody could read why.
ENTER = ('start=$(date +%s); "$1" enter --name "$2" --no-workdir; code=$?; '
         'if [ $code -ne 0 ] && [ $(($(date +%s) - start)) -lt 5 ]; then printf "\\n%s " "$3"; read -r _; fi')


def terminal(p):
    if p["name"] not in query([p["engine"], "ps", "-a", "--format", "{{.Names}}"], timeout=60).split():
        raise RuntimeError(f"There is no box called {p['name']}.")  # Distrobox would make a new one
    return open_terminal(["env", f"DBX_CONTAINER_MANAGER={p['engine']}", "sh", "-c", ENTER, "sh", p["distrobox"], p["name"], p["hint"]])


def main(p):
    if p["mode"] == "terminal":
        return terminal(p)
    if p["mode"] == "delete":
        delete(p["name"], p["home"])
        return {}
    eng = engine()
    # Distrobox also mounts /var/home/<user> wherever that exists (image-based systems like Silverblue), and there is no way around it.
    apart = not os.path.isdir(f"/var/home/{pwd.getpwuid(os.getuid()).pw_name}")
    return {"engine": eng, "boxes": boxes(eng) if eng else [], "nvidia": os.path.exists("/proc/driver/nvidia/version"), "apart": apart}


if __name__ == "__main__":
    try:
        answer = main(json.loads(PAYLOAD_JSON))  # noqa: F821
    except Exception as exc:  # shown to the user
        answer = {"error": str(exc) or type(exc).__name__}
    json.dump(answer, sys.stdout)
