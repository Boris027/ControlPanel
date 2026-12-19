# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The "Package sources" dialog: shows where Flatpak and Snap programs come from, adds and removes Flatpak sources."""
from gi.repository import Adw, GLib, Gtk

import backend
import exchange
from i18n import N_, _, ngettext

# Well-known sources: (name, title, address, description)
KNOWN = (
    ("flathub", "Flathub", "https://dl.flathub.org/repo/flathub.flatpakrepo",
     N_("The largest source of Flatpak programs")),
    ("flathub-beta", "Flathub Beta", "https://flathub.org/beta-repo/flathub-beta.flatpakrepo",
     N_("Test versions of programs on Flathub")),
    ("appcenter", "elementary AppCenter", "https://flatpak.elementary.io/repo.flatpakrepo",
     N_("Programs made for elementary OS")),
    ("cosmic", "COSMIC", "https://apt.pop-os.org/cosmic/cosmic.flatpakrepo",
     N_("Programs made for the COSMIC desktop")),
    ("gnome-nightly", "GNOME Nightly", "https://nightly.gnome.org/gnome-nightly.flatpakrepo",
     N_("Daily test versions of GNOME programs")),
)


def open_sources(win, parent=None):
    """`win` is the main window; `parent` the widget the dialog is shown over."""
    SourcesDialog(win).present(parent or win)


class SourcesDialog(Adw.Dialog):
    def __init__(self, win):
        super().__init__(title=_("Package sources"), content_width=560, content_height=680)
        self.win = win
        self.overlay = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.spinner = Adw.Spinner(width_request=18, height_request=18)
        header.pack_start(self.spinner)
        view.add_top_bar(header)
        self.page = Adw.PreferencesPage()
        view.set_content(self.page)
        self.overlay.set_child(view)
        self.set_child(self.overlay)
        self.groups = []
        if "flatpak" in backend.AVAILABLE:
            self._work(backend.flatpak_sources, self._show)
        else:
            self._show([])

    def _work(self, work, then, problem=None):
        """Run `work` in the background; the dialog can't be used meanwhile."""
        self.spinner.set_visible(True)
        self.page.set_sensitive(False)

        def done(res, err):
            self.spinner.set_visible(False)
            self.page.set_sensitive(True)
            if err:
                exchange.show_problems(self, problem or _("Couldn’t read the sources"), "", err)
            else:
                then(res)

        exchange.in_background(work, done)

    def _group(self, title, description=None):
        group = Adw.PreferencesGroup(title=title, description=description)
        self.page.add(group)
        self.groups.append(group)
        return group

    def _show(self, sources):
        for group in self.groups:
            self.page.remove(group)
        self.groups = []
        if "flatpak" in backend.AVAILABLE:
            self._show_flatpak(sources)
        else:
            self._group("Flatpak").add(Adw.ActionRow(
                title=_("Flatpak isn’t installed"),
                subtitle=_("Install the package “flatpak” with your system’s package manager to use it.")))
        snap = self._group("Snap")
        if "snap" in backend.AVAILABLE:
            snap.add(Adw.ActionRow(title="Snap Store", subtitle=_("Snap has only this store; others can’t be added.")))
        else:
            snap.add(Adw.ActionRow(
                title=_("Snap isn’t installed"),
                subtitle=_("Install the package “snapd” with your system’s package manager to use the Snap Store. "
                           "Not every distribution offers it.")))
        others = [m.label for m in backend.search_managers() if m.id not in ("flatpak", "snap")]
        if others:
            self._group(_("Your system")).add(Adw.ActionRow(
                title=", ".join(others), subtitle=_("These use the repositories set up in your operating system.")))

    def _show_flatpak(self, sources):
        group = self._group("Flatpak", _("Programs from all of these are found when you search."))
        for s in sources:
            parts = [s["url"], _("For all users") if s["installation"] != "user" else _("Only for you")]
            if s["filtered"]:
                parts.append(_("Your distribution only shows some of its programs"))
            if s["unsigned"]:
                parts.append("⚠ " + _("Not signed: changes made by others wouldn’t be noticed"))
            row = Adw.ActionRow(title=GLib.markup_escape_text(s["title"] or s["name"]),
                                subtitle=GLib.markup_escape_text("\n".join(parts)))
            btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text=_("Remove {name}").format(name=s["title"] or s["name"]))
            btn.add_css_class("flat")
            btn.connect("clicked", lambda _b, s=s: self._confirm_remove(s))
            row.add_suffix(btn)
            group.add(row)
        if not sources:
            group.add(Adw.ActionRow(title=_("No sources are set up yet")))

        have = {s["name"] for s in sources}
        missing = [k for k in KNOWN if k[0] not in have]
        add = self._group(_("Add a Flatpak source"),
                          _("Only add sources you trust: their programs run on your computer. Added for your user only."))
        for name, title, url, text in missing:
            row = Adw.ActionRow(title=title, subtitle=_(text))
            btn = Gtk.Button(label=_("Add"), valign=Gtk.Align.CENTER, tooltip_text=_("Add {name}").format(name=title))
            btn.connect("clicked", lambda _b, n=name, u=url, t=title: self._add(n, u, t))
            row.add_suffix(btn)
            add.add(row)
        entry = Adw.EntryRow(title=_("Other source: address ending in .flatpakrepo"), show_apply_button=True)
        entry.connect("apply", lambda e: self._add_address(e.get_text().strip()))
        add.add(entry)

    def _add_address(self, url):
        name = backend.source_name(url)
        if name:
            self._add(name, url, name)
        else:
            exchange.show_problems(self, _("This address can’t be used"),
                                   _("It must start with https:// and end in .flatpakrepo. You usually find it on the "
                                     "website of the program or store."))

    def _add(self, name, url, title):
        self._work(lambda: backend.add_flatpak_source(name, url),
                   lambda sources: self._changed(sources, _("{name} was added").format(name=title)),
                   _("Couldn’t add {name}").format(name=title))

    def _confirm_remove(self, s):
        name = s["title"] or s["name"]
        used = [p.name for p in self.win.programs if p.source == "flatpak" and p.kind != "unused"
                and p.extra.get("origin") == s["name"] and p.extra.get("installation") == s["installation"]]
        if used:
            text = ngettext("{n} installed program comes from it. Uninstall it first:",
                            "{n} installed programs come from it. Uninstall them first:", len(used)).format(n=len(used))
            exchange.show_problems(self, _("{name} is in use").format(name=name), text, "\n".join(sorted(used)))
            return
        dlg = Adw.AlertDialog(heading=_("Remove {name}?").format(name=name),
                              body=_("Its programs are no longer found when you search. You can add it again later."))
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("remove", _("Remove"))
        dlg.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_response(_d, response):
            if response == "remove":
                self._work(lambda: backend.remove_flatpak_source(s["name"], s["installation"]),
                           lambda sources: self._changed(sources, _("{name} was removed").format(name=name)),
                           _("Couldn’t remove {name}").format(name=name))

        dlg.connect("response", on_response)
        dlg.present(self)

    def _changed(self, sources, message):
        self._show(sources)
        self.overlay.add_toast(Adw.Toast(use_markup=False, title=message))
        self.win.sources_changed()


def preferences_row(win, dlg):
    row = Adw.ActionRow(title=_("Package sources"), activatable=True,
                        subtitle=_("See where programs come from, and add Flatpak sources"))
    row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
    row.connect("activated", lambda *_a: open_sources(win, dlg))
    return row
