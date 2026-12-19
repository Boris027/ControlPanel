# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
import os
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.join(HERE, "ui")
sys.path[:0] = [HERE, UI]

import i18n  # noqa: E402
import launcher  # noqa: E402
from i18n import _  # noqa: E402
from launcher import APP_ID  # noqa: E402

VERSION = "1.9.0"


class ControlPanelApp(Adw.Application):
    def __init__(self, open_at=None):
        self.open_at = open_at  # sidebar section to start with
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        settings = i18n.load_settings()
        i18n.set_language(settings.get("language", "system"))

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_path(os.path.join(UI, "style.css"))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(os.path.join(UI, "icons"))
        self.apply_color_scheme(i18n.load_settings().get("color_scheme", "default"))
        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", self._about)
        self.add_action(about)
        quit_ = Gio.SimpleAction.new("quit", None)
        quit_.connect("activate", self._quit)
        self.add_action(quit_)
        for name, section in (("show", None), ("show-updates", "updates"), ("show-boxes", "boxes")):  # used by the background service
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda _a, _p, section=section: self._show(section))
            self.add_action(act)
        self.set_accels_for_action("app.quit", ["<Primary>q"])
        if i18n.load_settings().get("tray"):  # it may have been closed with "Quit", or never started
            threading.Thread(target=launcher.set_background, args=(True,), daemon=True).start()

    def _quit(self, *_a):
        for win in self.get_windows():
            if getattr(win, "updating", False):
                win.warn_updating()
                return
        self.quit()

    def do_activate(self):
        from window import ControlPanelWindow
        win = self.props.active_window or ControlPanelWindow(self, open_at=self.open_at)
        win.present()

    def do_open(self, files, _n, _hint):
        """Package files, opened from a file manager."""
        self.activate()
        self.props.active_window.open_packages(files)

    def _show(self, section):
        self.activate()
        if section:
            self.props.active_window.open_section(section)

    def apply_color_scheme(self, value):
        scheme = {"light": Adw.ColorScheme.FORCE_LIGHT, "dark": Adw.ColorScheme.FORCE_DARK}.get(
            value, Adw.ColorScheme.DEFAULT)
        Adw.StyleManager.get_default().set_color_scheme(scheme)

    def switch_language(self, code):
        """Re-create the window so every label is rebuilt in the new language."""
        from window import ControlPanelWindow
        i18n.set_language(code)
        old = self.props.active_window
        new = ControlPanelWindow(self, replaces=old)
        new.present()
        if old:
            old.destroy()
        return GLib.SOURCE_REMOVE

    def _about(self, *_a):
        dlg = Adw.AboutDialog(
            application_name=_("Control Panel"), application_icon=APP_ID, version=VERSION,
            comments=_("See, uninstall, export and import every program on your system, "
                       "whichever package manager it came from."),
            developer_name="Boris027", copyright="© 2026 Boris027", license_type=Gtk.License.GPL_3_0)
        # The attribution above must stay in every version (NOTICE, under section 7(b) of the GPL).
        dlg.add_legal_section(_("Attribution"), None, Gtk.License.CUSTOM,
                              _("Control Panel, created by Boris027. Versions based on it must keep this attribution."))
        dlg.add_legal_section("Distrobox", "© distrobox contributors", Gtk.License.GPL_3_0_ONLY, None)
        dlg.present(self.props.active_window)


def main():
    # "--updates" and "--boxes": started by a click on a notification
    sections = [a[2:] for a in sys.argv if a in ("--updates", "--boxes")]
    return ControlPanelApp(*sections[:1]).run([a for a in sys.argv if a not in ("--updates", "--boxes")])


if __name__ == "__main__":
    sys.exit(main())
