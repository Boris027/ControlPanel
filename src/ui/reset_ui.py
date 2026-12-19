# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Delete a program's data and settings while it stays installed, so that it opens like the first time."""
from gi.repository import Adw, GLib, Gtk

import backend
import exchange
from i18n import _


def confirm_reset(win, p):
    from window import fmt_size
    dlg = Adw.AlertDialog(heading=_("Reset {name}?").format(name=p.name), body=_(
        "This deletes its settings, logins and everything else it has saved in its own folder. The program stays "
        "installed and opens like the first time. This can’t be undone."))
    dlg.add_response("cancel", _("Cancel"))
    dlg.add_response("reset", _("Delete Data"))
    dlg.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)
    dlg.set_response_enabled("reset", False)
    dlg.set_default_response("cancel")
    dlg.set_close_response("cancel")
    status = Gtk.Label(label=_("Looking for files…"), wrap=True, justify=Gtk.Justification.CENTER, selectable=True)
    dlg.set_extra_child(status)
    found = {}

    def show(info, err):
        data, running = info or (None, False)
        if err:
            status.set_label(err[-300:])
        elif data is None:
            status.set_label(_("It has no saved data: it already opens like the first time."))
        else:
            found.update(data)
            text = f"{data['path'].replace(GLib.get_home_dir(), '~')}\n{fmt_size(data['size'])}"
            if running:
                text += "\n\n" + _("{name} is open. Close it completely first.").format(name=p.name)
                status.add_css_class("warning")
            status.set_label(text)
            dlg.set_response_enabled("reset", not running)

    def respond(_dlg, response):
        if response == "reset" and found:
            exchange.in_background(lambda: backend.reset(p, found["path"]), done)

    def done(deleted, err):
        if err:
            exchange.show_problems(win, _("Couldn’t reset {name}").format(name=p.name), "", err)
        else:
            win.toasts.add_toast(Adw.Toast(use_markup=False, title=(
                _("{name} was reset") if deleted else _("{name} is open. Close it completely first.")).format(name=p.name)))

    dlg.connect("response", respond)
    exchange.in_background(lambda: backend.reset_info(p), show)
    dlg.present(win)
