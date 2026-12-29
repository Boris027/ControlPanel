# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The "Free up space" section (can be switched off): what fills the disk and can be deleted safely (see space.py)."""
from gi.repository import Adw, GLib, Gtk

import backend
import exchange
from pm import registry
from pm.base import Manager
from i18n import N_, _, ngettext, load_settings, save_settings

CATEGORY = "space"
# Lists of what nothing needs any more. The first is a section of its own, with everything, while this section is switched off.
UNUSED = "unused"
UNUSED_FLATPAK = "unused-flatpak"
# id: (title, what it is and what deleting it means)
ITEMS = {
    "trash": (N_("Trash"), N_("The files in the trash of your home folder. They can’t be brought back afterwards.")),
    "crashes": (N_("Crash reports"), N_("Copies of the memory of programs that crashed. Only developers need them, to find the fault.")),
    "journal": (N_("System log"), N_("Old messages of the system and its services. The newest 200 MB stay.")),
    "thumbnails": (N_("Thumbnails"), N_("Small preview copies that the file manager made. Your pictures and videos themselves are not deleted. "
                                        "The previews are made again when you open a folder.")),
    "packages": (N_("Downloaded packages"), N_("Packages that your package manager kept after installing them. They are downloaded again "
                                               "if they are needed.")),
    "kernels": (N_("Old kernels"), N_("Kernels that were replaced by updates. The one that runs now and the two newest stay, so you can "
                                      "still start an older one.")),
    "snaps": (N_("Old versions of Snaps"), N_("Snap keeps the previous version of every program after an update. The versions you use stay, but you "
                                              "can’t go back to an older one afterwards.")),
    "nix": (N_("Old versions of Nix"), N_("Earlier states of your system or programs, and packages that nothing uses any more. The current one and "
                                          "the two newest others stay, so you can still go back.")),
}


def is_space(category):
    return category == CATEGORY


def is_unused(category):
    return category in (UNUSED, UNUSED_FLATPAK)


def back_button(clicked):
    button = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=_("Back"), valign=Gtk.Align.CENTER, halign=Gtk.Align.START)
    button.add_css_class("flat")
    button.connect("clicked", lambda _b: clicked())
    return button


def texts(iid):
    """(title, explanation) of an item. The trash of another disk is "trash:" and where the disk is mounted."""
    kind, _sep, disk = iid.partition(":")
    if disk:
        return (_("Trash on {disk}").format(disk=disk),
                _("The files in your trash on this disk. They can’t be brought back afterwards."))
    return tuple(_(t) for t in ITEMS[kind])


def describe(entry):
    """The second line of an entry: where it was, how many files it stands for and from when it is."""
    from window import fmt_date
    parts = [entry["where"]] if entry["where"] else []
    if entry["count"]:
        parts.append(ngettext("{n} file", "{n} files", entry["count"]).format(n=entry["count"]))
    if entry["date"]:
        parts.append((_("latest: {date}") if entry["count"] > 1 else "{date}").format(date=fmt_date(entry["date"])))
    return "  ·  ".join(parts)


class SpaceMixin:
    """Part of ControlPanelWindow."""

    def _init_space(self):
        self.space_enabled = bool(load_settings()["space"])
        self.space_info = None  # what backend.scan_space() returned
        self._space_error = ""
        self.space_shown = None  # id of the item whose contents are shown, None for the overview
        self._space_loading = self._space_again = False

    def _space_categories(self):
        return [(CATEGORY, _("Free up space"), "drive-harddisk-symbolic", lambda p: False)] if self.space_enabled else []

    def _space_preferences(self):
        group = Adw.PreferencesGroup(title=_("Disk space"))
        row = Adw.SwitchRow(title=_("Show the Free up space section"), active=self.space_enabled, subtitle=_(
            "See how much space old logs, caches, kernels and the trash take up, and delete what you don’t need."))
        row.connect("notify::active", lambda r, _p: self.set_space_enabled(r.get_active()))
        group.add(row)
        return group

    def set_space_enabled(self, on):
        if on == self.space_enabled:
            return
        self.space_enabled = on
        if is_unused(self.category):
            self.category = CATEGORY if on else UNUSED
        save_settings(dict(load_settings(), space=on))
        if not on and is_space(self.category):
            self.category = "apps"
        self._refresh_categories()

    # ---------------------------------------------------------------- page
    def _build_space_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=8, margin_bottom=24, margin_start=12,
                       margin_end=12)
        self.space_title = Gtk.Label(xalign=0, wrap=True, wrap_mode=2, hexpand=True)  # WORD_CHAR: long words in narrow windows
        self.space_title.add_css_class("hero-title")
        self.space_back = back_button(lambda: self.show_space_item(None))
        self.space_delete = Gtk.Button(label=_("Delete…"), valign=Gtk.Align.CENTER)
        self.space_delete.add_css_class("destructive-action")
        self.space_delete.add_css_class("pill")
        self.space_delete.connect("clicked", lambda b: self._ask_space(self.space_shown, b))
        head = Gtk.Box(spacing=12)
        for w in (self.space_back, self.space_title, self.space_delete):
            head.append(w)
        page.append(head)
        self.space_blurb = Gtk.Label(xalign=0, wrap=True)
        self.space_blurb.add_css_class("hero-sub")
        page.append(self.space_blurb)
        self.space_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.space_empty = Adw.StatusPage(vexpand=True)
        self.space_stack = Gtk.Stack(vexpand=True, vhomogeneous=False)
        self.space_stack.add_named(Adw.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER), "loading")
        self.space_stack.add_named(self.space_box, "list")
        self.space_stack.add_named(self.space_empty, "empty")
        page.append(self.space_stack)
        self.space_scroll = Gtk.ScrolledWindow(child=Adw.Clamp(child=page, maximum_size=940, tightening_threshold=700),
                                               hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(self.space_scroll, CATEGORY)

    def show_space_item(self, iid):
        """Show what an item consists of, or the overview again (None)."""
        self.space_shown = iid
        self._fill_space()
        self.space_scroll.get_vadjustment().set_value(0)

    @staticmethod
    def _split_unused(categories):
        """Flatpak's runtimes get a list of their own here, apart from the packages of the system."""
        out = []
        for c in categories:
            if c[0] != UNUSED:
                out.append(c)
                continue
            managers = [registry.BY_ID[i] for i in backend.AVAILABLE if i in registry.BY_ID and i != "flatpak"]
            if any(type(m).scan_unused is not Manager.scan_unused for m in managers):
                out.append((*c[:3], lambda p: p.kind == "unused" and p.source != "flatpak"))
            if "flatpak" in backend.AVAILABLE:
                out.append((UNUSED_FLATPAK, _("Unused Flatpak runtimes"), c[2], lambda p: p.kind == "unused" and p.source == "flatpak"))
        return out

    def no_unused(self, category=None):
        return _("No unused runtimes were found.") if (category or self.category) == UNUSED_FLATPAK else _("No unused dependencies were found.")

    def _space_unused(self):
        """[(category, title, its programs)] of the lists of unused dependencies that this system has."""
        return [(cid, title, [p for p in self.programs if unused(p)]) for cid, title, _icon, unused in self.categories if is_unused(cid)]

    def _update_space_view(self):
        """The "Free up space" part of _update_view()."""
        if self.system is None:
            return  # keep showing the spinner (or the error)
        self.stack.set_visible_child_name(CATEGORY)
        if self.space_info is None and not self._space_error:
            self.load_space()
        self._fill_space()

    def load_space(self):
        if self._space_loading:
            self._space_again = True  # something changed while it was being measured
            return
        self._space_loading = True
        exchange.in_background(backend.scan_space, self._space_loaded)

    def _space_loaded(self, info, err):
        self._space_loading = False
        if self._space_again:
            self._space_again = False
            self.load_space()
            return
        self.space_info, self._space_error = info, err or ""
        self._fill_space()

    def _fill_space(self):
        from window import fmt_size
        info = self.space_info
        items = info["items"] if info else []
        shown = next((i for i in items if i["id"] == self.space_shown), None)
        if shown is None:
            self.space_shown = None  # nothing is left of it
        self.space_back.set_visible(shown is not None)
        self.space_delete.set_visible(shown is not None)
        if shown:
            title, text = texts(shown["id"])
            self.space_title.set_label(title)
            self.space_blurb.set_label(text + " " + _("{size} will be freed.").format(size=fmt_size(shown["size"])))
            self._show_space_rows(self._space_entries(shown))
            return
        unused = self._space_unused()
        total = sum(i["size"] for i in items) + sum(p.size for _cid, _title, programs in unused for p in programs)
        self.space_title.set_label(_("Free up space"))
        self.space_blurb.set_label(_("{size} can be freed. Your programs, their settings and your documents are not touched.").format(
            size=fmt_size(total)) if total and info else
            _("Things that fill your disk and that nothing needs any more. Your programs, their settings and your documents are not touched."))
        if self._space_error or (info and not items and not any(programs for _cid, _title, programs in unused)):
            failed = self._space_error or "\n".join(info["errors"])
            self.space_empty.set_icon_name("dialog-error-symbolic" if failed else "cp-select-symbolic")
            self.space_empty.set_title(_("Couldn’t check the disk space") if failed else _("Nothing to clean up"))
            self.space_empty.set_description(GLib.markup_escape_text(failed[-600:]))
            self.space_stack.set_visible_child_name("empty")
        elif info is None:
            self.space_stack.set_visible_child_name("loading")
        else:
            self._show_space_rows(self._space_overview(items, unused))

    def _show_space_rows(self, rows):
        while (child := self.space_box.get_first_child()) is not None:
            self.space_box.remove(child)
        group = Adw.PreferencesGroup()
        for row in rows:
            group.add(row)
        self.space_box.append(group)
        self.space_stack.set_visible_child_name("list")

    def _space_overview(self, items, unused):
        from window import CATEGORY_BLURB
        rows = [(i["size"], *texts(i["id"]), lambda i=i: self.show_space_item(i["id"]),
                 lambda b, i=i: self._ask_space(i["id"], b)) for i in items]
        for cid, title, programs in unused:  # they stay when there are none: they aren't in the sidebar now
            rows.append((sum(p.size for p in programs), title, _(CATEGORY_BLURB[cid]) if programs else self.no_unused(cid),
                         lambda c=cid: self.show_category(c),
                         (lambda _b, p=programs: self.confirm_uninstall(p)) if programs else None))
        for size, title, text, clicked, delete in sorted(rows, key=lambda r: -r[0]):
            row = self._space_row(title, text, size)
            row.set_activatable(True)
            row.connect("activated", lambda _r, c=clicked: c())
            if delete:
                button = Gtk.Button(label=_("Delete…"), valign=Gtk.Align.CENTER)
                button.connect("clicked", delete)
                row.add_suffix(button)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            yield row

    def _space_entries(self, item):
        for e in item["entries"]:
            yield self._space_row(e["name"], describe(e), e["size"])
        if item["more"]:
            yield Adw.ActionRow(title=_("… and {n} more").format(n=item["more"]))

    @staticmethod
    def _space_row(title, text, size):
        from window import fmt_size
        row = Adw.ActionRow(use_markup=False, subtitle_lines=0)  # use_markup first: names may contain "&"
        row.set_title(title)
        row.set_subtitle(text)
        label = Gtk.Label(label=fmt_size(size))
        label.add_css_class("numeric")
        row.add_suffix(label)
        return row

    # ------------------------------------------------------------ deleting
    def _ask_space(self, iid, button):
        """Measure again first: the dialog must show what is there now, for example in the trash."""
        if self.updating:
            self.warn_updating()
            return
        button.set_sensitive(False)

        def done(info, err):
            button.set_sensitive(True)
            self.space_info, self._space_error = info, err or ""
            self._fill_space()
            it = next((i for i in info["items"] if i["id"] == iid), None) if info else None
            if it and not self.get_visible_dialog():
                self.confirm_space(it)

        exchange.in_background(backend.scan_space, done)

    def confirm_space(self, it):
        from window import fmt_size
        title, text = texts(it["id"])
        lines = [text, _("{size} will be freed.").format(size=fmt_size(it["size"]))]
        if it["root"]:
            lines.append(_("You’ll be asked for your password."))
        dlg = Adw.AlertDialog(heading=_("Delete “{name}”?").format(name=title), body="\n\n".join(lines))
        if it["entries"] and it["id"].partition(":")[0] in ("trash", "kernels", "snaps", "nix"):  # these can't be guessed from the title
            names = "\n".join(f"•  {e['name']}" for e in it["entries"]) + ("\n…" if it["more"] else "")
            label = Gtk.Label(label=names, xalign=0, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12, wrap=True,
                              wrap_mode=2)  # Pango.WrapMode.WORD_CHAR: file names can be one long word
            scroll = Gtk.ScrolledWindow(child=label, max_content_height=200, propagate_natural_height=True)
            scroll.add_css_class("card")
            dlg.set_extra_child(scroll)
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("go", _("Delete"))
        dlg.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "go" and not self.updating and self.run_steps(
            backend.build_space_steps(it, title), _("Deleting {label}…"), lambda res, err: self._space_done(it, res, err)))
        dlg.present(self)

    def _space_done(self, it, results, err):
        from window import fmt_size
        failed = [r for r in results if not r.ok]
        if failed or err:
            output = err or "\n\n".join(r.output for r in failed)
            dismissed = "Request dismissed" in output or "Not authorized" in output
            exchange.show_problems(self, _("Not everything could be deleted"), _(
                "The password wasn’t entered, so nothing was changed.") if dismissed else "", output)
        else:
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("{size} freed").format(size=fmt_size(it["size"]))))
        self.load_space()
        if it["id"] in ("kernels", "nix"):
            self.load()  # they are in the lists of installed packages too
