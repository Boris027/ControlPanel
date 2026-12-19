#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: start an installed program, like the menu of the desktop does. Runs like scanner.py.

backend.py prepends PAYLOAD_JSON = {"item": as for locator.py, "hint": text, "token": activation token or ""}. Prints {"ok": true} or
{"error": text}; the text is empty if the program has nothing that can be started.
"""
import json
import os
import shlex
import sys

from pm import registry
from pm.base import HOME, SEARCH_PATH, desktop_apps, exec_command, which
from pm.terminals import open_terminal, start

# Programs without a window often end at once, and their output would be gone.
HOLD = 'sh -c "$1"; printf "\\n%s " "$2"; read -r _'


def choose(launchers, name):
    """(path, entry) of the launcher that is in the menu under the name we show, otherwise the first one there."""
    apps = list(desktop_apps(p for p in launchers if os.path.isfile(p)).items())
    return next((a for a in apps if a[1].get("Name") == name), apps[0] if apps else (None, None))


def in_terminal(command, cwd=HOME):
    answer = open_terminal(command, cwd)
    if not answer["terminal"]:
        raise RuntimeError(answer["problem"] or "No terminal program was found.")


def launch(path, entry, hint):
    command = exec_command(entry)
    folder = entry.get("Path", "")
    folder = folder if os.path.isdir(folder) else HOME
    if entry.get("Terminal") == "true" and command:
        return in_terminal(["sh", "-c", HOLD, "sh", command, hint], folder)
    # "gio" knows everything that may be in such a file.
    argv = [which("gio"), "launch", path] if which("gio") else shlex.split(command)
    if not argv:
        raise RuntimeError("")
    problem = start(argv, cwd=folder)
    if problem and which("gio") and command:  # older than 2.67: it can't launch
        problem = start(shlex.split(command), cwd=folder)
    if problem:
        raise RuntimeError(problem)


def main(p):
    it = p["item"]
    if p.get("token"):  # lets the new window come to the front
        os.environ["XDG_ACTIVATION_TOKEN"] = os.environ["DESKTOP_STARTUP_ID"] = p["token"]
    m = registry.BY_ID[it["source"]]
    path, entry = choose(m.launchers(it), it["name"])
    if path:
        return launch(path, entry, p["hint"])
    commands = m.run_commands(it)
    if not commands:
        raise RuntimeError("")
    if m.windowed:
        problem = start(["env", f"PATH={SEARCH_PATH}", "sh", "-c", commands[0]])
        if problem:
            raise RuntimeError(problem)
        return None
    return in_terminal(["sh", "-c", HOLD, "sh", commands[0], p["hint"]])


if __name__ == "__main__":
    try:
        main(json.loads(PAYLOAD_JSON))  # noqa: F821
        answer = {"ok": True}
    except Exception as exc:  # shown to the user
        answer = {"error": str(exc)}
    json.dump(answer, sys.stdout)
