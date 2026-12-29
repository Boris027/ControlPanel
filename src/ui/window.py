# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
import base64
import locale
import threading
from concurrent.futures import ThreadPoolExecutor

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk  # noqa: E402

import backend  # noqa: E402
import boxes_ui  # noqa: E402
import exchange  # noqa: E402
import health_ui  # noqa: E402
import install_ui  # noqa: E402
import package_ui  # noqa: E402
import repair_ui  # noqa: E402
import reset_ui  # noqa: E402
import updates_ui  # noqa: E402
import drivers_ui  # noqa: E402
import space_ui  # noqa: E402
import autostart_ui  # noqa: E402
import defaults_ui  # noqa: E402
import sysinfo_window  # noqa: E402
from boxes_ui import is_boxes  # noqa: E402
from drivers_ui import is_drivers  # noqa: E402
from install_ui import is_install  # noqa: E402
from pm import registry  # noqa: E402
from pm.base import Manager  # noqa: E402
from repair_ui import is_repair  # noqa: E402
from space_ui import UNUSED_FLATPAK, back_button, is_space, is_unused  # noqa: E402
from updates_ui import is_updates  # noqa: E402
from i18n import LANGUAGES, N_, _, ngettext, save_settings, load_settings  # noqa: E402

CATEGORY_BLURB = {
    "unused": N_("Libraries and runtimes that were installed for other programs and that nothing needs anymore. Only what can "
                 "really be removed is listed. Safe to remove."),
    UNUSED_FLATPAK: N_("Runtimes and extensions that none of your Flatpak programs uses any more. Safe to remove."),
    "packages": N_("Every package of your distribution, libraries included. Be careful in here."),
}


def has_list(category):
    """Does this sidebar section show a list of programs that can be searched, sorted and selected?"""
    return not is_install(category) and not is_page(category)


def is_page(category):
    """A section with a page of its own, without anything that can be searched?"""
    return is_repair(category) or is_boxes(category) or is_drivers(category) or is_space(category)


def build_categories():
    """Sidebar sections as (id, title, icon, predicate): only for package managers found on this system."""
    registry.BY_ID["fwupd"].label = _(type(registry.BY_ID["fwupd"]).label)  # the only one whose name is no product
    managers = [registry.BY_ID[i] for i in backend.AVAILABLE if i in registry.BY_ID and registry.BY_ID[i].programs]
    cats = [("apps", _("All programs"), "view-app-grid-symbolic", lambda p: p.kind == "app")]
    for m in managers:
        if m.system and m.app_detect:
            title = _(m.cat_title) if m.cat_title else _("{name} apps").format(name=m.label)
            cats.append((m.id, title, m.icon, lambda p, i=m.id: p.source == i and p.kind == "app"))
        else:
            cats.append((m.id, _(m.cat_title) if m.cat_title else m.label, m.icon,
                         lambda p, i=m.id: p.source == i and p.kind in ("app", "package")))
    if any(type(m).scan_unused is not Manager.scan_unused for m in managers):
        cats.append(("unused", _("Unused dependencies"), "edit-clear-all-symbolic", lambda p: p.kind == "unused"))
    system_ids = {m.id for m in managers if m.system and m.app_detect}
    if system_ids:
        cats.append(("packages", _("System packages"), "preferences-system-symbolic",
                     lambda p: p.source in system_ids and p.kind in ("app", "package")))
    return cats


def fmt_size(n):
    return GLib.format_size(int(n)) if n else "—"


def fmt_date(ts):
    if not ts:
        return "—"
    return GLib.DateTime.new_from_unix_local(int(ts)).format("%x")


def make_texture(icon):
    raw = base64.b64decode(icon["data"])
    gbytes = GLib.Bytes.new(raw)
    try:
        stream = Gio.MemoryInputStream.new_from_bytes(gbytes)
        pb = GdkPixbuf.Pixbuf.new_from_stream_at_scale(stream, 96, 96, True, None)
        return Gdk.Texture.new_for_pixbuf(pb)
    except GLib.Error:
        try:
            return Gdk.Texture.new_from_bytes(gbytes)
        except GLib.Error:
            return None


def load_icons(items):
    """Decode the icons of a scan, in the thread that scanned: in the window it would hold up the list."""
    with_icon = [d for d in items if d.get("icon")]
    with ThreadPoolExecutor(4) as pool:
        for d, texture in zip(with_icon, pool.map(lambda d: make_texture(d["icon"]), with_icon)):
            d["icon"], d["texture"] = None, texture


class Program(GObject.Object):
    selected = GObject.Property(type=bool, default=False)

    def __init__(self, d):
        super().__init__()
        self.key = d["key"]
        self.source = d["source"]
        self.pkg = d["pkg"]
        self.name = d["name"]
        self.summary = d.get("summary", "")
        self.version = d.get("version", "")
        self.size = d.get("size", 0)
        self.date = d.get("date", 0)
        self.kind = d.get("kind", "app")
        self.protected = d.get("protected", False)
        self.extra = d.get("extra", {})
        self._icon = d.get("icon")
        self._texture = d.get("texture")  # load_icons() did it already
        self._texture_loaded = self._texture is not None
        self.installed = None  # updates and search results: the installed Program it belongs to
        self._prepare()

    def _prepare(self):
        self.search_text = f"{self.name} {self.pkg} {self.summary}".lower()
        self.sort_name = self.name.casefold()

    def link(self, program):
        """Give an update the name, icon and current version of the installed program."""
        self.installed = program
        self.name = program.name
        self.summary = program.summary or self.summary
        self.extra["old"] = self.extra.get("old") or program.version
        self._prepare()

    @property
    def texture(self):
        if self.installed and self.kind == "update":
            return self.installed.texture
        if not self._texture_loaded:
            self._texture_loaded = True
            if self._icon:
                self._texture = make_texture(self._icon)
            self._icon = None
        return self._texture

    @property
    def chip(self):
        if self.kind == "unused":
            return "unused", (_("Runtime") if self.source == "flatpak" else _("Dependency"))
        m = registry.BY_ID[self.source]
        if m.system and self.kind == "package":
            return "package", _("Package")
        return self.source, m.label


class ProgramRow(Gtk.Box):
    """One line in the list. Created once per visible slot and re-bound while scrolling."""

    def __init__(self, win):
        super().__init__(spacing=14)
        self.add_css_class("program-row")
        self.win = win
        self.item = None
        self._handler = None
        self._binding = False

        self.check = Gtk.CheckButton(valign=Gtk.Align.CENTER, visible=False)
        self.check.add_css_class("selection-mode")
        self.check.connect("toggled", self._on_toggled)
        self.append(self.check)

        # The image *is* the tile: CSS padding around a 40px icon keeps it dead-centre.
        self.icon = Gtk.Image(pixel_size=40, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                              hexpand=False, vexpand=False)
        self.icon.add_css_class("icon-tile")
        self.tile = self.icon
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
        self.chip.add_css_class("chip")
        self.append(self.chip)

        self.size = Gtk.Label(xalign=1, width_chars=9, valign=Gtk.Align.CENTER)
        self.size.add_css_class("size-label")
        self.append(self.size)

        self.trash = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
        self.trash.add_css_class("flat")
        self.trash.add_css_class("circular")
        self.trash.add_css_class("uninstall-btn")
        self.trash.connect("clicked", self._on_button)
        self.append(self.trash)

        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", lambda g, n, x, y: self._menu(x, y))
        self.add_controller(click)
        press = Gtk.GestureLongPress(touch_only=True)
        press.connect("pressed", lambda g, x, y: self._menu(x, y))
        self.add_controller(press)

    def _on_button(self, *_):
        if self.item and self.item.kind == "update":
            self.win.confirm_update([self.item])
        elif self.item:
            self.win.confirm_uninstall([self.item])

    def _menu(self, x, y):
        item = self.item and (self.item.installed if self.item.kind == "update" else self.item)
        if item:
            self.win.show_context_menu(self, item, x, y)

    def bind(self, item):
        self.item = item
        self.title.set_label(item.name)
        is_update = item.kind == "update"
        sub = item.summary or item.pkg
        if is_update:
            versions = "  →  ".join(dict.fromkeys(v for v in (item.extra.get("old"), item.version) if v))
            sub = f"{versions}  ·  {sub}" if versions else sub
        elif item.version and item.kind == "app":
            sub = f"{item.version}  ·  {sub}" if sub else item.version
        self.sub.set_label(sub.strip().split("\n", 1)[0])
        tex = item.texture
        if tex:
            self.icon.set_from_paintable(tex)
            self.tile.remove_css_class("generic")
        else:
            self.icon.set_from_icon_name("application-x-executable-symbolic" if (item.installed or item).kind == "app"
                                         else "cp-package-symbolic")
            self.tile.add_css_class("generic")
        for c in list(self.chip.get_css_classes()):
            if c.startswith("chip-"):
                self.chip.remove_css_class(c)
        cls, label = item.chip
        self.chip.add_css_class(f"chip-{cls}")
        self.chip.set_label(label)
        self.size.set_label(fmt_size(item.size))
        self.trash.set_sensitive(not item.protected)
        self.trash.set_icon_name("cp-update-symbolic" if is_update else "user-trash-symbolic")
        (self.trash.remove_css_class if is_update else self.trash.add_css_class)("uninstall-btn")
        if is_update:
            self.trash.set_tooltip_text(_("Update it in a terminal: {command}").format(command=item.extra["command"])
                                        if item.protected else _("Update {name}").format(name=item.name))
        else:
            self.trash.set_tooltip_text(_("Protected system package") if item.protected
                                        else _("Uninstall {name}").format(name=item.name))
        self.update_mode()
        self._binding = True
        self.check.set_active(item.selected)
        self._binding = False
        self.check.set_sensitive(not item.protected)
        self._handler = item.connect("notify::selected", self._on_item_selected)

    def unbind(self):
        if self.item and self._handler:
            self.item.disconnect(self._handler)
        self.item, self._handler = None, None

    def update_mode(self):
        self.check.set_visible(self.win.select_mode)
        self.trash.set_visible(not self.win.select_mode)

    def _on_toggled(self, check):
        if self.item and not self._binding:
            self.item.selected = check.get_active()

    def _on_item_selected(self, item, _pspec):
        self._binding = True
        self.check.set_active(item.selected)
        self._binding = False


def shrinking_button(text, *classes):
    """A button whose text (button.text) may be cut off: some languages need more room than a narrow window has."""
    label = Gtk.Label(label=text, ellipsize=3)
    btn = Gtk.Button(child=label, tooltip_text=text, valign=Gtk.Align.CENTER)
    btn.text = label
    for c in classes:
        btn.add_css_class(c)
    return btn


class StatCard(Gtk.Box):
    def __init__(self, caption):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        self.add_css_class("stat-card")
        self.value = Gtk.Label(xalign=0, ellipsize=3)
        self.value.add_css_class("stat-value")
        cap = Gtk.Label(label=caption, xalign=0, ellipsize=3)
        cap.add_css_class("stat-caption")
        self.caption = cap
        self.append(self.value)
        self.append(cap)


class ControlPanelWindow(install_ui.InstallMixin, updates_ui.UpdatesMixin, package_ui.PackageMixin, repair_ui.RepairMixin,
                         boxes_ui.BoxesMixin, drivers_ui.DriversMixin, space_ui.SpaceMixin, Adw.ApplicationWindow):
    def __init__(self, app, replaces=None, open_at=None):
        """`replaces`: a window in another language whose scan results are taken over instead of scanning again."""
        super().__init__(application=app, title=_("Control Panel"), default_width=1060, default_height=700,
                         width_request=400, height_request=360)
        self.select_mode = False
        self.sort_key = "name"
        self.category = open_at or "apps"
        self.categories = []
        self.sel_count = 0
        self.rows = set()
        self.programs = []
        self.system = None
        self._selected_handlers = []
        self._scanning = False
        self._scan_again = False
        self._predicate = lambda p: False  # what _match() tests; kept ready because it runs for every program
        self._words = []
        self._init_updates()
        self._init_install()
        self._init_packages()
        self._init_boxes()
        self._init_drivers()
        self._init_space()
        self._stay_in_unused = False  # while the sidebar is rebuilt

        self.store = Gio.ListStore.new(Program)
        self.filter = Gtk.CustomFilter.new(self._match)
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self.filter)
        self.sorter = Gtk.CustomSorter.new(self._compare)
        self.sorted = Gtk.SortListModel(model=self.filtered, sorter=self.sorter)
        self.filtered.connect("items-changed", lambda *_: self._update_view())

        self._build_ui()
        self._build_actions()
        if replaces and replaces.system and not replaces._scanning:
            for p, handler in replaces._selected_handlers:
                p.disconnect(handler)
                p.selected = False
            self._take_over_updates(replaces)
            self._show(replaces.system, replaces.programs)
            self.check_if_due()
        else:
            self.load()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        self.split = Adw.NavigationSplitView(min_sidebar_width=230, max_sidebar_width=280, sidebar_width_fraction=0.26)
        self.toasts.set_child(self.split)

        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 780sp"))
        bp.add_setter(self.split, "collapsed", True)

        # ---- sidebar
        side_view = Adw.ToolbarView()
        side_header = Adw.HeaderBar()
        self.side_title = Adw.WindowTitle(title=_("Control Panel"), subtitle=_("Programs & Features"))
        side_header.set_title_widget(self.side_title)
        menu = Gio.Menu()
        for section in (((_("Preferences"), "win.preferences"), (_("Default Apps"), "win.default-apps"),
                         (_("Autostart"), "win.autostart"), (_("Health Check"), "win.health-check"),
                         (_("System Information"), "win.system-info")),
                        ((_("Open Package File…"), "win.open-package"), (_("Export Programs…"), "win.export"),
                         (_("Import Programs…"), "win.import")),
                        ((_("Keyboard Shortcuts"), "win.shortcuts"), (_("About Control Panel"), "app.about"))):
            part = Gio.Menu()
            for label, action in section:
                part.append(label, action)
            menu.append_section(None, part)
        menu_btn = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True,
                                  tooltip_text=_("Main menu"))
        side_header.pack_end(menu_btn)
        side_view.add_top_bar(side_header)
        self.cat_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.cat_list.add_css_class("navigation-sidebar")
        self.cat_list.connect("row-selected", self._on_category_selected)
        self.cat_list.connect("row-activated", self._on_category_activated)
        self.cat_list.set_header_func(self._sidebar_header)
        side_scroll = Gtk.ScrolledWindow(child=self.cat_list, hscrollbar_policy=Gtk.PolicyType.NEVER)
        side_view.set_content(side_scroll)
        self.split.set_sidebar(Adw.NavigationPage.new(side_view, _("Control Panel")))

        # ---- content
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.select_btn = Gtk.ToggleButton(icon_name="cp-select-symbolic", tooltip_text=_("Select several (Ctrl+S)"))
        self.select_btn.connect("toggled", lambda b: self.set_select_mode(b.get_active()))
        header.pack_start(self.select_btn)
        self.search_btn = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text=_("Search (Ctrl+F)"))
        header.pack_start(self.search_btn)

        sort_menu = Gio.Menu()
        for key, label in (("name", _("Name")), ("size", _("Size (largest first)")),
                           ("date", _("Install date (newest first)")), ("source", _("Source"))):
            sort_menu.append(label, f"win.sort::{key}")
        self.sort_btn = sort_btn = Gtk.MenuButton(icon_name="view-sort-descending-symbolic", menu_model=sort_menu,
                                  tooltip_text=_("Sort by"))
        header.pack_end(sort_btn)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Rescan (Ctrl+R)"), action_name="win.refresh")
        header.pack_end(refresh)
        self.content_title = Adw.WindowTitle(title=_("All programs"))
        header.set_title_widget(self.content_title)
        view.add_top_bar(header)

        self.search_entry = Gtk.SearchEntry(placeholder_text=_("Search by name or package…"), hexpand=True)
        self.search_entry.connect("search-changed", self._on_search)
        sb = Gtk.SearchBar(child=self.search_entry, key_capture_widget=self)
        sb.connect_entry(self.search_entry)
        self.search_btn.bind_property("active", sb, "search-mode-enabled", GObject.BindingFlags.BIDIRECTIONAL)
        self.search_bar = sb
        view.add_top_bar(sb)
        view.add_top_bar(self._build_restart_banner())

        # stats hero
        self.hero = hero = Adw.Clamp(maximum_size=940, tightening_threshold=700)
        hero_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=8, margin_bottom=8,
                           margin_start=12, margin_end=12)
        self.hero_title = Gtk.Label(xalign=0, wrap=True, wrap_mode=2)  # WORD_CHAR: long words in narrow windows
        self.hero_title.add_css_class("hero-title")
        self.hero_blurb = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.hero_blurb.add_css_class("hero-sub")
        stats = Gtk.Box(spacing=12, homogeneous=True)
        self.stat_count = StatCard(_("Programs"))
        self.stat_size = StatCard(_("Disk space used"))
        self.stat_big = StatCard(_("Biggest"))
        for s in (self.stat_count, self.stat_size, self.stat_big):
            stats.append(s)
        title_row = Gtk.Box(spacing=12)
        self.hero_title.set_hexpand(True)
        self.unused_back = back_button(lambda: self.show_category("space"))
        title_row.append(self.unused_back)
        title_row.append(self.hero_title)
        self.clean_btn = Gtk.Button(label=_("Remove All Unused…"), visible=False, valign=Gtk.Align.CENTER)
        self.clean_btn.add_css_class("destructive-action")
        self.clean_btn.add_css_class("pill")
        self.clean_btn.connect("clicked", lambda *_: self.confirm_uninstall(
            [self.filtered.get_item(i) for i in range(self.filtered.get_n_items())]))
        title_row.append(self.clean_btn)
        self._build_update_buttons(title_row)
        bp.add_setter(title_row, "orientation", Gtk.Orientation.VERTICAL)
        self.add_breakpoint(bp)
        hero_box.append(title_row)
        hero_box.append(self.hero_blurb)
        hero_box.append(stats)
        hero.set_child(hero_box)

        # list
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._row_setup)
        factory.connect("bind", lambda f, li: li.get_child().bind(li.get_item()))
        factory.connect("unbind", lambda f, li: li.get_child().unbind())
        self.listview = Gtk.ListView(model=Gtk.NoSelection(model=self.sorted), factory=factory,
                                     single_click_activate=True)
        self.listview.add_css_class("programs")
        self.listview.connect("activate", self._on_row_activated)
        clamp = Adw.ClampScrollable(child=self.listview, maximum_size=940, tightening_threshold=700)
        scroll = Gtk.ScrolledWindow(child=clamp, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)

        self.loading = Adw.StatusPage(title=_("Scanning your system…"),
                                      description=_("Detecting your distribution and its package managers"))
        spinner = Adw.Spinner(width_request=48, height_request=48)
        self.loading.set_child(spinner)
        self.empty = Adw.StatusPage(icon_name="edit-find-symbolic", title=_("Nothing found"))
        self.error = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("Couldn’t scan the system"))
        self.error_buttons = Gtk.Box(halign=Gtk.Align.CENTER, spacing=12)
        self.error.set_child(self.error_buttons)

        self.stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self.loading, "loading")
        self.stack.add_named(scroll, "list")
        self.stack.add_named(self.empty, "empty")
        self.stack.add_named(self.error, "error")
        self._build_update_pages()
        self._build_install_page()
        self._build_repair_page()
        self._build_boxes_page()
        self._build_drivers_page()
        self._build_space_page()

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(hero)
        body.append(self.stack)
        view.set_content(body)

        # selection action bar
        bar = Gtk.Box(spacing=6)
        bar.add_css_class("toolbar")
        self.action_bar = Gtk.Revealer(child=bar, transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        self.sel_label = Gtk.Label(label=_("{n} selected").format(n=0), ellipsize=3)
        self.sel_label.add_css_class("heading")
        self.sel_label.set_margin_start(6)
        bar.append(self.sel_label)
        all_btn = shrinking_button(_("Select All"), "flat")
        all_btn.connect("clicked", lambda *_: self._select_all(True))
        none_btn = shrinking_button(_("Clear"), "flat")
        none_btn.connect("clicked", lambda *_: self._select_all(False))
        bar.append(all_btn)
        bar.append(none_btn)
        bar.append(Gtk.Box(hexpand=True))
        self.batch_btn = shrinking_button(_("Uninstall Selected"), "destructive-action", "pill")
        self.batch_btn.set_sensitive(False)
        self.batch_btn.connect("clicked", self._on_batch)
        bar.append(self.batch_btn)
        view.add_bottom_bar(self.action_bar)

        self.split.set_content(Adw.NavigationPage.new(view, _("Programs")))

    def _row_setup(self, _factory, list_item):
        row = ProgramRow(self)
        self.rows.add(row)
        list_item.set_child(row)

    def _build_actions(self):
        def add(name, cb, param=None, state=None):
            if state is None:
                act = Gio.SimpleAction.new(name, GLib.VariantType.new(param) if param else None)
            else:
                act = Gio.SimpleAction.new_stateful(name, GLib.VariantType.new(param), state)
            act.connect("activate", cb)
            self.add_action(act)
            return act

        add("refresh", lambda *_: (self._reload_catalogue(), self.load(), is_boxes(self.category) and self.reload_boxes(),
                                    is_drivers(self.category) and self.load_drivers(),
                                    is_space(self.category) and self.load_space()))
        self.sort_action = add("sort", self._on_sort, "s", GLib.Variant.new_string("name"))
        add("open-package", lambda *_: self.choose_package())
        add("export", lambda *_: exchange.open_export(self))
        add("import", lambda *_: exchange.open_import(self))
        add("shortcuts", lambda *_: self._show_shortcuts())
        add("system-info", lambda *_: sysinfo_window.open_window(self))
        add("preferences", lambda *_: self.show_preferences())
        add("default-apps", lambda *_: defaults_ui.DefaultApps(self))
        add("autostart", lambda *_: autostart_ui.Autostart(self))
        add("health-check", lambda *_: health_ui.HealthCheck(self))
        add("search", lambda *_: self.find_entry.grab_focus() if is_install(self.category)
            else has_list(self.category) and self.search_btn.set_active(not self.search_btn.get_active()))
        add("select", lambda *_: has_list(self.category) and self.select_btn.set_active(not self.select_btn.get_active()))
        app = self.get_application()
        app.set_accels_for_action("win.refresh", ["<Primary>r", "F5"])
        app.set_accels_for_action("win.search", ["<Primary>f"])
        app.set_accels_for_action("win.select", ["<Primary>s"])
        app.set_accels_for_action("win.open-package", ["<Primary>o"])
        app.set_accels_for_action("win.preferences", ["<Primary>comma"])
        app.set_accels_for_action("win.system-info", ["<Primary>i"])

    # ------------------------------------------------------------- loading
    def load(self):
        """Scan the system in the background. Asking again during a scan runs exactly one more afterwards."""
        if self._scanning:
            self._scan_again = True
            return
        self._scanning = True
        if self.system is None or has_list(self.category):  # keep the search results in view
            self.stack.set_visible_child_name("loading")
        self.set_select_mode(False)

        def worker():
            try:
                data, err = backend.scan(), None
                load_icons(data["items"])
            except backend.HostPythonMissing as exc:
                exc.steps = backend.python_install_steps()
                data, err = None, exc
            except Exception as exc:  # noqa: BLE001 - shown to the user
                data, err = None, str(exc)
            GLib.idle_add(self._loaded, data, err)

        threading.Thread(target=worker, daemon=True).start()

    def _loaded(self, data, err):
        self._scanning = False
        if self._scan_again:
            self._scan_again = False
            self.load()
            return False
        if err is not None:
            self._show_scan_error(err)
            return False
        for mid in data["errors"]:
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Couldn’t read {name} packages").format(
                name=registry.BY_ID[mid].label)))
        self._show(data["system"], [Program(d) for d in data["items"]])
        self.check_if_due()
        self.use_file_types_once()
        return False

    def _show_scan_error(self, err):
        while child := self.error_buttons.get_first_child():
            self.error_buttons.remove(child)
        if isinstance(err, backend.HostPythonMissing):
            text = _("Control Panel needs Python 3.7 or newer on your system to see what is installed, and it isn’t installed.")
            if not err.steps:
                text += "\n" + _("Install Python 3 with your package manager, then try again.")
            self.error.set_description(GLib.markup_escape_text(text))
            if err.steps:
                install = Gtk.Button(label=_("Install Python"))
                install.add_css_class("suggested-action")
                install.add_css_class("pill")
                install.connect("clicked", lambda *_a: self.run_steps(err.steps, _("Installing {label}…"),
                                                                      lambda _r, _e: self.load()))
                self.error_buttons.append(install)
        else:
            self.error.set_description(GLib.markup_escape_text(err[-600:]))
        again = Gtk.Button(label=_("Try Again"))
        again.add_css_class("pill")
        again.connect("clicked", lambda *_a: self.load())
        self.error_buttons.append(again)
        self.stack.set_visible_child_name("error")

    def _show(self, system, programs):
        self.system = system
        programs.sort(key=lambda p: p.sort_name)  # GTK sorts a list that is in order already with far fewer comparisons
        self.programs = programs
        self.side_title.set_subtitle(system["pretty"])
        self._refresh_updates_row()
        self._refresh_install_row()
        self.categories = self._all_categories()
        self.sel_count = 0
        self._selected_handlers = [h for h in self._selected_handlers if h[0].kind == "update"] + [
            (p, p.connect("notify::selected", self._on_program_selected)) for p in programs]
        self._filling = True  # the list is still empty: showing it now would flash "Nothing installed here"
        try:
            self.store.remove_all()
            self._rebuild_sidebar()  # before filling the list, so it is filtered only once
        finally:
            self._filling = False
        self._link_updates()
        self.store.splice(0, 0, programs + self.updates)
        self._update_view()

    def _all_categories(self):
        installed = [c for c in build_categories() if c[0] != "distrobox" or not self.boxes_enabled]  # that has a section of its own
        if self.space_enabled:
            installed = self._split_unused(installed)
        return (self._install_categories() + self._update_categories() + self._repair_categories() + installed + self._space_categories()
                + self._driver_categories() + self._box_categories())

    def _refresh_categories(self):
        """After a section was switched on or off: rebuild the sidebar without navigating anywhere."""
        if self.system is None:
            return
        self.categories = self._all_categories()
        self._quiet = True
        try:
            self._rebuild_sidebar()
        finally:
            self._quiet = False

    def _sidebar_header(self, row, before):
        """Headings "New", "Updates", "Installed", "Disk space", "Hardware" and "Distrobox" – only if there is more than the first."""
        if (not self.updates_enabled and not self.install_enabled and not self.boxes_enabled and not self.drivers_enabled
                and not self.space_enabled and not backend.can_repair()):
            row.set_header(None)
            return

        def part(r):
            return _("New") if is_install(r.cat_id) else _("Updates") if is_updates(r.cat_id) or is_repair(r.cat_id) \
                else "Distrobox" if is_boxes(r.cat_id) else _("Hardware") if is_drivers(r.cat_id) \
                else _("Disk space") if is_space(r.cat_id) else _("Installed")
        if before is not None and part(before) == part(row):
            row.set_header(None)
            return
        head = Gtk.Label(label=part(row), xalign=0)
        head.add_css_class("sidebar-heading")
        row.set_header(head)

    def _rebuild_sidebar(self):
        while (row := self.cat_list.get_row_at_index(0)) is not None:
            self.cat_list.remove(row)
        target = default = None
        for cid, title, icon, pred in self.categories:
            if is_unused(cid) and self.space_enabled:
                continue  # opened from "Free up space"
            count = sum(1 for p in (self.updates if is_updates(cid) else self.programs) if pred(p))
            row = Gtk.ListBoxRow()
            row.cat_id = cid
            box = Gtk.Box(spacing=12, margin_top=4, margin_bottom=4)
            box.append(Gtk.Image(icon_name=icon))
            lbl = Gtk.Label(label=title, xalign=0, hexpand=True)
            box.append(lbl)
            cnt = Gtk.Label(label=str(count), visible=has_list(cid))
            if is_boxes(cid):
                self._boxes_count = cnt
                self._count_boxes()
            cnt.add_css_class("sidebar-count")
            box.append(cnt)
            row.set_child(box)
            self.cat_list.append(row)
            if (cid == self.category or (cid == "updates" and is_updates(self.category))
                    or (is_space(cid) and is_unused(self.category))):
                target = row  # the second case: nothing left to update for that package manager
            if cid == "apps":
                default = row
        self._stay_in_unused = self.space_enabled and is_unused(self.category) and any(c[0] == self.category for c in self.categories)
        try:
            self.cat_list.select_row(target or default)
        finally:
            self._stay_in_unused = False

    def open_section(self, cid):
        """Show a sidebar section (asked for by the background service)."""
        n = 0
        while (row := self.cat_list.get_row_at_index(n)) is not None:
            if row.cat_id == cid:
                self.cat_list.select_row(row)
                self.split.set_show_content(True)
                return
            n += 1

    def _on_category_selected(self, _lb, row):
        if row is None:
            return
        if not self._stay_in_unused:
            self.space_shown = None
        self.show_category(self.category if self._stay_in_unused else row.cat_id)

    def _on_category_activated(self, _lb, row):
        """A click on the section that is selected already leads back from what was opened inside it."""
        if is_space(row.cat_id) and (is_unused(self.category) or self.space_shown):
            self.space_shown = None
            self.show_category(row.cat_id)

    def show_category(self, cid):
        """Show a section. Unused dependencies have no row in the sidebar while they are a part of "Free up space"."""
        if self.select_mode and (is_updates(cid) != is_updates(self.category) or not has_list(cid)):
            self.set_select_mode(False)  # programs to remove and programs to update don't mix
        self.category = cid
        _cid, title, _icon, self._predicate = next(c for c in self.categories if c[0] == self.category)
        self.content_title.set_title(title)
        self.hero_title.set_label(title)
        blurb = CATEGORY_BLURB.get(self.category) or getattr(registry.BY_ID.get(self.category), "blurb", "")
        blurb = self._updates_blurb() if is_updates(self.category) else _(blurb) if blurb else ""
        self.hero_blurb.set_label(blurb)
        self.hero_blurb.set_visible(bool(blurb))
        self.clean_btn.set_visible(is_unused(self.category))
        self.unused_back.set_visible(is_unused(self.category) and self.space_enabled)
        self._set_updates_mode(is_updates(self.category))
        self._set_install_mode(is_install(self.category))
        if is_page(self.category):
            for w in (self.hero, self.select_btn, self.search_btn, self.sort_btn):
                w.set_visible(False)
            self.search_btn.set_active(False)
            self.search_bar.set_key_capture_widget(None)
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self._update_view()
        if not self._quiet:
            self.split.set_show_content(True)

    # -------------------------------------------------- filter/sort/summary
    def _on_search(self, entry):
        self._words = entry.get_text().lower().split()
        self.filter.changed(Gtk.FilterChange.DIFFERENT)

    def _match(self, p, *_):
        return self._predicate(p) and all(w in p.search_text for w in self._words)

    def _compare(self, a, b, *_):
        if self.sort_key == "size" and a.size != b.size:
            return 1 if a.size < b.size else -1
        if self.sort_key == "date" and a.date != b.date:
            return 1 if a.date < b.date else -1
        if self.sort_key == "source" and a.source != b.source:
            return 1 if a.source > b.source else -1
        return (a.sort_name > b.sort_name) - (a.sort_name < b.sort_name)

    def _on_sort(self, action, param):
        action.set_state(param)
        self.sort_key = param.get_string()
        self.sorter.changed(Gtk.SorterChange.DIFFERENT)

    def _update_view(self):
        if getattr(self, "_filling", False):
            return
        if is_install(self.category):
            self._update_install_view()
            return
        if is_boxes(self.category):
            self._update_boxes_view()
            return
        if is_drivers(self.category):
            self._update_drivers_view()
            return
        if is_space(self.category):
            self._update_space_view()
            return
        if is_repair(self.category):
            if self.system is not None:
                self.stack.set_visible_child_name(self.category)
            return
        n = self.filtered.get_n_items()
        total, big = 0, None
        for i in range(n):
            p = self.filtered.get_item(i)
            total += p.size
            if big is None or p.size > big.size:
                big = p
        self.stat_count.value.set_label(locale.format_string("%d", n, grouping=True))
        if is_updates(self.category):
            self._update_updates_view(n, total)
            return
        self.stat_size.value.set_label(fmt_size(total))
        self.stat_big.value.set_label(big.name if big and big.size else "—")
        if self._scanning or self.system is None:
            return  # keep showing the spinner (or the error)
        if n == 0:
            searching = bool(self._words)
            unused = is_unused(self.category) and not searching
            self.empty.set_title(_("No results") if searching else _("All tidy!") if unused
                                 else _("Nothing installed here"))
            self.empty.set_description(_("Try a different search.") if searching else
                                       self.no_unused() if unused else
                                       _("No programs of this kind were found."))
            self.stack.set_visible_child_name("empty")
        else:
            self.stack.set_visible_child_name("list")

    # ----------------------------------------------------------- selection
    def set_select_mode(self, on):
        self.select_mode = on
        if self.select_btn.get_active() != on:
            self.select_btn.set_active(on)
        if not on:
            self._select_all(False)
        self.action_bar.set_reveal_child(on)
        for row in list(self.rows):
            row.update_mode()

    def _on_program_selected(self, p, _pspec):
        self.sel_count += 1 if p.selected else -1
        self.sel_label.set_label(_("{n} selected").format(n=self.sel_count))
        self.batch_btn.set_sensitive(self.sel_count > 0)

    def _select_all(self, on):
        if on:
            targets = [self.filtered.get_item(i) for i in range(self.filtered.get_n_items())]
        else:
            targets = [p for p in self.programs + self.updates if p.selected]
        for p in targets:
            if not p.protected and p.selected != on:
                p.selected = on

    def _on_row_activated(self, _lv, pos):
        item = self.sorted.get_item(pos)
        if self.select_mode:
            if not item.protected:
                item.selected = not item.selected
        else:
            item = item.installed if item.kind == "update" else item
            if item:
                self.show_details(item)

    # -------------------------------------------------------------- details
    def show_details(self, p):
        dlg = Adw.Dialog(content_width=440, content_height=620, title=p.name)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=24,
                       margin_start=18, margin_end=18)
        img = Gtk.Image(pixel_size=88, halign=Gtk.Align.CENTER)
        if p.texture:
            img.set_from_paintable(p.texture)
        else:
            img.set_from_icon_name("application-x-executable-symbolic" if p.kind == "app"
                                   else "cp-package-symbolic")
        name = Gtk.Label(label=p.name, wrap=True, justify=Gtk.Justification.CENTER)
        name.add_css_class("title-1")
        page.append(img)
        page.append(name)
        if p.summary:
            s = Gtk.Label(label=p.summary, wrap=True, justify=Gtk.Justification.CENTER)
            s.add_css_class("dim-label")
            page.append(s)
        group = Adw.PreferencesGroup(margin_top=18)
        rows = [(_("Source"), p.chip[1]), (_("Package"), p.pkg), (_("Version"), p.version or "—"),
                (_("Size"), fmt_size(p.size)), (_("Installed"), fmt_date(p.date))]
        if p.source == "flatpak":
            rows += [(_("Installation"), p.extra.get("installation", "")), (_("Remote"), p.extra.get("origin", ""))]
        if p.source == "appimage":
            rows.append((_("Files"), "\n".join(p.extra.get("files", []))))
        for key, label in (("image", _("Image")), ("status", _("Status")), ("tap", _("Tap")),
                           ("bins", _("Programs")), ("path", _("Folder"))):
            val = p.extra.get(key)
            if val:
                rows.append((label, ", ".join(val) if isinstance(val, list) else str(val)))
        for title, val in rows:
            r = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(val or "—"), subtitle_selectable=True)
            r.add_css_class("property")
            group.add(r)
        page.append(group)
        run_group = None
        if p.kind != "unused":
            run_group = Adw.PreferencesGroup(title=_("Run from a terminal"), margin_top=12)
            page.append(run_group)
        loc_group = Adw.PreferencesGroup(title=_("Locations"), margin_top=12)
        loading = Adw.ActionRow(title=_("Looking for files…"))
        loading.add_prefix(Adw.Spinner(width_request=16, height_request=16))
        loc_group.add(loading)
        page.append(loc_group)
        self._fill_locations(p, loc_group, loading, run_group)
        if backend.can_reset(p):
            reset = Gtk.Button(label=_("Reset App…"), halign=Gtk.Align.CENTER, margin_top=18,
                               tooltip_text=_("Delete its data and settings, but keep it installed"))
            reset.add_css_class("pill")
            reset.connect("clicked", lambda *_: (dlg.close(), reset_ui.confirm_reset(self, p)))
            page.append(reset)
        btn = Gtk.Button(label=_("Uninstall…") if not p.protected else _("Protected system package"),
                         halign=Gtk.Align.CENTER, margin_top=6 if backend.can_reset(p) else 18, sensitive=not p.protected)
        btn.add_css_class("destructive-action")
        btn.add_css_class("pill")
        btn.connect("clicked", lambda *_: (dlg.close(), self.confirm_uninstall([p])))
        page.append(btn)
        tv.set_content(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER))
        dlg.set_child(tv)
        dlg.present(self)

    def _fill_commands(self, group, commands):
        """The command that starts a program, others it has, and a button to copy each of them."""
        shown = 6
        for n, command in enumerate(commands[:shown]):
            row = Adw.ActionRow(title=GLib.markup_escape_text(command), title_selectable=True,
                                subtitle=_("Starts the program") if n == 0 else "")
            row.add_css_class("monospace")
            copy = Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER, tooltip_text=_("Copy"))
            copy.add_css_class("flat")
            copy.connect("clicked", lambda _b, c=command: (self.get_clipboard().set(c),
                                                           self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Copied")))))
            row.add_suffix(copy)
            group.add(row)
        if len(commands) > shown:
            more = Adw.ExpanderRow(title=_("{n} more commands").format(n=len(commands) - shown))
            more.add_row(Gtk.Label(label="  ".join(commands[shown:]), wrap=True, xalign=0, selectable=True, margin_top=12,
                                   margin_bottom=12, margin_start=12, margin_end=12))
            group.add(more)
        if not commands:
            group.add(Adw.ActionRow(title=_("It has no command"), subtitle=_("Other programs use it, or it only works in the background.")))

    def _fill_locations(self, p, group, placeholder, run_group=None):
        def worker():
            try:
                res = backend.locate([p])[p.key]
            except Exception as exc:  # noqa: BLE001
                res = {"error": str(exc)}
            GLib.idle_add(done, res)

        def done(res):
            group.remove(placeholder)
            if run_group and "run" in res:
                self._fill_commands(run_group, res["run"])
            elif run_group:
                run_group.set_visible(False)
            added = False
            for title, key in ((_("Installed in"), "install"), (_("Your data"), "data")):
                for e in res.get(key, []):
                    row = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(e["path"]),
                                        subtitle_selectable=True)
                    row.add_css_class("property")
                    size = Gtk.Label(label=fmt_size(e["size"]))
                    size.add_css_class("dim-label")
                    row.add_suffix(size)
                    b = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                                   tooltip_text=_("Open in file manager"))
                    b.add_css_class("flat")
                    b.connect("clicked", lambda _b, e=e: backend.open_path(e["path"], e["isdir"]))
                    row.add_suffix(b)
                    group.add(row)
                    added = True
            if not added:
                group.add(Adw.ActionRow(title=GLib.markup_escape_text(res.get("error", "")) or _("No install folder or user data found")))
            return False

        threading.Thread(target=worker, daemon=True).start()

    # --------------------------------------------------------- context menu
    def show_context_menu(self, row, p, x, y):
        pop = Gtk.Popover(has_arrow=False, halign=Gtk.Align.START)
        pop.set_parent(row)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)

        def item(label, cb, destructive=False):
            b = Gtk.Button(label=label, halign=Gtk.Align.FILL)
            b.add_css_class("flat")
            b.get_child().set_halign(Gtk.Align.START)
            if destructive:
                b.add_css_class("destructive-text")
            b.connect("clicked", lambda *_: (pop.popdown(), cb()))
            box.append(b)
            return b

        if backend.can_run(p):
            item(_("Run"), lambda: self.run_program(p))
        item(_("Show Details"), lambda: self.show_details(p))
        item(_("Open Install Location"), lambda: self.open_location(p, "install"))
        if p.kind != "unused":
            item(_("Open Data Folder"), lambda: self.open_location(p, "data"))
        item(_("Copy Package Name"), lambda: (self.get_clipboard().set(p.pkg),
                                           self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Copied")))))
        box.append(Gtk.Separator(margin_top=4, margin_bottom=4))
        if backend.can_reset(p):
            item(_("Reset App…"), lambda: reset_ui.confirm_reset(self, p), destructive=True)
        b = item(_("Uninstall…"), lambda: self.confirm_uninstall([p]), destructive=True)
        b.set_sensitive(not p.protected)
        pop.set_child(box)
        pop.connect("closed", lambda *_: GLib.idle_add(pop.unparent))
        pop.popup()

    def run_program(self, p):
        self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Starting {name}…").format(name=p.name), timeout=2))
        info = Gio.AppInfo.create_from_commandline("true", p.name, Gio.AppInfoCreateFlags.SUPPORTS_STARTUP_NOTIFICATION)
        token = self.get_display().get_app_launch_context().get_startup_notify_id(info, []) or ""
        hint = _("Press Enter to close this window.")

        def done(problem, err):
            problem = err or problem
            if problem:
                exchange.show_problems(self, _("{name} couldn’t be started").format(name=p.name), log=problem)
            elif problem == "":
                self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("{name} has nothing that can be started").format(name=p.name)))

        exchange.in_background(lambda: backend.run_program(p, hint, token), done)

    def open_location(self, p, kind):
        def worker():
            try:
                res = backend.locate([p])[p.key][kind]
            except Exception:  # noqa: BLE001
                res = []
            GLib.idle_add(done, res)

        def done(res):
            if not res:
                self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("No install folder found") if kind == "install"
                                                else _("No data folder found for this program")))
            else:
                for e in res[:3]:
                    backend.open_path(e["path"], e["isdir"])
            return False

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------ uninstall
    def confirm_uninstall(self, items):
        items = [i for i in items if not i.protected]
        if not items:
            return
        n = len(items)
        dlg = Adw.AlertDialog(heading=_("Uninstall {name}?").format(name=items[0].name) if n == 1
                           else _("Uninstall {n} programs?").format(n=n))
        notes = [_(registry.BY_ID[s].note) for s in dict.fromkeys(i.source for i in items)
                 if registry.BY_ID[s].note]
        if backend.needs_root(items):
            notes.append(_("You’ll be asked for your password to remove system packages."))
        dlg.set_body(" ".join(notes) or _("This removes the program from your system."))
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("remove", _("Uninstall"))
        dlg.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=6)
        if n > 1:
            lst = Gtk.Label(label="\n".join(f"•  {i.name}  ({i.chip[1]})" for i in items), xalign=0)
            sc = Gtk.ScrolledWindow(child=lst, max_content_height=150, propagate_natural_height=True)
            sc.add_css_class("card")
            lst.set_margin_top(8)
            lst.set_margin_bottom(8)
            lst.set_margin_start(12)
            box.append(sc)

        data_checks = []   # (item, path, CheckButton)
        data_exp = None
        locate_items = [i for i in items if i.kind != "unused"]
        if locate_items:
            grp = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            grp.add_css_class("boxed-list")
            data_exp = Adw.ExpanderRow(title=_("Also delete app data and settings"), subtitle=_("Looking for leftover data…"),
                                       show_enable_switch=True, enable_expansion=False, sensitive=False)
            grp.append(data_exp)
            box.append(grp)

            def locate_worker():
                try:
                    res = backend.locate(locate_items)
                except Exception:  # noqa: BLE001
                    res = {}
                GLib.idle_add(show_data, res)

            def show_data(res):
                total, count = 0, 0
                for it in locate_items:
                    for e in res.get(it.key, {}).get("data", []):
                        row = Adw.ActionRow(title=GLib.markup_escape_text(e["path"].replace(GLib.get_home_dir(), "~")),
                                            subtitle=GLib.markup_escape_text(
                                                (it.name + " · " if n > 1 else "") + fmt_size(e["size"])))
                        chk = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
                        row.add_prefix(chk)
                        row.set_activatable_widget(chk)
                        data_exp.add_row(row)
                        data_checks.append((it, e["path"], chk))
                        total += e["size"]
                        count += 1
                if count:
                    data_exp.set_subtitle(ngettext(
                        "{count} folder · {size} — turn on to choose what to delete",
                        "{count} folders · {size} — turn on to choose what to delete", count
                    ).format(count=count, size=fmt_size(total)))
                    data_exp.set_sensitive(True)
                else:
                    data_exp.set_subtitle(_("No leftover data found"))
                return False

            threading.Thread(target=locate_worker, daemon=True).start()

        clean_row = None
        if backend.can_clean(items):
            clean_row = Adw.SwitchRow(title=_("Also remove unused dependencies"), active=True,
                                      subtitle=_("Only what was installed for other programs and nothing needs anymore"))
            clean_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            clean_list.add_css_class("boxed-list")
            clean_list.append(clean_row)
            box.append(clean_list)

        preview_items = [i for i in items if registry.BY_ID[i.source].preview_supported]
        if preview_items:
            status = Gtk.Box(spacing=10)
            spin = Adw.Spinner(width_request=18, height_request=18)
            status_lbl = Gtk.Label(label=_("Checking what else would be removed…"), xalign=0, wrap=True, hexpand=True)
            status.append(spin)
            status.append(status_lbl)
            box.append(status)
            latest = [0]  # the switch can change while the package manager is still busy with the last question

            def start_preview(*_args):
                latest[0] += 1
                dlg.set_response_enabled("remove", False)
                spin.set_visible(True)
                for css in ("error", "warning"):
                    status_lbl.remove_css_class(css)
                status_lbl.set_label(_("Checking what else would be removed…"))
                threading.Thread(target=worker, args=(latest[0], clean_row is None or clean_row.get_active()), daemon=True).start()

            def worker(number, clean):
                try:
                    res = backend.preview_removal(preview_items, clean)
                except Exception:  # noqa: BLE001
                    res = None
                GLib.idle_add(show_preview, number, res)

            def show_preview(number, extra):
                if number != latest[0]:
                    return False
                spin.set_visible(False)
                locked = {p.extra.get("package", p.pkg) for p in self.programs if p.protected}
                vital = [nm for nm, r in extra or [] if nm.split(":")[0] in locked]
                if vital:
                    status_lbl.set_label(_("This would also remove protected system packages: {names}").format(
                        names=", ".join(vital[:10])))
                    status_lbl.add_css_class("error")
                    return False  # "Uninstall" stays disabled
                if extra is None:
                    status_lbl.set_label(_("Couldn’t check what else would be removed."))
                elif not extra:
                    status_lbl.set_label(_("Nothing else depends on this."))
                else:
                    dep = [nm for nm, r in extra if r == "dependent"]
                    unused = [nm for nm, r in extra if r == "unused"]
                    parts = []
                    if dep:
                        parts.append(_("{n} package(s) depend on it and will also be removed:").format(n=len(dep)) + "\n  "
                                     + ", ".join(dep[:25]) + (" …" if len(dep) > 25 else ""))
                    if unused:
                        parts.append(_("{n} dependency(ies) no longer needed:").format(n=len(unused)) + "\n  "
                                     + ", ".join(unused[:25]) + (" …" if len(unused) > 25 else ""))
                        programs = sorted({p.name for p in self.programs if p.kind == "app"
                                           and p.extra.get("package", p.pkg) in {u.split(":")[0] for u in unused}})
                        if programs:
                            parts.append(_("These are programs you may use yourself: {names}").format(names=", ".join(programs)))
                            status_lbl.add_css_class("warning")
                    status_lbl.set_label("\n".join(parts))
                    if dep:
                        status_lbl.add_css_class("warning")
                dlg.set_response_enabled("remove", True)
                return False

            start_preview()
            if clean_row:
                clean_row.connect("notify::active", start_preview)

        dlg.set_extra_child(box)

        def on_response(_d, response):
            if response == "remove":
                paths = {}
                if data_exp is not None and data_exp.get_enable_expansion():
                    for it, path, chk in data_checks:
                        if chk.get_active():
                            paths.setdefault(it.key, []).append(path)
                self.start_uninstall(items, paths, clean_row is not None and clean_row.get_active())

        dlg.connect("response", on_response)
        dlg.present(self)

    def start_uninstall(self, items, data_paths, clean):
        steps = backend.build_steps(items, data_paths, clean)
        lock = self.begin_work()
        if lock is None:
            return
        dlg = Adw.Dialog(can_close=False, content_width=360)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=32, margin_bottom=32,
                      margin_start=24, margin_end=24)
        box.append(Adw.Spinner(width_request=40, height_request=40))
        label = Gtk.Label(label=_("Starting…"), wrap=True, justify=Gtk.Justification.CENTER)
        label.add_css_class("title-4")
        box.append(label)
        dlg.set_child(box)
        dlg.present(self)

        results = []

        def work():
            for s in steps:
                GLib.idle_add(label.set_label, _("Removing {label}…").format(label=exchange.short(s.label)))
                results.append(backend.run_step(s))
            gone = [i for r in results for i in r.done]
            for s in backend.build_clean_steps(gone) if clean else []:
                GLib.idle_add(label.set_label, _("Removing unused dependencies…"))
                results.append(backend.run_step(s))
            data_step = backend.build_data_step(gone, data_paths) if data_paths else None
            if data_step:
                GLib.idle_add(label.set_label, _("Deleting leftover data…"))
                results.append(backend.run_step(data_step))

        def done(_res, err):
            self.end_work(lock)
            dlg.force_close()
            self._finish_uninstall(results, err)

        exchange.in_background(work, done)

    def _finish_uninstall(self, results, err):
        removed = sum(len(r.done) for r in results)
        gone = {i for r in results for i in r.done}
        if any(u.installed in gone for u in self.updates):  # nothing left to update there
            self._set_updates([u for u in self.updates if u.installed not in gone])
            self._store_updates()
        failed = [r for r in results if not r.ok]
        if removed:
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=ngettext("Uninstalled {n} program", "Uninstalled {n} programs",
                                                         removed).format(n=removed)))
        if failed or err:
            exchange.show_problems(
                self, _("Some programs couldn’t be uninstalled"), "\n".join(f"• {r.step.label}" for r in failed)[:600],
                "\n\n".join([r.output or _("The command failed without output "
                                         "(the password prompt may have been cancelled).") for r in failed] + ([err] if err else [])))
        self.load()

    def show_preferences(self):
        dlg = Adw.PreferencesDialog(title=_("Preferences"))
        page = Adw.PreferencesPage(title=_("General"), icon_name="preferences-system-symbolic")

        info_group = Adw.PreferencesGroup()
        info_row = Adw.ActionRow(title=_("System Information"), activatable=True,
                                 subtitle=_("Processor, graphics, memory, motherboard, storage and drivers"))
        info_row.add_prefix(Gtk.Image(icon_name="computer-symbolic"))
        info_row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        info_row.connect("activated", lambda *_: (dlg.close(), sysinfo_window.open_window(self)))
        info_group.add(info_row)
        page.add(info_group)

        page.add(self._updates_preferences())
        page.add(self._install_preferences(dlg))
        page.add(self._space_preferences())
        page.add(self._drivers_preferences())
        page.add(self._boxes_preferences())
        page.add(self._file_type_preferences())
        page.add(self._tray_preferences())

        lang_group = Adw.PreferencesGroup(title=_("Language"),
                                          description=_("Choose the language of this app. "
                                                        "It changes immediately."))
        codes = ["system"] + [c for c, _n in LANGUAGES]
        names = Gtk.StringList.new([_("Same as the system")] + [n for _c, n in LANGUAGES])
        saved = load_settings().get("language", "system")
        lang_row = Adw.ComboRow(title=_("Language"), model=names,
                                selected=codes.index(saved) if saved in codes else 0)
        lang_group.add(lang_row)
        page.add(lang_group)

        look_group = Adw.PreferencesGroup(title=_("Appearance"))
        schemes = ["default", "light", "dark"]
        scheme_row = Adw.ComboRow(title=_("Color scheme"),
                                  model=Gtk.StringList.new([_("Same as the system"), _("Light"), _("Dark")]))
        cur = load_settings().get("color_scheme", "default")
        scheme_row.set_selected(schemes.index(cur) if cur in schemes else 0)
        look_group.add(scheme_row)
        page.add(look_group)
        dlg.add(page)

        def on_scheme(row, _p):
            value = schemes[row.get_selected()]
            data = load_settings()
            data["color_scheme"] = value
            save_settings(data)
            self.get_application().apply_color_scheme(value)

        def on_lang(row, _p):
            value = codes[row.get_selected()]
            data = load_settings()
            if data.get("language", "system") == value:
                return
            data["language"] = value
            save_settings(data)
            app = self.get_application()
            dlg.close()
            GLib.idle_add(app.switch_language, value)

        scheme_row.connect("notify::selected", on_scheme)
        lang_row.connect("notify::selected", on_lang)
        dlg.present(self)

    def _show_shortcuts(self):
        body = "\n".join([f"Ctrl+F   {_('Search')}", f"Ctrl+S   {_('Select several programs')}",
                          f"Ctrl+O   {_('Open Package File')}", f"Ctrl+R / F5   {_('Rescan')}", f"Ctrl+I   {_('System Information')}", f"Ctrl+,   {_('Preferences')}", f"Ctrl+Q   {_('Quit')}"])
        dlg = Adw.AlertDialog(heading=_("Keyboard Shortcuts"), body=body)
        dlg.add_response("ok", _("Close"))
        dlg.present(self)
