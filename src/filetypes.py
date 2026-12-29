#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: the programs that open files and links, in the way all desktops share (freedesktop.org's mimeapps.list).

Two jobs. First: make this app the one that opens package files, or undo that.

backend.py prepends PAYLOAD_JSON: {"mode": "status", "on" or "off", "app": desktop file, "types": [MIME types],
"previous": {type: desktop file}}. Prints {"available": can files be opened with the app, "on": does it open all of them,
"previous": what opened them before}.

Second, the default apps: {"mode": "apps"}, or {"mode": "choose", "kind": key of KINDS, "app": desktop file} to change one. Both print
{"kinds": {kind: {"current": desktop file or "", "apps": [{"id", "name", "from"}]}}}.

Edits mimeapps.list, the place where the desktop keeps the user's choices.
"""
import json
import os
import sys

from pm.base import HOME, parse_desktop, read_text, run, which

SECTION = "[Default Applications]"
# kind: (types that a program must open to be offered, any of them; types that it then gets, if it can open them)
KINDS = {
    "browser": (("x-scheme-handler/https", "x-scheme-handler/http"),
                ("x-scheme-handler/https", "x-scheme-handler/http", "text/html", "application/xhtml+xml")),
    "mail": (("x-scheme-handler/mailto",), ("x-scheme-handler/mailto",)),
    "files": (("inode/directory",), ("inode/directory",)),
    "images": (("image/jpeg", "image/png"), ("image/*",)),
    "videos": (("video/mp4", "video/x-matroska", "video/mpeg"), ("video/*",)),
    "music": (("audio/mpeg", "audio/flac", "audio/x-vorbis+ogg"), ("audio/*",)),
    "text": (("text/plain",), ("text/plain",)),
    "pdf": (("application/pdf",), ("application/pdf",)),
    "archives": (("application/zip", "application/x-compressed-tar"),
                 ("application/zip", "application/x-tar", "application/x-compressed-tar", "application/x-bzip-compressed-tar",
                  "application/x-bzip2-compressed-tar", "application/x-xz-compressed-tar", "application/x-zstd-compressed-tar",
                  "application/x-7z-compressed", "application/vnd.rar", "application/x-rar", "application/gzip", "application/x-gzip",
                  "application/x-bzip", "application/x-bzip2", "application/x-xz", "application/zstd")),
}


def desktops():
    return [d.lower() for d in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":") if d]


def config_files():
    """The user's choices, most important first. Files for one desktop are only changed if they exist."""
    folder = os.environ.get("XDG_CONFIG_HOME") or f"{HOME}/.config"
    special = [f"{folder}/{d}-mimeapps.list" for d in desktops()]
    return [p for p in special if os.path.exists(p)] + [f"{folder}/mimeapps.list"]


def defaults(text):
    """{type: [programs, the preferred one first]} of the section with the defaults."""
    found, here = {}, False
    for line in text.splitlines():
        if line.startswith("["):
            here = line.strip() == SECTION
        elif here and "=" in line and not line.startswith("#"):
            kind, _sep, apps = line.partition("=")
            found.setdefault(kind.strip(), [a.strip() for a in apps.split(";") if a.strip()])
    return found


def choices(text):
    """{type: first program}"""
    return {kind: apps[0] if apps else "" for kind, apps in defaults(text).items()}


def change(text, new):
    """The file with the defaults in `new` ({type: program, or None to remove the line}) and everything else untouched."""
    out, here, left = [], False, {k: v for k, v in new.items() if v}

    def finish():
        while out and not out[-1].strip():
            out.pop()
        out.extend(f"{k}={v}" for k, v in left.items())
        left.clear()

    for line in text.splitlines():
        if line.startswith("["):
            if here:
                finish()
                out.append("")
            here = line.strip() == SECTION
        elif here and line.partition("=")[0].strip() in new:
            continue
        out.append(line)
    if left:
        if not here:
            out += ["", SECTION] if out else [SECTION]
        finish()
    return "\n".join(out) + "\n"


def write(path, text):
    path = os.path.realpath(path)  # some people keep their settings elsewhere and link to them
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".new", path)


def data_folders():
    """Where launchers are, most important first. Not every desktop lists the folders of Flatpak, Snap and Nix."""
    listed = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return list(dict.fromkeys(d.rstrip("/") for d in [
        os.environ.get("XDG_DATA_HOME") or f"{HOME}/.local/share", f"{HOME}/.local/share/flatpak/exports/share",
        "/var/lib/flatpak/exports/share", *listed, "/usr/local/share", "/usr/share", "/var/lib/snapd/desktop",
        f"{HOME}/.nix-profile/share", "/run/current-system/sw/share"] if d))


def available(app):
    return any("MimeType=" in read_text(f"{d}/applications/{app}") for d in data_folders())


def put(files, types, app):
    """Make `app` the default for `types`. Returns what changed."""
    changed = {}
    for path in files:
        text = read_text(path)
        have = choices(text)
        new = {t: app for t in types if (t in have or path == files[-1]) and have.get(t) != app}
        if new:
            write(path, change(text, new))
            changed.update(new)
    return changed


def tell_desktop():
    """KDE keeps a copy of these files; the others read them again by themselves."""
    tool = which("kbuildsycoca6", "kbuildsycoca5") if "kde" in desktops() else None
    if tool:
        run([tool], timeout=30)


# -------------------------------------------------------------- default apps
def launchers():
    """{desktop file ID: (parsed file, path)} of everything that can be started. The first folder wins, as in the menu."""
    found = {}
    for folder in data_folders():
        top = os.path.join(folder, "applications")
        for base, _dirs, names in os.walk(top, followlinks=True):
            for name in names:
                path = os.path.join(base, name)
                key = os.path.relpath(path, top).replace(os.sep, "-")
                if name.endswith(".desktop") and key not in found:
                    found[key] = (parse_desktop(path), path)
        # An entry that is "Hidden" stands for one that was deleted, also if a later folder has it.
    return {k: (e, p) for k, (e, p) in found.items()
            if e.get("Type", "Application") == "Application" and e.get("Hidden") != "true"
            and (e.get("Exec") or e.get("DBusActivatable") == "true")
            and (not e.get("TryExec") or which(e["TryExec"]))}


def opens(entry):
    return [t.strip() for t in entry.get("MimeType", "").split(";") if t.strip()]


def matches(kind, wanted):
    return any(kind.startswith(w[:-1]) if w.endswith("*") else kind == w for w in wanted)


def system_files():
    """The files that count after the user's own: those of the distribution and of the desktop."""
    names = [f"{d}-mimeapps.list" for d in desktops()] + ["mimeapps.list"]
    folders = (os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":") + [f"{d}/applications" for d in data_folders()]
    return [os.path.join(d, n) for d in folders if d for n in names]


def current_app(types, tables, apps):
    """What opens the first of these types that has a default. "" if nothing says so."""
    for t in types:
        for table in tables:
            for app in table.get(t, ()):
                if app in apps:
                    return app
        if which("xdg-mime"):  # some desktops have their own order for what nobody chose
            app = run(["xdg-mime", "query", "default", t], timeout=15).strip().split(";")[0]
            if app in apps:
                return app
    return ""


def origin(path):
    return "Flatpak" if "/flatpak/" in path else "Snap" if "/snapd/" in path else ""


def default_apps():
    apps = launchers()
    tables = [defaults(read_text(p)) for p in config_files() + system_files()]
    kinds = {}
    for kind, (needed, _given) in KINDS.items():
        now = current_app(needed, tables, apps)
        able = [k for k, (e, _p) in apps.items() if k == now or e.get("NoDisplay") != "true" and set(needed) & set(opens(e))]
        kinds[kind] = {"current": now, "apps": sorted(
            ({"id": k, "name": apps[k][0].get("Name") or k[:-len(".desktop")], "from": origin(apps[k][1])} for k in able),
            key=lambda a: (a["name"].casefold(), a["from"], a["id"]))}
    return {"kinds": kinds}


def choose(kind, app):
    needed, given = KINDS[kind]
    entry = launchers()[app][0]
    if kind == "browser" and which("xdg-settings"):
        # KDE and Xfce also keep the browser in a file of their own, which this knows. It refuses to work if BROWSER is set.
        run(["env", "-u", "BROWSER", "xdg-settings", "set", "default-web-browser", app], timeout=30)
    put(config_files(), list(dict.fromkeys(t for t in opens(entry) if matches(t, given))) or list(needed), app)
    tell_desktop()
    return default_apps()


# ------------------------------------------------------------- package files
def main(mode, app, types, previous):
    files = config_files()
    current = {}
    for path in reversed(files):
        current.update(choices(read_text(path)))
    if mode == "on":
        previous = {t: current[t] for t in types if current.get(t, app) != app}
        current.update(put(files, types, app))
    elif mode == "off":
        for path in files:
            text = read_text(path)
            have = choices(text)
            new = {t: previous.get(t) for t in have if have[t] == app}  # only what is still ours
            if new:
                write(path, change(text, new))
            for t, v in new.items():
                current[t] = v
    if mode != "status":
        tell_desktop()
    return {"available": available(app), "on": all(current.get(t) == app for t in types), "previous": previous}


if __name__ == "__main__":
    request = json.loads(PAYLOAD_JSON)  # noqa: F821
    if request["mode"] == "apps":
        answer = default_apps()
    elif request["mode"] == "choose":
        answer = choose(request["kind"], request["app"])
    else:
        answer = main(**request)
    json.dump(answer, sys.stdout)
