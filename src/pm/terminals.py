# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: open a terminal window that runs a command."""
import os
import re
import shlex
import subprocess
import tempfile

from .base import HOME, SEARCH_PATH, read_text, run, which


# How each terminal is told to run a command. "str": it wants the whole command as one argument.
TERMINALS = {
    "xdg-terminal-exec": (), "konsole": ("-e",), "ptyxis": ("--new-window", "--"), "gnome-terminal": ("--",), "kgx": ("--",),
    "cosmic-term": ("--",), "xfce4-terminal": ("-x",), "mate-terminal": ("-x",), "tilix": ("-e", str), "lxterminal": ("-e", str),
    "qterminal": ("-e", str), "deepin-terminal": ("-e",), "io.elementary.terminal": ("-x", str), "terminator": ("-x",),
    "ghostty": ("-e",), "kitty": (), "alacritty": ("-e",), "wezterm": ("start", "--"), "foot": (), "x-terminal-emulator": ("-e",),
    "urxvt": ("-e",), "st": ("-e",), "xterm": ("-e",),
}
DESKTOPS = {"KDE": "konsole", "XFCE": "xfce4-terminal", "MATE": "mate-terminal", "LXQT": "qterminal", "LXDE": "lxterminal",
            "PANTHEON": "io.elementary.terminal", "COSMIC": "cosmic-term", "DEEPIN": "deepin-terminal"}


def terminals():
    """Installed terminals, the one that the user or the desktop prefers first: [(name, command line without the command)]."""
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    chosen = [os.environ.get("TERMINAL", "")]
    if "KDE" in desktops:
        m = re.search(r"^TerminalApplication=(.+)$", read_text(f"{HOME}/.config/kdeglobals"), re.M)
        chosen.append(m.group(1).split()[0] if m and m.group(1).strip() else "")
    chosen += [DESKTOPS.get(d, "") for d in desktops]
    names = [n for n in map(os.path.basename, chosen) if n in TERMINALS]
    found = [(n, [which(n)]) for n in dict.fromkeys(names + list(TERMINALS)) if which(n)]
    if "app.devsuite.Ptyxis" in run(["flatpak", "list", "--app", "--columns=application"], timeout=30).split():
        found.append(("ptyxis", ["flatpak", "run", "app.devsuite.Ptyxis"]))
    return found


def terminal_argv(name, start, command):
    how = TERMINALS[name]
    if how and how[-1] is str:
        return [*start, *how[:-1], shlex.join(command)]
    return [*start, *how, *command]


def start(argv, **more):
    """Start a program that outlives us. Returns None, or what it said if it ended at once with an error."""
    with tempfile.TemporaryFile() as log:  # not a pipe: it would break when we are gone and the program isn't
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, **{"cwd": HOME, **more})
        try:  # one that can't start ends at once; others stay, or hand over to a window that is open already
            if proc.wait(timeout=1.5) == 0:
                return None
        except subprocess.TimeoutExpired:
            return None
        log.seek(0)
        return log.read().decode(errors="replace").strip()[-400:] or f"Error {proc.returncode}"


def open_terminal(command, cwd=HOME):
    """Run a command line in a new terminal window. Returns {"terminal": name or None, "problem": text}."""
    command = ["env", f"PATH={SEARCH_PATH}", *command]
    problem = ""
    for name, begin in terminals():
        error = start(terminal_argv(name, begin, command), cwd=cwd)
        if error is None:
            return {"terminal": name}
        problem = problem or f"{name}: {error}"
    return {"terminal": None, "problem": problem}
