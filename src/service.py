# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The background service: tray icon, update schedule and notifications. Runs without the window and without GTK.

It stays small because it only waits: looking for updates and installing them happens in worker.py, a process that
exits when it is done, and the window (main.py) is a program of its own that is started when it is needed.
"""
import json
import os
import signal
import sys
import time

from gi.repository import Gio, GLib

import i18n
import launcher
import state
from i18n import _, ngettext
from tray import Tray

try:
    from gi.repository import GLibUnix
    add_signal = GLibUnix.signal_add
except (ImportError, AttributeError):  # GLib before 2.80
    add_signal = GLib.unix_signal_add

_HERE = os.path.dirname(os.path.abspath(__file__))
APP_PATH = "/" + launcher.APP_ID.replace(".", "/")
FIRST_CHECK = 90   # seconds after login: the network may not be ready
LOOK_AGAIN = 1800  # the timer stands still while the computer sleeps, so look at the clock regularly
INSTALLING = ("update", "auto", "boxes")  # modes of the worker that change something
NOTES = "org.freedesktop.Notifications"
XML = f"""<node><interface name="{launcher.SERVICE_ID}"><method name="Quit"/></interface></node>"""


class Service:
    def __init__(self, loop):
        self.loop = loop
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.mode = None      # what the worker is doing (see worker.py)
        self.step = ""        # what it is updating
        self.result = {}
        self.inhibit = None   # keeps the computer awake during an installation
        self.note = 0         # id of our last notification
        self.note_target = ()
        self.started = time.monotonic()
        self._read_settings()
        theme = "" if launcher.SANDBOXED else os.path.dirname(_HERE)  # in the Flatpak, the icons are installed
        self.tray = Tray(self.bus, launcher.APP_ID, theme, self.open_window)
        self.bus.register_object("/" + launcher.SERVICE_ID.replace(".", "/"),
                                 Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], self._on_call, None, None)
        self.bus.signal_subscribe(NOTES, NOTES, "ActionInvoked", None, None, Gio.DBusSignalFlags.NONE, self._on_note)
        self.monitors = []
        for path, changed in ((i18n.settings_path(), self._settings_changed), (state.path(), self.refresh)):
            monitor = Gio.File.new_for_path(path).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
            monitor.connect("changed", lambda _m, _f, _o, _e, changed=changed: changed())
            self.monitors.append(monitor)
        self.refresh()
        GLib.timeout_add_seconds(FIRST_CHECK, lambda: self.tick() and False)
        GLib.timeout_add_seconds(LOOK_AGAIN, self.tick)

    # ------------------------------------------------------------ settings
    def _read_settings(self):
        self.settings = i18n.load_settings()
        i18n.set_language(self.settings.get("language", "system"))

    def _settings_changed(self):
        self._read_settings()
        if not self.settings.get("tray"):
            self.quit()
            return
        self.refresh()

    @property
    def updates_on(self):
        return bool(self.settings.get("updates"))

    # ---------------------------------------------------------------- tray
    def status(self, data):
        if self.mode in INSTALLING:
            return _("Updating {label}…").format(label=self.step) if self.step else _("Looking for updates…")
        if self.mode:
            return _("Looking for updates…")
        if data["restart"]:  # first: until then, updates that are prepared already are still listed
            return _("Restart your computer to finish updating.")
        n = sum(1 for u in data["updates"] if not u["protected"])
        if n:
            return ngettext("{n} update available", "{n} updates available", n).format(n=n)
        if data["errors"]:
            return _("Couldn’t check for updates")
        return _("Everything is up to date") if data["time"] else _("Not checked for updates yet")

    def refresh(self):
        """Show the current state in the icon, its tooltip and its menu."""
        data = state.load()
        n = sum(1 for u in data["updates"] if not u["protected"])
        menu = [(_("Open Control Panel"), True, self.open_window)]
        text = ""
        if self.updates_on or self.mode:
            text = self.status(data)
        if self.updates_on:
            idle = self.mode is None
            menu += [None, (text, False, None), (_("Check for Updates"), idle, lambda: self.run("refresh")),
                     (_("Update Everything"), idle and bool(n or not data["time"] or self.settings.get("boxes")),
                      lambda: self.run("update"))]
        menu += [None, (_("Quit"), self.mode not in INSTALLING, self.quit)]
        icon = launcher.APP_ID + ("-updates" if n and self.updates_on else "")
        self.tray.update(icon, _("Control Panel"), text, menu)

    # ------------------------------------------------------------ schedule
    def tick(self):
        if self.mode is None and time.monotonic() - self.started >= FIRST_CHECK - 1:
            self.run(self.due())
        return GLib.SOURCE_CONTINUE

    def due(self):
        """What the schedule asks for now, or None."""
        data = state.load()
        if state.is_auto_due(data, self.settings, "auto"):
            return "auto"
        if self.updates_on and state.is_due(data, state.interval(self.settings)):
            return "check"
        return "boxes" if state.is_auto_due(data, self.settings, "boxes") else None

    def run(self, mode):
        """Start the worker: "check", "auto" or "boxes" (by schedule), "refresh" or "update" (the user asked)."""
        if self.mode or not mode:
            return
        self.mode, self.step, self.result = mode, "", {}
        self.inhibit = self._inhibit() if mode in INSTALLING else None
        try:
            process = Gio.Subprocess.new([sys.executable, os.path.join(_HERE, "worker.py"), mode],
                                         Gio.SubprocessFlags.STDOUT_PIPE)
        except GLib.Error as exc:
            self.result = {"error": exc.message}
            self._finished()
            return
        lines = Gio.DataInputStream.new(process.get_stdout_pipe())
        lines.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_line, process)
        self.refresh()

    def _on_line(self, stream, result, process):
        try:
            line, _length = stream.read_line_finish_utf8(result)
        except GLib.Error:
            line = None
        if line is None:
            process.wait_async(None, lambda p, res: (p.wait_finish(res), self._finished()))
            return
        try:
            event = json.loads(line)
        except ValueError:
            event = {}
        if event.get("event") == "step":
            self.step = event["label"]
            self.refresh()
        elif event.get("event") == "done":
            self.result = event
        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_line, process)

    def _finished(self):
        mode, result = self.mode, self.result or {"error": "The helper process ended unexpectedly."}
        self.mode, self.step = None, ""
        if self.inhibit:
            self.bus.call("org.freedesktop.portal.Desktop", self.inhibit, "org.freedesktop.portal.Request", "Close", None,
                          None, Gio.DBusCallFlags.NONE, -1, None, None)
            self.inhibit = None
        self.refresh()
        self._report(mode, result)
        if mode in ("check", "auto") and self.due() == "boxes":  # otherwise they would wait for the next look at the clock
            self.run("boxes")

    def _report(self, mode, result):
        """Tell the user – about a scheduled check only if there is something to update."""
        n = result.get("count", 0)
        automatic = mode in ("auto", "boxes")
        waiting = _("Firmware is only updated from the window. Click to see it.") if result.get("by_hand") and not automatic else ""
        if automatic and (result.get("busy") or result.get("unsupported")):
            pass  # it is tried again later
        elif result.get("busy"):
            self.notify(_("Not now"), _("Control Panel is installing or removing something. Try again when it is finished."))
        elif result.get("unsupported"):
            if mode != "check":
                self.notify(_("Couldn’t check for updates"), _("This system can’t be updated from Control Panel."))
        elif mode == "boxes":
            if result.get("error") or result.get("failed"):
                self.notify(_("Some boxes couldn’t be updated"), self._problems(result), "--boxes")
        elif mode == "update" or (mode == "auto" and (result.get("installed") or result.get("failed"))):
            failed = result.get("failed") or []
            if result.get("error") or failed:
                self.notify(_("Some updates couldn’t be installed"), self._problems(result), "--updates")
            elif result.get("installed"):
                done = result["installed"]
                self.notify(ngettext("Installed {n} update", "Installed {n} updates", done).format(n=done),
                            _("Restart your computer to finish updating.") if result.get("restart") else
                            ngettext("{n} more needs your password. Click to see it.",
                                     "{n} more need your password. Click to see them.", n).format(n=n)
                            if automatic and n else waiting, "--updates")
            elif waiting:
                self.notify(_("Firmware updates available"), waiting, "--updates")
            elif result.get("boxes"):
                self.notify(_("Everything is up to date"), _("Your boxes were updated too."))
            else:
                self.notify(_("Everything is up to date"), _("No updates were found."))
        elif n:
            self.notify(ngettext("{n} update available", "{n} updates available", n).format(n=n),
                        _("Click to see them, or choose “Update Everything” in the tray menu."), "--updates")
        elif mode == "refresh":
            if result.get("error") or result.get("errors"):
                self.notify(_("Couldn’t check for updates"), result.get("error") or ", ".join(result["errors"]), "--updates")
            else:
                self.notify(_("Everything is up to date"), _("No updates were found."))
        elif result.get("error"):  # a scheduled check that couldn't even start: try again later
            print(result["error"], file=sys.stderr, flush=True)
            state.save(time=time.time(), errors={"": result["error"]})

    @staticmethod
    def _problems(result):
        return result.get("error") or "\n".join(text.strip().splitlines()[0][:200] for text in result["failed"])

    # ------------------------------------------------------- notifications
    def notify(self, title, body="", *target):
        """`target`: arguments for the window if the notification is clicked."""
        self.note_target = target

        def sent(bus, result):
            try:
                self.note = bus.call_finish(result).unpack()[0]
            except GLib.Error as exc:
                print("notification:", exc.message, file=sys.stderr, flush=True)

        hints = {"desktop-entry": GLib.Variant("s", launcher.APP_ID)}
        args = GLib.Variant("(susssasa{sv}i)", (_("Control Panel"), self.note, launcher.APP_ID, title,
                                                GLib.markup_escape_text(body), ["default", _("Open")], hints, -1))
        self.bus.call(NOTES, "/org/freedesktop/Notifications", NOTES, "Notify", args, None, Gio.DBusCallFlags.NONE, -1,
                      None, sent)

    def _on_note(self, _bus, _sender, _path, _interface, _signal, args):
        number, _action = args.unpack()
        if number == self.note:
            self.open_window("", *self.note_target)

    def _inhibit(self):
        """No suspend or logout while updates are installed. Returns the handle that ends it."""
        try:
            reason = {"reason": GLib.Variant("s", _("Installing programs"))}
            return self.bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                                      "org.freedesktop.portal.Inhibit", "Inhibit", GLib.Variant("(sua{sv})", ("", 1 | 4, reason)),
                                      None, Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
        except GLib.Error:
            return None

    # -------------------------------------------------------------- window
    def open_window(self, token="", *args):
        """Bring the window to the front, or start it."""
        if not launcher.name_has_owner(launcher.APP_ID):
            launcher.start(False, *args, token=token)
            return
        self._window_action(next((f"show-{a[2:]}" for a in args if a in ("--updates", "--boxes")), "show"), token)

    def _window_action(self, action, token=""):
        data = {"activation-token": GLib.Variant("s", token)} if token else {}
        self.bus.call(launcher.APP_ID, APP_PATH, "org.freedesktop.Application", "ActivateAction",
                      GLib.Variant("(sava{sv})", (action, [], data)), None, Gio.DBusCallFlags.NO_AUTO_START, -1, None, None)

    def _on_call(self, _bus, _sender, _path, _interface, _method, _args, invocation):
        invocation.return_value(None)
        self.stop()

    def quit(self):
        """"Quit" in the tray menu: closes the window too."""
        if launcher.name_has_owner(launcher.APP_ID) and self.settings.get("tray"):
            self._window_action("quit")
        self.stop()

    def stop(self):
        try:
            self.bus.flush_sync(None)
        except GLib.Error:
            pass  # when logging out, the bus may be gone first
        self.loop.quit()


def main():
    loop = GLib.MainLoop()
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    # 4: don't wait for the name. 1: we own it now. Anything else: the service already runs.
    reply = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName",
                          GLib.Variant("(su)", (launcher.SERVICE_ID, 4)), None, Gio.DBusCallFlags.NONE, -1, None).unpack()[0]
    if reply != 1:
        return 0
    if not i18n.load_settings().get("tray"):
        return 0  # switched off since the autostart entry was written
    service = Service(loop)
    for number in (signal.SIGTERM, signal.SIGINT):
        add_signal(GLib.PRIORITY_DEFAULT, number, lambda: service.stop() or GLib.SOURCE_REMOVE)
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
