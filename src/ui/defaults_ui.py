# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Main menu → Default Apps: which program opens websites, pictures, videos… (see filetypes.py)."""
from collections import Counter

from gi.repository import Adw, GLib, Gtk

import backend
import exchange
from i18n import N_, _

KINDS = (
    ("browser", N_("Web browser")),
    ("mail", N_("E-mail")),
    ("files", N_("File manager")),
    ("images", N_("Pictures")),
    ("videos", N_("Videos")),
    ("music", N_("Music")),
    ("text", N_("Text files")),
    ("pdf", N_("PDF documents")),
    ("archives", N_("Archives (.zip, .tar…)")),
)


def labels(apps):
    """Their names, with what tells them apart if two have the same."""
    names = Counter(a["name"] for a in apps)
    first = [f"{a['name']} ({a['from']})" if names[a["name"]] > 1 and a["from"] else a["name"] for a in apps]
    again = Counter(first)
    return [f"{text} ({a['id'][:-len('.desktop')]})" if again[text] > 1 else text for a, text in zip(apps, first)]


class DefaultApps:
    """The dialog."""

    def __init__(self, win):
        self.win = win
        self.rows = {}
        self.ids = {}         # {kind: [desktop file of each entry of its list]}
        self._filling = False
        self.stack = Gtk.Stack()
        self.stack.add_named(Adw.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER), "loading")
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(description=_("The change is immediate and applies to your whole desktop."))
        for kind, title in KINDS:
            row = self.rows[kind] = Adw.ComboRow(title=_(title))
            row.connect("notify::selected", lambda r, _p, k=kind: self._chosen(k, r.get_selected()))
            group.add(row)
        page.add(group)
        self.stack.add_named(page, "list")
        self.failed = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("Couldn’t read the default apps"))
        self.stack.add_named(self.failed, "error")
        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(Adw.HeaderBar())
        self.dialog = Adw.Dialog(title=_("Default Apps"), content_width=560, content_height=680, child=view)
        self.dialog.present(win)
        exchange.in_background(backend.default_apps, self._loaded)

    def _loaded(self, kinds, err):
        if err:
            self.failed.set_description(GLib.markup_escape_text(err[-600:]))
            self.stack.set_visible_child_name("error")
            return
        self._show(kinds)
        self.stack.set_visible_child_name("list")

    def _show(self, kinds):
        self.kinds = kinds
        self._filling = True
        try:
            for kind, row in self.rows.items():
                apps, now = kinds[kind]["apps"], kinds[kind]["current"]
                ids, names = [a["id"] for a in apps], labels(apps)
                if not now:
                    ids, names = ["", *ids], [_("Not chosen") if apps else _("No program for this is installed"), *names]
                self.ids[kind] = ids
                row.set_model(Gtk.StringList.new(names))
                row.set_selected(ids.index(now))
                row.set_sensitive(len(ids) > 1)
        finally:
            self._filling = False

    def _chosen(self, kind, index):
        if self._filling or index >= len(self.ids[kind]) or self.ids[kind][index] in ("", self.kinds[kind]["current"]):
            return
        app = self.ids[kind][index]
        for row in self.rows.values():  # one change at a time: they are all in one file
            row.set_sensitive(False)

        def done(kinds, err):
            self._show(kinds or self.kinds)
            if err or kinds[kind]["current"] != app:
                exchange.show_problems(self.win, _("Couldn’t change the default app"), "", err or "")

        exchange.in_background(lambda: backend.set_default_app(kind, app), done)
