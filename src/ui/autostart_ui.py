# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Main menu → Autostart: programs and scripts that run at login, and scripts that run at logout (see autostart.py)."""
from gi.repository import Adw, GLib, Gtk

import backend
import exchange
from i18n import N_, _

# kind: (title, explanation, button)
KINDS = {
    "app": (N_("Programs"), N_("These start when you log in."), N_("Add Program…")),
    "login": (N_("Login scripts"), N_("These run when you log in."), N_("Add Script…")),
    "logout": (N_("Logout scripts"), N_("These run when you log out, restart or shut down. Your windows may be closed already, and after a "
                                        "minute the script is stopped."), N_("Add Script…")),
}


def load(mode, **request):
    """backend.autostart(), with the icons decoded here in the background: in the window it would hold that up."""
    from window import load_icons
    data = backend.autostart(mode, **request)
    load_icons(data["apps" if "apps" in data else "entries"])
    return data


def image(entry):
    texture = entry.get("texture")
    img = Gtk.Image(pixel_size=32)
    if texture:
        img.set_from_paintable(texture)
    else:
        img.set_from_icon_name("application-x-executable-symbolic")
    return img


class Autostart:
    """The dialog."""

    def __init__(self, win):
        self.win = win
        self.rows = []
        self._filling = False
        self.nav = Adw.NavigationView()
        self.stack = Gtk.Stack()
        self.stack.add_named(Adw.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER), "loading")
        self.page = Adw.PreferencesPage()
        self.groups, self.buttons = {}, {}
        for kind, (title, text, add) in KINDS.items():
            group = self.groups[kind] = Adw.PreferencesGroup(title=_(title), description=_(text))
            button = self.buttons[kind] = Gtk.Button(label=_(add), valign=Gtk.Align.CENTER)
            button.add_css_class("flat")
            button.connect("clicked", lambda _b, k=kind: self._pick_app() if k == "app" else self._pick_script(k))
            group.set_header_suffix(button)
            self.page.add(group)
        self.stack.add_named(self.page, "list")
        self.failed = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("Couldn’t read what starts at login"))
        self.stack.add_named(self.failed, "error")
        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(Adw.HeaderBar())
        self.nav.add(Adw.NavigationPage(title=_("Autostart"), child=view))
        self.dialog = Adw.Dialog(title=_("Autostart"), content_width=600, content_height=680, child=self.nav)
        self.dialog.present(win)
        exchange.in_background(lambda: load("list"), self._loaded)

    def _loaded(self, data, err):
        if err:
            self.failed.set_description(GLib.markup_escape_text(err[-600:]))
            self.stack.set_visible_child_name("error")
            return
        self._show(data)
        self.stack.set_visible_child_name("list")

    def _show(self, data):
        self.data = data
        self._filling = True
        for group, row in self.rows:
            group.remove(row)
        self.rows = []
        for kind, group in self.groups.items():
            entries = [e for e in data["entries"] if e["kind"] == kind]
            for row in [self._row(e) for e in entries] or [Adw.ActionRow(title=_("Nothing yet"), sensitive=False)]:
                group.add(row)
                self.rows.append((group, row))
        possible = data["logout"]
        self.buttons["logout"].set_sensitive(possible)
        self.groups["logout"].set_description(_(KINDS["logout"][1]) if possible else _(
            "This system has no way to run something at logout (it needs systemd or elogind)."))
        self.page.set_sensitive(True)
        self._filling = False

    def _row(self, e):
        detail = _("Its program or file no longer exists") if e["missing"] else e["detail"]
        row = Adw.SwitchRow(title=GLib.markup_escape_text(e["name"]), subtitle=GLib.markup_escape_text(detail), active=e["on"])
        row.add_prefix(image(e))
        if not e["system"]:  # what comes from the distribution can only be switched off
            button = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=_("Remove from this list"), valign=Gtk.Align.CENTER)
            button.add_css_class("flat")
            button.connect("clicked", lambda _b: self._change("remove", id=e["id"]))
            row.add_suffix(button)
        row.connect("notify::active", lambda r, _p: self._filling or self._change("switch", id=e["id"], on=r.get_active()))
        return row

    def _change(self, mode, **request):
        self.page.set_sensitive(False)  # one change at a time

        def done(data, err):
            self._show(data or self.data)
            if err:
                exchange.show_problems(self.win, _("Couldn’t change the autostart"), "", err)

        exchange.in_background(lambda: load(mode, **request), done)

    # ------------------------------------------------------------- choosing
    def _pick_script(self, when):
        def chosen(dialog, res):
            try:
                path = dialog.open_finish(res).get_path()
            except GLib.Error:
                return  # cancelled
            if path:
                self._change("script", when=when, path=path)
            else:
                exchange.show_problems(self.win, _("Couldn’t change the autostart"), _("Choose a file on this computer."))

        Gtk.FileDialog(title=_("Choose a Script")).open(self.win, None, chosen)

    def _pick_app(self):
        stack = Gtk.Stack()
        stack.add_named(Adw.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER), "loading")
        box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START, margin_top=12, margin_bottom=24,
                          margin_start=12, margin_end=12)
        box.add_css_class("boxed-list")
        box.set_placeholder(Gtk.Label(label=_("No programs found"), margin_top=24, margin_bottom=24))
        stack.add_named(Gtk.ScrolledWindow(child=Adw.Clamp(child=box), hscrollbar_policy=Gtk.PolicyType.NEVER), "list")
        search = Gtk.SearchEntry(placeholder_text=_("Search programs"), hexpand=True)
        box.set_filter_func(lambda row: all(w in row.words for w in search.get_text().lower().split()))
        search.connect("search-changed", lambda _e: box.invalidate_filter())
        view = Adw.ToolbarView(content=stack)
        view.add_top_bar(Adw.HeaderBar())
        view.add_top_bar(Adw.Clamp(child=search, margin_start=12, margin_end=12, margin_bottom=6))
        page = Adw.NavigationPage(title=_("Add Program"), child=view)
        self.nav.push(page)
        search.grab_focus()

        def loaded(data, err):
            if err:
                self.nav.pop()
                exchange.show_problems(self.win, _("Couldn’t read the installed programs"), "", err)
                return
            for a in data["apps"]:
                row = Adw.ActionRow(title=GLib.markup_escape_text(a["name"]), subtitle=GLib.markup_escape_text(a["detail"]),
                                    subtitle_lines=1, activatable=True)
                row.words = f"{a['name']} {a['detail']}".lower()
                row.add_prefix(image(a))
                row.connect("activated", lambda _r, i=a["id"]: (self.nav.pop(), self._change("app", id=i)))
                box.append(row)
            stack.set_visible_child_name("list")

        exchange.in_background(lambda: load("launchers"), loaded)
