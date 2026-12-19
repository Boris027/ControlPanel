# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The optional "Install" part of the main window: search all package managers of this system and install programs."""
import locale

from gi.repository import Adw, Gio, GLib, Gtk

import backend
import discover_ui
import exchange
import sources_ui
from i18n import _, load_settings, ngettext, save_settings
from pm import registry
from pm.base import rank

CATEGORY = "install"
MIN_LETTERS = 2


def is_install(category):
    return category == CATEGORY


def other_source(item):
    """Name of the Flatpak source, unless it is the usual one."""
    origin = item.extra.get("origin", "")
    return "" if origin == "flathub" else origin


class ResultRow(Gtk.Box):
    """One search result. Created once per visible slot and re-bound while scrolling."""

    def __init__(self, win):
        super().__init__(spacing=14)
        self.add_css_class("program-row")
        self.item = None
        self.icon = Gtk.Image(pixel_size=40, valign=Gtk.Align.CENTER)
        self.icon.add_css_class("icon-tile")
        self.append(self.icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True, spacing=2)
        self.title = Gtk.Label(xalign=0, ellipsize=3)
        self.title.add_css_class("row-title")
        self.sub = Gtk.Label(xalign=0, ellipsize=3)
        self.sub.add_css_class("row-sub")
        text.append(self.title)
        text.append(self.sub)
        self.append(text)
        self.chip = Gtk.Label(valign=Gtk.Align.CENTER)
        self.append(self.chip)
        self.button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.button.connect("clicked", lambda *_a: self.item and win.confirm_install(self.item))
        self.append(self.button)

    def bind(self, item):
        self.item = item
        self.title.set_label(item.name)
        self.sub.set_label("  ·  ".join(t for t in (item.version, other_source(item), item.summary.strip().split("\n", 1)[0]) if t)
                           or item.pkg)
        set_icon(self.icon, item)
        self.chip.set_css_classes(["chip", f"chip-{item.source}"])
        self.chip.set_label(registry.BY_ID[item.source].label)
        have = item.installed is not None
        self.button.set_label(_("Installed") if have else _("Install"))
        self.button.set_sensitive(not have)
        self.button.set_css_classes(["pill-small"] + ([] if have else ["suggested-action"]))
        self.button.set_tooltip_text(None if have else _("Install {name}").format(name=item.name))


def set_icon(image, item):
    if item.texture:
        image.set_from_paintable(item.texture)
        image.remove_css_class("generic")
    else:
        image.set_from_icon_name("cp-package-symbolic")
        image.add_css_class("generic")


class InstallMixin(discover_ui.DiscoverMixin):
    """Part of ControlPanelWindow. Each package manager is searched on its own; results show up as they arrive."""

    def _init_install(self):
        self.install_wanted = bool(load_settings().get("install", False))  # the setting
        self._install_row = None
        self._query = []           # the words that were searched for
        self._found = {}           # {manager id: [Program of kind "available"]} for self._query
        self._search_errors = {}   # {manager id: text}
        self._searching = {}       # {manager id: the words it is busy with}
        self._added = set()        # results installed since the app was started (some only show up after a restart)
        self._kind = None          # the chosen filter: a manager id, or None for all
        self._kind_buttons = {}
        self._init_discover()

    @property
    def install_enabled(self):
        """Switched on, and possible on the operating system that was detected."""
        return self.install_wanted and self.system is not None and bool(backend.search_managers())

    # ------------------------------------------------------------------ UI
    def _install_preferences(self, dlg):
        group = Adw.PreferencesGroup(title=_("Install programs"))
        row = self._install_row = Adw.SwitchRow(title=_("Show the Install section"))
        self._refresh_install_row()
        row.connect("notify::active", lambda r, _p: r.is_sensitive() and self.set_install_enabled(r.get_active()))
        group.add(row)
        group.add(sources_ui.preferences_row(self, dlg))
        return group

    def _refresh_install_row(self):
        """The switch can only be used once the system is known and supported. Also called after each scan."""
        row = self._install_row
        if row is None:
            return
        managers = backend.search_managers() if self.system is not None else []
        if self.system is None:
            text = _("Your system hasn’t been detected yet.")
        elif not managers:
            text = _("Not available: no supported package manager was found on {system}.").format(
                system=self.system["pretty"])
        else:
            text = _("Search for new programs and install them. On your system: {names}.").format(
                names=", ".join(m.label for m in managers))
        row.set_subtitle(GLib.markup_escape_text(text))
        row.set_sensitive(bool(managers))
        row.set_active(self.install_enabled)

    def set_install_enabled(self, on):
        if on == self.install_enabled or (on and not backend.search_managers()):
            return
        self.install_wanted = on
        data = load_settings()
        data["install"] = on
        save_settings(data)
        if not on and is_install(self.category):
            self.category = "apps"
        self._refresh_categories()

    def _install_categories(self):
        if not self.install_enabled:
            return []
        return [(CATEGORY, _("Install programs"), "cp-store-symbolic", lambda p: False)]

    def _build_install_page(self):
        from window import Program
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=8, margin_bottom=8,
                       margin_start=12, margin_end=12)
        title = Gtk.Label(label=_("Install programs"), xalign=0, wrap=True)
        title.add_css_class("hero-title")
        head.append(title)
        self.find_entry = Gtk.SearchEntry(placeholder_text=_("Search for a program, for example “video player”…"),
                                          search_delay=600)
        self.find_entry.add_css_class("find-entry")
        self.find_entry.connect("search-changed", lambda e: self.find_programs(e.get_text()))
        self.find_entry.connect("activate", lambda e: self.find_programs(e.get_text(), again=True))
        head.append(self.find_entry)
        self.kind_box = discover_ui.pill_box()
        discover = self._build_discover()
        pills = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        pills.append(self.kind_box)
        pills.append(self.section_box)
        kinds = Gtk.Box(spacing=12)
        if isinstance(self.kind_box, Gtk.Box):  # libadwaita before 1.7: one line that scrolls, with the scrollbar below it
            pills.set_orientation(Gtk.Orientation.HORIZONTAL)
            kinds.append(Gtk.ScrolledWindow(child=pills, vscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=True, overlay_scrolling=False,
                                            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, propagate_natural_height=True))
        else:  # the buttons that don't fit go to a second line
            kinds.append(pills)
        sources = Gtk.Button(label=_("Sources…"), valign=Gtk.Align.START,
                             tooltip_text=_("See where programs come from, and add Flatpak sources"))
        sources.add_css_class("flat")
        sources.connect("clicked", lambda *_a: sources_ui.open_sources(self))
        kinds.append(sources)
        head.append(kinds)
        self.find_status = Gtk.Box(spacing=8, visible=False)
        self.find_spinner = Adw.Spinner(width_request=16, height_request=16)
        self.find_text = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self.find_text.add_css_class("dim-label")
        self.find_details = Gtk.Button(label=_("Details"), valign=Gtk.Align.CENTER)
        self.find_details.add_css_class("flat")
        self.find_details.connect("clicked", lambda *_a: self._show_search_errors())
        for w in (self.find_spinner, self.find_text, self.find_details):
            self.find_status.append(w)
        head.append(self.find_status)
        page.append(Adw.Clamp(child=head, maximum_size=940, tightening_threshold=700))

        self.flathub_banner = Adw.Banner(title=_("Flathub, the largest source of Flatpak programs, isn’t set up."),
                                         button_label=_("Add Flathub"))
        self.flathub_banner.connect("button-clicked", lambda *_a: self._add_flathub())
        page.append(self.flathub_banner)

        self.found_store = Gio.ListStore.new(Program)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _f, li: li.set_child(ResultRow(self)))
        factory.connect("bind", lambda _f, li: li.get_child().bind(li.get_item()))
        lv = Gtk.ListView(model=Gtk.NoSelection(model=self.found_store), factory=factory, single_click_activate=True)
        lv.add_css_class("programs")
        lv.connect("activate", lambda _lv, pos: self.show_result(self.found_store.get_item(pos)))
        self.found_list = lv
        self.found_scroll = scroll = Gtk.ScrolledWindow(child=Adw.ClampScrollable(child=lv, maximum_size=940, tightening_threshold=700),
                                    vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.find_empty = Adw.StatusPage(icon_name="system-search-symbolic", vexpand=True)
        self.find_stack = Gtk.Stack(vexpand=True)
        self.find_stack.add_named(scroll, "list")
        self.find_stack.add_named(self.find_empty, "empty")
        self.find_stack.add_named(discover, "discover")
        page.append(self.find_stack)
        self.stack.add_named(page, CATEGORY)

    def _set_install_mode(self, on):
        """Hide what only makes sense for lists of installed programs, and send typed text to the right search field."""
        for w in (self.hero, self.select_btn, self.search_btn, self.sort_btn):
            w.set_visible(not on)
        if on:
            self.search_btn.set_active(False)
        self.search_bar.set_key_capture_widget(None if on else self)
        self.find_entry.set_key_capture_widget(self if on else None)

    def _update_install_view(self):
        """The install half of _update_view()."""
        if self.system is None:
            return  # keep showing the spinner (or the error)
        self._refresh_kinds()
        self._refresh_found()
        self.flathub_banner.set_revealed(backend.lacks_flathub())
        self.stack.set_visible_child_name(CATEGORY)

    def _refresh_kinds(self):
        """The filter buttons: "All" and one per package manager, with the number of results."""
        managers = backend.search_managers()
        wanted = [None] + [m.id for m in managers]
        if self._kind not in wanted:
            self._kind = None
        if list(self._kind_buttons) != wanted:
            while (child := self.kind_box.get_first_child()) is not None:
                self.kind_box.remove(child)
            self._kind_buttons = {}
            for mid in wanted:
                btn = Gtk.ToggleButton(active=mid == self._kind, group=self._kind_buttons.get(None))
                btn.add_css_class("kind-filter")
                btn.connect("toggled", self._on_kind, mid)
                self._kind_buttons[mid] = btn
                self.kind_box.append(btn)
        for mid, btn in self._kind_buttons.items():
            text = _("All") if mid is None else registry.BY_ID[mid].label
            if self._query and (mid is None or mid in self._found):
                n = len(self._found[mid]) if mid else sum(map(len, self._found.values()))
                text += f"  {n}"
            btn.set_label(text)

    def _on_kind(self, btn, mid):
        if btn.get_active() and mid != self._kind:
            self._kind = mid
            self._refresh_found()

    def _refresh_found(self):
        """Show the results so far, best matches first."""
        order = {m.id: n for n, m in enumerate(registry.MANAGERS)}

        def key(p):
            score = rank(self._query, p.summary, p.name, *([p.pkg, p.pkg.split(".")[-1]] if p.source == "flatpak" else []))
            # A whole program usually beats the pieces that distributions split it into.
            return 9 if score is None else score, p.extra.get("branch", "stable") != "stable", p.source != "flatpak", len(p.name), p.sort_name, order[p.source]

        shown = sorted((p for mid, ps in self._found.items() if self._kind in (None, mid) for p in ps), key=key)
        self._mark_installed(shown)
        at_top = self.found_scroll.get_vadjustment().get_value() < 40
        self.found_store.splice(0, self.found_store.get_n_items(), shown)
        if shown and at_top:  # else better matches that arrive later would end up above the visible part
            self.found_list.scroll_to(0, Gtk.ListScrollFlags.NONE, None)

        browsing = not self._query and bool(backend.browse_managers())
        self.kind_box.set_visible(not browsing)
        self.section_box.set_visible(browsing)
        if browsing:
            self.find_status.set_visible(False)
            self.find_stack.set_visible_child_name("discover")
            self._refresh_discover()
            return
        mine = [m for m in backend.search_managers() if self._kind in (None, m.id)]
        busy = [m.label for m in mine if self._query and m.id not in self._found and m.id not in self._search_errors]
        failed = [m.label for m in mine if m.id in self._search_errors]
        self.find_spinner.set_visible(bool(busy))
        self.find_details.set_visible(bool(failed) and not busy)
        self.find_text.set_label(_("Searching {names}…").format(names=", ".join(busy)) if busy else
                                 _("Couldn’t search {names}.").format(names=", ".join(failed)) if failed else "")
        self.find_status.set_visible(bool(busy or failed))
        if not self._query:
            self.find_empty.set_title(_("What are you looking for?"))
            self.find_empty.set_description(_("Only programs made for your system are shown, from: {names}.").format(
                names=GLib.markup_escape_text(", ".join(m.label for m in mine))))
        elif busy:
            self.find_empty.set_title(_("Searching…"))
            self.find_empty.set_description(None)
        else:
            self.find_empty.set_title(_("No results"))
            self.find_empty.set_description(_("Try a different search."))
        self.find_stack.set_visible_child_name("list" if shown else "empty")

    def _mark_installed(self, results):
        have = {}
        for p in self.programs:
            if p.kind != "unused":
                # AUR packages count as Pacman's where no AUR helper is installed.
                names = {p.pkg, *(p.extra.get(k) for k in ("package", "attr", "token"))} - {None, ""}
                if p.source == "flatpak":  # the test version of an installed program is another program
                    names = {f"{p.pkg}//{p.extra.get('branch')}"}
                for name in names:
                    have.setdefault(("pacman" if p.source == "aur" else p.source, name), p)
        for r in results:
            source = "pacman" if r.source == "aur" else r.source
            names = [f"{r.pkg}//{r.extra['branch']}"] if r.source == "flatpak" else [r.pkg] if r.source in (
                "rpm", "zypper") else [r.pkg, r.extra.get("package"), r.extra.get("attr")]
            r.installed = next((have[source, n] for n in names if n and (source, n) in have), None)
            if r.installed:
                self._added.discard(r.key)  # from now on the scan knows better: it may be uninstalled again
            elif r.key in self._added or r.extra.get("in_system"):
                r.installed = r  # installed, but not in our list: waits for a restart, or part of the system image

    # ----------------------------------------------------------- searching
    def find_programs(self, text, again=False):
        words = text.lower().split()
        if len("".join(words)) < MIN_LETTERS:
            words = []
        if words == self._query and not (again and self._search_errors):
            return
        self._query = words
        self.found_scroll.get_vadjustment().set_value(0)
        self._found, self._search_errors = {}, {}
        for m in backend.search_managers() if words else []:
            self._search_in(m.id)
        if is_install(self.category):
            self._update_install_view()

    def _search_in(self, mid):
        """One search at a time per package manager. If the words changed meanwhile, it searches again."""
        if mid in self._searching:
            return
        words = self._searching[mid] = self._query

        def done(records, err):
            from window import Program
            del self._searching[mid]
            if words is not self._query:
                if self._query and self.install_enabled:
                    self._search_in(mid)
                return
            if err:
                self._search_errors[mid] = err
            else:
                programs = [Program(d) for d in records]
                self._found[mid] = [p for p in programs if registry.BY_ID[mid].can_get(p)]
            if is_install(self.category):
                self._update_install_view()

        exchange.in_background(lambda: backend.search(mid, words), done)

    def _show_search_errors(self):
        exchange.show_problems(self, _("Some sources couldn’t be searched"), "", "\n\n".join(
            f"{registry.BY_ID[mid].label}: {text}" for mid, text in self._search_errors.items()))

    def _add_flathub(self):
        self.flathub_banner.set_sensitive(False)

        def done(_res, err):
            self.flathub_banner.set_sensitive(True)
            if err:
                exchange.show_problems(self, _("Couldn’t add Flathub"), "", err)
            else:
                self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Flathub was added")))
                self.sources_changed()

        name, _title, url, _text = sources_ui.KNOWN[0]
        exchange.in_background(lambda: backend.add_flatpak_source(name, url), done)

    def sources_changed(self):
        """Flatpak sources were added or removed: search them again."""
        self._reload_catalogue()
        self._found.pop("flatpak", None)
        self._search_errors.pop("flatpak", None)
        self._query = list(self._query)  # a search that is still running doesn't know the change: ignore its answer
        if self._query and self.install_enabled:
            self._search_in("flatpak")
        if is_install(self.category) and self.system is not None:
            self._update_install_view()

    # ------------------------------------------------------------- details
    @staticmethod
    def _web_page(p):
        if p.source == "flatpak" and p.extra.get("origin") == "flathub":
            return "https://flathub.org/apps/" + p.pkg
        if p.source == "snap":
            return "https://snapcraft.io/" + p.pkg
        if p.source == "aur":
            return "https://aur.archlinux.org/packages/" + p.pkg
        return None

    def show_result(self, p):
        if p.installed not in (None, p):
            self.show_details(p.installed)
            return
        from window import fmt_size
        dlg = Adw.Dialog(content_width=440, content_height=660, title=p.name)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=24,
                       margin_start=18, margin_end=18)
        img = Gtk.Image(pixel_size=88, halign=Gtk.Align.CENTER)
        set_icon(img, p)
        page.append(img)
        for text, css in ((p.name, "title-1"), (p.summary, "dim-label")):
            if text:
                lbl = Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER)
                lbl.add_css_class(css)
                page.append(lbl)
        rows = [(_("Source"), registry.BY_ID[p.source].label), (_("Package"), p.pkg), (_("Version"), p.version),
                (_("To download"), fmt_size(p.size) if p.size else ""),
                (_("Repository"), p.extra.get("repository") or p.extra.get("origin")),
                (_("Publisher"), (p.extra.get("publisher") or "") + ("  ✓" if p.extra.get("verified") else "")),
                (_("Installations in the last month"), locale.format_string("%d", p.extra["installs"], grouping=True)
                 if p.extra.get("installs") else "")]
        group = Adw.PreferencesGroup(margin_top=18)
        for title, value in rows:
            if value:
                row = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(value), subtitle_selectable=True)
                row.add_css_class("property")
                group.add(row)
        page.append(group)
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, halign=Gtk.Align.CENTER, margin_top=18)
        btn = Gtk.Button(label=_("Installed") if p.installed else _("Install…"), sensitive=p.installed is None)
        btn.add_css_class("suggested-action")
        btn.add_css_class("pill")
        btn.connect("clicked", lambda *_a: (dlg.close(), self.confirm_install(p)))
        buttons.append(btn)
        if self._web_page(p):
            buttons.append(Gtk.LinkButton(uri=self._web_page(p), label=_("Show web page")))
        page.append(buttons)
        tv.set_content(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER))
        dlg.set_child(tv)
        dlg.present(self)

    # ---------------------------------------------------------- installing
    def confirm_install(self, p):
        from window import fmt_size
        m = registry.BY_ID[p.source]
        dlg = Adw.AlertDialog(heading=_("Install {name}?").format(name=p.name))
        notes = [_("From {source}. Other packages it needs are installed too.").format(source=m.label)
                 if p.source != "slackware" else _("From {source}.").format(source=m.label)]
        if p.size:
            notes.append(_("{size} to download.").format(size=fmt_size(p.size)))
        if m.get_note:
            notes.append(_(m.get_note))
        if p.extra.get("classic"):
            notes.append(_("This snap isn’t isolated: it can access your whole system."))
        if backend.asks_password(p):
            notes.append(_("You’ll be asked for your password."))
        dlg.set_body("\n".join(notes))
        if p.source == "aur":
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            text = _("AUR packages are made by other users and nobody checks them. Look at the build script and only "
                     "install what you trust.")
            if p.extra.get("outdated"):
                text += "\n" + _("This package is marked as out of date.")
            warn = Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER)
            warn.add_css_class("warning")
            box.append(warn)
            base = GLib.Uri.escape_string(p.extra["base"], None, False)
            box.append(Gtk.LinkButton(uri=f"https://aur.archlinux.org/cgit/aur.git/tree/PKGBUILD?h={base}",
                                      label=_("Show build script")))
            dlg.set_extra_child(box)
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("install", _("Install"))
        dlg.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel" if p.source == "aur" else "install")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: self.start_install(p) if r == "install" else None)
        dlg.present(self)

    def start_install(self, p):
        self.run_steps(backend.build_get_steps(p), _("Installing {label}…"), lambda res, err: self._installed(p, res, err))

    def _installed(self, p, results, err):
        failed = [r for r in results if not r.ok]
        if failed or err:
            output = err or "\n\n".join(r.output or _("The command failed without output "
                                                      "(the password prompt may have been cancelled).") for r in failed)
            hint = registry.BY_ID[p.source].install_hint(output)
            exchange.show_problems(self, _("{name} couldn’t be installed").format(name=p.name),
                                   _(hint) if hint else "", output)
        else:
            self._added.add(p.key)
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=ngettext("Installed {n} program", "Installed {n} programs", 1).format(n=1)
                                            + f": {p.name}"))
            if any(backend.needs_restart(r) for r in results):
                self.restart_needed = True
                self.restart_banner.set_revealed(True)
        self.load()
