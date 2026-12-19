# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Starts the window and the background service as independent processes, and at login. No GTK in here."""
import os
import shlex
import subprocess
import sys

from gi.repository import Gio, GLib

APP_ID = "dev.controlpanel.Programs"
SERVICE_ID = APP_ID + ".Service"
WATCHER = "org.kde.StatusNotifierWatcher"
SANDBOXED = os.path.exists("/.flatpak-info")
_HERE = os.path.dirname(os.path.abspath(__file__))


def command(background, *args):
    """Command line (for the host) that starts the service or the window."""
    if SANDBOXED:
        return ["flatpak", "run", APP_ID, *(["--background"] if background else []), *args]
    return [sys.executable, os.path.join(_HERE, "service.py" if background else "main.py"), *args]


def start(background, *args, token=""):
    """Start it on the host, outside our own sandbox: it must survive us."""
    argv = command(background, *args)
    if token:  # allows the new window to come to the front
        argv = ["env", f"XDG_ACTIVATION_TOKEN={token}", *argv]
    if SANDBOXED:
        argv = ["flatpak-spawn", "--host", *argv]
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def name_has_owner(name):
    """Is a program with this D-Bus name running?"""
    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
            GLib.Variant("(s)", (name,)), None, Gio.DBusCallFlags.NONE, 2000, None).unpack()[0]
    except GLib.Error:
        return False


def set_background(on):
    """Start the service now and at every login, or stop both."""
    _set_autostart(on)
    if on:
        if not name_has_owner(SERVICE_ID):
            start(True)
    elif name_has_owner(SERVICE_ID):
        try:
            Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
                SERVICE_ID, "/" + SERVICE_ID.replace(".", "/"), SERVICE_ID, "Quit", None, None,
                Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
        except GLib.Error as exc:
            print("stop the background service:", exc.message, file=sys.stderr)


def autostart_entry():
    return "\n".join(["[Desktop Entry]", "Type=Application", "Name=Control Panel", "Comment=Update checks and tray icon",
                      f"Exec={shlex.join(command(True))}", f"Icon={APP_ID}", "NoDisplay=true", "Terminal=false", ""])


def _set_autostart(on):
    script = ('f="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/$1.desktop"; '
              'if [ -n "$2" ]; then mkdir -p "${f%/*}" && printf %s "$2" > "$f"; else rm -f "$f"; fi')
    argv = ["sh", "-c", script, "sh", SERVICE_ID, autostart_entry() if on else ""]
    if SANDBOXED:
        # our own XDG_CONFIG_HOME isn't passed on, so this is the user's real folder
        argv = ["flatpak-spawn", "--host", *argv]
    subprocess.run(argv, stdin=subprocess.DEVNULL, check=False, timeout=20)
