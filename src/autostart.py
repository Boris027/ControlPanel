#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: what starts when the user logs in, and scripts that run when they log out.

backend.py prepends PAYLOAD_JSON: {"mode": "list"}, {"mode": "launchers"}, {"mode": "app", "id": desktop file},
{"mode": "script", "when": "login" or "logout", "path"}, {"mode": "switch", "id", "on"} or {"mode": "remove", "id"};
all may have "desktop", the value of XDG_CURRENT_DESKTOP.
"launchers" prints {"apps": […]}, all others {"entries": [entry()], "logout": can scripts run at logout?}.

At login: freedesktop.org's Autostart specification (~/.config/autostart), which every desktop follows. At logout there is no such
standard. With systemd it is a service of the user that stops together with the graphical session, elsewhere a small script that
waits for the end of the session (elogind).
"""
import json
import os
import re
import shlex
import sys

from pm.base import HOME, ask, find_icon, parse_desktop, read_text, real_path, which

CONFIG = os.environ.get("XDG_CONFIG_HOME") or f"{HOME}/.config"
AUTOSTART = f"{CONFIG}/autostart"
UNITS = f"{CONFIG}/systemd/user"
HELPERS = (os.environ.get("XDG_DATA_HOME") or f"{HOME}/.local/share") + "/controlpanel"
PREFIX = "controlpanel-"
OWN = "dev.controlpanel.Programs.Service.desktop"  # has its own switch in the Preferences
DESKTOP = os.environ.get("XDG_CURRENT_DESKTOP", "")
OFF = {"Hidden": "true", "X-GNOME-Autostart-enabled": "false"}


def entry(eid, kind, name, on, detail="", icon=None, missing=False, system=False):
    """kind: app, login or logout. system: comes from the distribution, so it can be switched off but not removed."""
    return {"id": eid, "kind": kind, "name": name, "on": on, "detail": detail, "icon": icon, "missing": missing, "system": system}


def write(path, text, mode=0o644):
    """Replace a file at once. A link is replaced too: what it leads to belongs to someone else."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(text)
    os.chmod(path + ".new", mode)
    os.replace(path + ".new", path)


def desktops():
    return [d for d in DESKTOP.split(":") if d]


# ------------------------------------------------------------ desktop files
def set_keys(text, keys):
    """The desktop file with these keys of its main section set, or removed (None)."""
    out, here = [], False
    for line in text.splitlines():
        if line.strip().startswith("["):
            here = line.strip() == "[Desktop Entry]"
            out.append(line)
            if here:
                out += [f"{k}={v}" for k, v in keys.items() if v is not None]
            continue
        if not (here and line.partition("=")[0].strip() in keys):
            out.append(line)
    return "\n".join(out) + "\n"


def exec_line(argv):
    """The value of Exec: quoted as the specification says, and then escaped once more as every value is."""
    def quote(arg):
        arg = arg.replace("%", "%%")
        if re.fullmatch(r"[\w@%+=:,./-]+", arg, re.A):
            return arg
        return '"' + re.sub(r'(["`$\\])', r"\\\1", arg) + '"'
    return " ".join(quote(a) for a in argv).replace("\\", "\\\\")


def shown_here(e):
    """Is this entry of the distribution for the current desktop, and nothing that the desktop itself consists of?"""
    names = desktops()
    only = [d for d in e.get("OnlyShowIn", "").split(";") if d]
    never = [d for d in e.get("NotShowIn", "").split(";") if d]
    if (only and not set(only) & set(names)) or set(never) & set(names) or e.get("NoDisplay") == "true":
        return False
    return not any(k.lower().endswith("autostart-phase") for k in e)


def is_on(e):
    return all(e.get(k, "").lower() != v for k, v in OFF.items())


def system_entries():
    found = {}
    for folder in (os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":"):
        folder = os.path.join(folder, "autostart")
        for name in sorted(os.listdir(folder)) if folder != AUTOSTART and os.path.isdir(folder) else []:
            if name.endswith(".desktop"):
                found.setdefault(name, os.path.join(folder, name))
    return found


def login_entries():
    distro = system_entries()
    mine = sorted(n for n in os.listdir(AUTOSTART) if n.endswith(".desktop")) if os.path.isdir(AUTOSTART) else []
    found = []
    for name in dict.fromkeys(mine + list(distro)):
        if name == OWN or name.startswith(PREFIX + "logout-"):
            continue
        path = os.path.join(AUTOSTART, name) if name in mine else distro[name]
        e = parse_desktop(path)
        original = parse_desktop(distro[name]) if name in distro else None
        if original is not None and not shown_here(original):
            continue
        if original is not None and not e.get("Exec"):  # the usual way to switch one off is a file with nothing but "Hidden"
            e = dict(original, Hidden=e.get("Hidden", "false"))
        script = e.get("X-ControlPanel-Script")
        tried = e.get("TryExec")
        if script:
            found.append(entry(name, "login", e.get("Name") or name, is_on(e), script, missing=not os.path.exists(script)))
        elif e.get("Exec"):
            if original is not None and tried and not which(tried):
                continue
            found.append(entry(name, "app", e.get("Name") or name[:-len(".desktop")], is_on(e), e.get("Comment", ""),
                               find_icon(e.get("Icon")), bool(tried and not which(tried)), original is not None))
    return found


def launchers():
    """Programs of the menu that could be added."""
    here = {e["id"] for e in login_entries()}
    found = {}
    for folder in data_folders():
        top = os.path.join(folder, "applications")
        for base, _dirs, names in os.walk(top, followlinks=True):
            for name in names:
                path = os.path.join(base, name)
                key = os.path.relpath(path, top).replace(os.sep, "-")
                if name.endswith(".desktop") and key not in found:
                    found[key] = (parse_desktop(path), path)
    return {k: (e, p) for k, (e, p) in found.items()
            if k not in here and e.get("Exec") and e.get("Type", "Application") == "Application" and e.get("Hidden") != "true"
            and e.get("NoDisplay") != "true" and (not e.get("TryExec") or which(e["TryExec"]))}


def data_folders():
    listed = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return list(dict.fromkeys(d.rstrip("/") for d in [
        os.environ.get("XDG_DATA_HOME") or f"{HOME}/.local/share", f"{HOME}/.local/share/flatpak/exports/share",
        "/var/lib/flatpak/exports/share", *listed, "/usr/local/share", "/usr/share", "/var/lib/snapd/desktop",
        f"{HOME}/.nix-profile/share", "/run/current-system/sw/share"] if d))


def add_app(eid):
    _entry, path = launchers()[eid]
    # The whole file, with its translated names. Started through D-Bus it would ignore Exec, which is what autostart uses.
    write(os.path.join(AUTOSTART, eid), set_keys(read_text(path), {"Hidden": None, "X-GNOME-Autostart-enabled": None, "DBusActivatable": None}))


# ------------------------------------------------------------------ scripts
def command(path):
    """How to run a script. It may lack the permission to be executed, which isn't ours to change."""
    if os.access(path, os.X_OK):
        return [path]
    with open(path, "rb") as f:
        first = f.readline(300)
    if first.startswith(b"#!"):
        parts = first[2:].decode("utf-8", "replace").split(None, 1)
        if parts and os.path.exists(parts[0]):
            return [parts[0], *([parts[1].strip()] if len(parts) > 1 else []), path]
    return ["/bin/sh", path]


def slug(path, taken):
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.splitext(os.path.basename(path))[0]).strip("-")[:40] or "script"
    return next(n for n in (base, *(f"{base}-{i}" for i in range(2, 1000))) if n not in taken)


def add_script(path, when):
    path = real_path(path)
    if re.search(r"[\x00-\x1f]", path) or not os.path.isabs(path):
        raise ValueError("This file name can't be used.")
    if not os.path.isfile(path) or re.match(r"/run/(user/\d+|flatpak)/doc/", path):
        raise ValueError(f"The file can't be found on this computer: {path}")
    if when == "login":
        names = os.listdir(AUTOSTART) if os.path.isdir(AUTOSTART) else []
        name = slug(path, {n[len(PREFIX + "login-"):-len(".desktop")] for n in names if n.startswith(PREFIX + "login-")})
        write(f"{AUTOSTART}/{PREFIX}login-{name}.desktop", "\n".join([
            "[Desktop Entry]", "Type=Application", f"Name={os.path.basename(path)}".replace("\\", "\\\\"), f"Exec={exec_line(command(path))}",
            f"X-ControlPanel-Script={path}", "Terminal=false", ""]))
    else:
        scripts = logout_scripts()
        name = slug(path, {e["id"].split(":")[1] for e in scripts})
        if has_systemd():
            enable_unit(name, path)
        elif has_elogind():
            write_helper(name, path)
        else:
            raise ValueError("Scripts can't run at logout on this system.")


# ------------------------------------------------------------- at the logout
def systemctl(*args):
    return ask(["systemctl", "--user", *args], timeout=60)


def has_systemd():
    return os.path.isdir("/run/systemd/system") and bool(which("systemctl")) and systemctl("show", "--property=Version")[0] == 0


def has_elogind():
    return bool(which("loginctl")) and not os.path.isdir("/run/systemd/system")


def unit_word(arg):
    """One word of a command line in a unit file."""
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def unit(path, target, on=True):
    """A service that does nothing but run the script when it is stopped, which is before the session ends."""
    lines = ["# Made by Control Panel: runs a script when you log out.", f"# Script: {path}", "[Unit]",
             "Description=Logout script " + os.path.basename(path).replace("%", "%%")]
    if target == "graphical-session.target":
        lines += [f"PartOf={target}", f"After={target}"]
    lines += ["", "[Service]", "Type=oneshot", "RemainAfterExit=yes", "ExecStart=/bin/sh -c :"]
    if on:
        lines += ["ExecStop=" + " ".join(unit_word(a) for a in command(path)), "TimeoutStopSec=60"]
    return "\n".join(lines + ["", "[Install]", f"WantedBy={target}", ""])


def unit_file(name):
    return f"{UNITS}/{PREFIX}logout-{name}.service"


def enable_unit(name, path):
    # Most desktops announce their session this way. Without it, the end of the user's last session has to do.
    target = "graphical-session.target"
    if systemctl("is-active", "--quiet", target)[0] != 0:
        target = "default.target"
    write(unit_file(name), unit(path, target))
    systemctl("daemon-reload")
    code, text = systemctl("enable", "--now", os.path.basename(unit_file(name)))
    if code != 0:
        raise RuntimeError(text.strip())


def disable_unit(name, path):
    """Stopping it would run the script, so it loses that line first."""
    file = unit_file(name)
    systemctl("disable", os.path.basename(file))
    write(file, unit(path, "default.target", on=False))
    systemctl("daemon-reload")
    systemctl("stop", os.path.basename(file))


HELPER = """#!/bin/sh
# Made by Control Panel: waits for the end of the session, then runs a script.
# Script: {comment}
finish() {{
    trap '' TERM HUP INT
    # Switched off or removed in the meantime?
    if [ -e {entry} ] && ! grep -q '^Hidden=true' {entry}; then {command}; fi
    exit 0
}}
trap finish TERM HUP INT
[ -n "$XDG_SESSION_ID" ] || exit 0
while state=$(loginctl show-session "$XDG_SESSION_ID" -p State 2>/dev/null) && [ -n "$state" ] && [ "$state" != State=closing ]; do
    sleep 3 &
    wait $!
done
finish
"""


def write_helper(name, path):
    helper, start = f"{HELPERS}/logout-{name}.sh", f"{AUTOSTART}/{PREFIX}logout-{name}.desktop"
    write(helper, HELPER.format(comment=path, entry=shlex.quote(start), command=" ".join(shlex.quote(a) for a in command(path))), 0o755)
    write(start, "\n".join(["[Desktop Entry]", "Type=Application", "Name=Logout script", "NoDisplay=true", "Terminal=false",
                            f"Exec={exec_line(['/bin/sh', helper])}", f"X-ControlPanel-Script={path}", ""]))


def logout_scripts():
    """The kind of ID says how it works: "unit:NAME" or "helper:NAME"."""
    found = []
    start, end = PREFIX + "logout-", ".service"
    for file in sorted(os.listdir(UNITS)) if os.path.isdir(UNITS) else []:
        if file.startswith(start) and file.endswith(end):
            text = read_text(f"{UNITS}/{file}")
            path = re.search(r"^# Script: (.*)$", text, re.M)
            if path:
                found.append(entry("unit:" + file[len(start):-len(end)], "logout", os.path.basename(path.group(1)), "\nExecStop=" in text,
                                   path.group(1), missing=not os.path.exists(path.group(1))))
    for file in sorted(os.listdir(AUTOSTART)) if os.path.isdir(AUTOSTART) else []:
        if file.startswith(start) and file.endswith(".desktop"):
            e = parse_desktop(f"{AUTOSTART}/{file}")
            path = e.get("X-ControlPanel-Script", "")
            found.append(entry("helper:" + file[len(start):-len(".desktop")], "logout", os.path.basename(path), is_on(e), path,
                               missing=not os.path.exists(path)))
    return found


# ------------------------------------------------------------------ changes
def checked(name):
    """IDs become file names."""
    if "/" in name or name in ("", ".", ".."):
        raise ValueError(name)
    return name


def switch(eid, on):
    kind, _sep, name = eid.partition(":")
    if kind == "unit":
        path = next(e["detail"] for e in logout_scripts() if e["id"] == eid)
        return enable_unit(name, path) if on else disable_unit(name, path)
    file = f"{AUTOSTART}/{PREFIX}logout-{checked(name)}.desktop" if kind == "helper" else f"{AUTOSTART}/{checked(eid)}"
    distro = system_entries().get(eid)
    if distro and on and "X-ControlPanel-Copy" in read_text(file):
        os.remove(file)  # our copy was only there to switch it off
        if is_on(parse_desktop(distro)):
            return None
    text, keys = read_text(file), {"Hidden": None if on else "true", "X-GNOME-Autostart-enabled": None}
    if distro and "Exec=" not in text:
        text, keys["X-ControlPanel-Copy"] = read_text(distro), "true"
    write(file, set_keys(text, keys))


def remove(eid):
    kind, _sep, name = eid.partition(":")
    if kind == "unit":
        path = next(e["detail"] for e in logout_scripts() if e["id"] == eid)
        disable_unit(name, path)
        os.remove(unit_file(name))
        systemctl("daemon-reload")
    elif kind == "helper":
        os.remove(f"{AUTOSTART}/{PREFIX}logout-{checked(name)}.desktop")
        if os.path.exists(f"{HELPERS}/logout-{name}.sh"):
            os.remove(f"{HELPERS}/logout-{name}.sh")
    else:
        os.remove(f"{AUTOSTART}/{checked(eid)}")


def main(request):
    mode = request["mode"]
    if mode == "launchers":
        return {"apps": sorted(({"id": k, "name": e.get("Name") or k[:-len(".desktop")], "detail": e.get("Comment", ""),
                                 "icon": find_icon(e.get("Icon"))} for k, (e, _p) in launchers().items()), key=lambda a: a["name"].casefold())}
    if mode == "app":
        add_app(request["id"])
    elif mode == "script":
        add_script(request["path"], request["when"])
    elif mode == "switch":
        switch(request["id"], request["on"])
    elif mode == "remove":
        remove(request["id"])
    entries = sorted(login_entries() + logout_scripts(), key=lambda e: e["name"].casefold())
    return {"entries": entries, "logout": has_systemd() or has_elogind()}


if __name__ == "__main__":
    try:
        request = json.loads(PAYLOAD_JSON)  # noqa: F821
        DESKTOP = request.get("desktop") or DESKTOP
        answer = main(request)
    except (OSError, ValueError, RuntimeError) as exc:
        answer = {"error": str(exc)}
    json.dump(answer, sys.stdout)
