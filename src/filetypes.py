#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: make this app the one that opens package files, or undo that.

backend.py prepends PAYLOAD_JSON: {"mode": "status", "on" or "off", "app": desktop file, "types": [MIME types],
"previous": {type: desktop file}}. Prints {"available": can files be opened with the app, "on": does it open all of them,
"previous": what opened them before}. Edits mimeapps.list, the place where the desktop keeps the user's choices.
"""
import json
import os
import sys

from pm.base import HOME, read_text

SECTION = "[Default Applications]"


def config_files():
    """The user's choices, most important first. Files for one desktop are only changed if they exist."""
    folder = os.environ.get("XDG_CONFIG_HOME") or f"{HOME}/.config"
    desktops = [d.lower() for d in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":") if d]
    special = [f"{folder}/{d}-mimeapps.list" for d in desktops]
    return [p for p in special if os.path.exists(p)] + [f"{folder}/mimeapps.list"]


def choices(text):
    """{type: first program} of the section with the defaults."""
    found, here = {}, False
    for line in text.splitlines():
        if line.startswith("["):
            here = line.strip() == SECTION
        elif here and "=" in line and not line.startswith("#"):
            kind, _sep, apps = line.partition("=")
            found.setdefault(kind.strip(), apps.split(";")[0].strip())
    return found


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


def available(app):
    folders = [os.environ.get("XDG_DATA_HOME") or f"{HOME}/.local/share", f"{HOME}/.local/share/flatpak/exports/share",
               "/var/lib/flatpak/exports/share", *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")]
    return any("MimeType=" in read_text(f"{d}/applications/{app}") for d in folders)


def main(mode, app, types, previous):
    files = config_files()
    current = {}
    for path in reversed(files):
        current.update(choices(read_text(path)))
    if mode == "on":
        previous = {t: current[t] for t in types if current.get(t, app) != app}
    if mode != "status":
        for path in files:
            text = read_text(path)
            have = choices(text)
            if mode == "on":
                new = {t: app for t in types if t in have or path == files[-1]}
            else:  # only what is still ours
                new = {t: previous.get(t) for t in have if have[t] == app}
            new = {t: v for t, v in new.items() if have.get(t) != v}
            if new:
                write(path, change(text, new))
            for t, v in new.items():
                current[t] = v
    return {"available": available(app), "on": all(current.get(t) == app for t in types), "previous": previous}


if __name__ == "__main__":
    json.dump(main(**json.loads(PAYLOAD_JSON)), sys.stdout)  # noqa: F821
