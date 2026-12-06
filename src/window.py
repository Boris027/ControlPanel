import base64
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk  # noqa: E402

import backend  # noqa: E402
from i18n import LANGUAGES, N_, _, current_language, ngettext, save_settings, load_settings  # noqa: E402

SOURCE_LABEL = {"flatpak": "Flatpak", "rpm": "RPM", "snap": "Snap", "appimage": "AppImage"}

# (id, title, icon, predicate)
CATEGORIES = [
    ("apps", N_("All programs"), "view-app-grid-symbolic", lambda p: p.kind == "app"),
    ("flatpak", "Flatpak", "system-software-install-symbolic", lambda p: p.source == "flatpak" and p.kind == "app"),
    ("rpm", N_("RPM apps"), "application-x-executable-symbolic", lambda p: p.source == "rpm" and p.kind == "app"),
    ("snap", "Snap", "package-x-generic-symbolic", lambda p: p.source == "snap"),
    ("appimage", "AppImage", "application-x-appimage-symbolic", lambda p: p.source == "appimage"),
    ("unused", N_("Unused dependencies"), "edit-clear-all-symbolic", lambda p: p.kind == "unused"),
    ("packages", N_("System packages"), "preferences-system-symbolic",
     lambda p: p.source == "rpm" and p.kind in ("app", "package")),
]
CATEGORY_BLURB = {
    "unused": N_("Libraries and runtimes that nothing installed needs anymore (what dnf autoremove and "
                 "flatpak uninstall --unused would clean up). Safe to remove."),
    "packages": N_("Every RPM package on the system, libraries included. Be careful in here."),
}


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
        self._texture = None
        self._texture_loaded = False
        self.search_text = f"{self.name} {self.pkg} {self.summary}".lower()

    @property
    def texture(self):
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
        if self.source == "rpm" and self.kind == "package":
            return "package", _("Package")
        return self.source, SOURCE_LABEL[self.source]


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
        self.trash.connect("clicked", lambda *_: self.item and self.win.confirm_uninstall([self.item]))
        self.append(self.trash)

        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", lambda g, n, x, y: self._menu(x, y))
        self.add_controller(click)
        press = Gtk.GestureLongPress(touch_only=True)
        press.connect("pressed", lambda g, x, y: self._menu(x, y))
        self.add_controller(press)

    def _menu(self, x, y):
        if self.item:
            self.win.show_context_menu(self, self.item, x, y)

    def bind(self, item):
        self.item = item
        self.title.set_label(item.name)
        sub = item.summary or item.pkg
        if item.version and item.kind == "app":
            sub = f"{item.version}  ·  {sub}" if sub else item.version
        self.sub.set_label(sub.splitlines()[0] if sub else "")
        tex = item.texture
        if tex:
            self.icon.set_from_paintable(tex)
            self.tile.remove_css_class("generic")
        else:
            self.icon.set_from_icon_name("application-x-executable-symbolic" if item.kind == "app"
                                         else "package-x-generic-symbolic")
            self.tile.add_css_class("generic")
        for c in list(self.chip.get_css_classes()):
            if c.startswith("chip-"):
                self.chip.remove_css_class(c)
        cls, label = item.chip
        self.chip.add_css_class(f"chip-{cls}")
        self.chip.set_label(label)
        self.size.set_label(fmt_size(item.size))
        self.trash.set_sensitive(not item.protected)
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


class StatCard(Gtk.Box):
    def __init__(self, caption):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        self.add_css_class("stat-card")
        self.value = Gtk.Label(xalign=0, ellipsize=3)
        self.value.add_css_class("stat-value")
        cap = Gtk.Label(label=caption, xalign=0)
        cap.add_css_class("stat-caption")
        self.append(self.value)
        self.append(cap)


class ControlPanelWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=_("Control Panel"), default_width=1060, default_height=700)
        self.select_mode = False
        self.sort_key = "name"
        self.category = "apps"
        self.sel_count = 0
        self.rows = set()
        self.programs = []
        self._texture_busy = False

        self.store = Gio.ListStore.new(Program)
        self.filter = Gtk.CustomFilter.new(self._match)
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self.filter)
        self.sorter = Gtk.CustomSorter.new(self._compare)
        self.sorted = Gtk.SortListModel(model=self.filtered, sorter=self.sorter)
        self.filtered.connect("items-changed", lambda *_: self._update_view())

        self._build_ui()
        self._build_actions()
        self.load()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        self.split = Adw.NavigationSplitView(min_sidebar_width=230, max_sidebar_width=280, sidebar_width_fraction=0.26)
        self.toasts.set_child(self.split)

        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 780sp"))
        bp.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(bp)

        # ---- sidebar
        side_view = Adw.ToolbarView()
        side_header = Adw.HeaderBar()
        side_header.set_title_widget(Adw.WindowTitle(title=_("Control Panel"), subtitle=_("Programs & Features")))
        menu = Gio.Menu()
        sec = Gio.Menu()
        sec.append(_("Remove Unused Flatpak Runtimes"), "win.clean-flatpak")
        menu.append_section(None, sec)
        sec2 = Gio.Menu()
        sec2.append(_("Preferences"), "win.preferences")
        sec2.append(_("Keyboard Shortcuts"), "win.shortcuts")
        sec2.append(_("About Control Panel"), "app.about")
        menu.append_section(None, sec2)
        menu_btn = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True,
                                  tooltip_text=_("Main menu"))
        side_header.pack_end(menu_btn)
        side_view.add_top_bar(side_header)
        self.cat_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.cat_list.add_css_class("navigation-sidebar")
        self.cat_list.connect("row-selected", self._on_category_selected)
        side_scroll = Gtk.ScrolledWindow(child=self.cat_list, hscrollbar_policy=Gtk.PolicyType.NEVER)
        side_view.set_content(side_scroll)
        self.split.set_sidebar(Adw.NavigationPage.new(side_view, _("Control Panel")))

        # ---- content
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.select_btn = Gtk.ToggleButton(icon_name="selection-mode-symbolic", tooltip_text=_("Select several (Ctrl+S)"))
        self.select_btn.connect("toggled", lambda b: self.set_select_mode(b.get_active()))
        header.pack_start(self.select_btn)
        self.search_btn = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text=_("Search (Ctrl+F)"))
        header.pack_start(self.search_btn)

        sort_menu = Gio.Menu()
        for key, label in (("name", _("Name")), ("size", _("Size (largest first)")),
                           ("date", _("Install date (newest first)")), ("source", _("Source"))):
            sort_menu.append(label, f"win.sort::{key}")
        sort_btn = Gtk.MenuButton(icon_name="view-sort-descending-symbolic", menu_model=sort_menu,
                                  tooltip_text=_("Sort by"))
        header.pack_end(sort_btn)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Rescan (Ctrl+R)"), action_name="win.refresh")
        header.pack_end(refresh)
        self.content_title = Adw.WindowTitle(title=_("All programs"))
        header.set_title_widget(self.content_title)
        view.add_top_bar(header)

        self.search_entry = Gtk.SearchEntry(placeholder_text=_("Search by name or package…"), hexpand=True)
        self.search_entry.connect("search-changed", lambda *_: self.filter.changed(Gtk.FilterChange.DIFFERENT))
        sb = Gtk.SearchBar(child=self.search_entry, key_capture_widget=self)
        sb.connect_entry(self.search_entry)
        self.search_btn.bind_property("active", sb, "search-mode-enabled", GObject.BindingFlags.BIDIRECTIONAL)
        self.search_bar = sb
        view.add_top_bar(sb)

        # stats hero
        hero = Adw.Clamp(maximum_size=940, tightening_threshold=700)
        hero_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=8, margin_bottom=8,
                           margin_start=12, margin_end=12)
        self.hero_title = Gtk.Label(xalign=0)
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
        title_row.append(self.hero_title)
        self.clean_btn = Gtk.Button(label=_("Remove All Unused…"), visible=False, valign=Gtk.Align.CENTER)
        self.clean_btn.add_css_class("destructive-action")
        self.clean_btn.add_css_class("pill")
        self.clean_btn.connect("clicked", lambda *_: self.confirm_uninstall(
            [self.filtered.get_item(i) for i in range(self.filtered.get_n_items())]))
        title_row.append(self.clean_btn)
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
                                      description=_("Looking for Flatpak, RPM, Snap and AppImage programs"))
        spinner = Adw.Spinner(width_request=48, height_request=48)
        self.loading.set_child(spinner)
        self.empty = Adw.StatusPage(icon_name="edit-find-symbolic", title=_("Nothing found"))
        self.error = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("Couldn’t scan the system"))

        self.stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self.loading, "loading")
        self.stack.add_named(scroll, "list")
        self.stack.add_named(self.empty, "empty")
        self.stack.add_named(self.error, "error")

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(hero)
        body.append(self.stack)
        view.set_content(body)

        # selection action bar
        self.action_bar = Gtk.ActionBar(revealed=False)
        self.sel_label = Gtk.Label(label=_("{n} selected").format(n=0))
        self.sel_label.add_css_class("heading")
        self.action_bar.pack_start(self.sel_label)
        all_btn = Gtk.Button(label=_("Select All"))
        all_btn.add_css_class("flat")
        all_btn.connect("clicked", lambda *_: self._select_all(True))
        none_btn = Gtk.Button(label=_("Clear"))
        none_btn.add_css_class("flat")
        none_btn.connect("clicked", lambda *_: self._select_all(False))
        self.action_bar.pack_start(all_btn)
        self.action_bar.pack_start(none_btn)
        self.batch_btn = Gtk.Button(label=_("Uninstall Selected"), sensitive=False)
        self.batch_btn.add_css_class("destructive-action")
        self.batch_btn.add_css_class("pill")
        self.batch_btn.connect("clicked", lambda *_: self.confirm_uninstall(
            [p for p in self.programs if p.selected]))
        self.action_bar.pack_end(self.batch_btn)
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

        add("refresh", lambda *_: self.load())
        self.sort_action = add("sort", self._on_sort, "s", GLib.Variant.new_string("name"))
        add("clean-flatpak", lambda *_: self.clean_flatpak())
        add("shortcuts", lambda *_: self._show_shortcuts())
        add("preferences", lambda *_: self.show_preferences())
        add("search", lambda *_: self.search_btn.set_active(not self.search_btn.get_active()))
        add("select", lambda *_: self.select_btn.set_active(not self.select_btn.get_active()))
        app = self.get_application()
        app.set_accels_for_action("win.refresh", ["<Primary>r", "F5"])
        app.set_accels_for_action("win.search", ["<Primary>f"])
        app.set_accels_for_action("win.select", ["<Primary>s"])
        app.set_accels_for_action("win.preferences", ["<Primary>comma"])

    # ------------------------------------------------------------- loading
    def load(self):
        self.stack.set_visible_child_name("loading")
        self.set_select_mode(False)

        def worker():
            try:
                data, err = backend.scan(), None
            except Exception as exc:  # noqa: BLE001 - shown to the user
                data, err = None, str(exc)
            GLib.idle_add(self._loaded, data, err)

        threading.Thread(target=worker, daemon=True).start()

    def _loaded(self, data, err):
        if err is not None:
            self.error.set_description(err[:600])
            self.stack.set_visible_child_name("error")
            return False
        self.programs = [Program(d) for d in data]
        self.sel_count = 0
        for p in self.programs:
            p.connect("notify::selected", self._on_program_selected)
        self.store.splice(0, self.store.get_n_items(), self.programs)
        self._rebuild_sidebar()
        return False

    def _rebuild_sidebar(self):
        while (row := self.cat_list.get_row_at_index(0)) is not None:
            self.cat_list.remove(row)
        target = None
        for cid, title, icon, pred in CATEGORIES:
            count = sum(1 for p in self.programs if pred(p))
            if count == 0 and cid not in ("apps", "flatpak", "rpm", "unused"):
                continue
            row = Gtk.ListBoxRow()
            row.cat_id = cid
            box = Gtk.Box(spacing=12, margin_top=4, margin_bottom=4)
            box.append(Gtk.Image(icon_name=icon))
            lbl = Gtk.Label(label=_(title), xalign=0, hexpand=True)
            box.append(lbl)
            cnt = Gtk.Label(label=str(count))
            cnt.add_css_class("sidebar-count")
            box.append(cnt)
            row.set_child(box)
            self.cat_list.append(row)
            if cid == self.category:
                target = row
        self.cat_list.select_row(target or self.cat_list.get_row_at_index(0))
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self._update_view()

    def _on_category_selected(self, _lb, row):
        if row is None:
            return
        self.category = row.cat_id
        title = _(next(c[1] for c in CATEGORIES if c[0] == self.category))
        self.content_title.set_title(title)
        self.hero_title.set_label(title)
        blurb = _(CATEGORY_BLURB.get(self.category, ""))
        self.hero_blurb.set_label(blurb)
        self.hero_blurb.set_visible(bool(blurb))
        self.clean_btn.set_visible(self.category == "unused")
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self.split.set_show_content(True)

    # -------------------------------------------------- filter/sort/summary
    def _match(self, p, *_):
        pred = next(c[3] for c in CATEGORIES if c[0] == self.category)
        if not pred(p):
            return False
        q = self.search_entry.get_text().strip().lower()
        return not q or all(w in p.search_text for w in q.split())

    def _compare(self, a, b, *_):
        def cmp(x, y):
            return (x > y) - (x < y)
        k = self.sort_key
        if k == "size":
            r = cmp(b.size, a.size)
        elif k == "date":
            r = cmp(b.date, a.date)
        elif k == "source":
            r = cmp(a.source, b.source)
        else:
            r = 0
        return r or cmp(a.name.casefold(), b.name.casefold())

    def _on_sort(self, action, param):
        action.set_state(param)
        self.sort_key = param.get_string()
        self.sorter.changed(Gtk.SorterChange.DIFFERENT)

    def _update_view(self):
        n = self.filtered.get_n_items()
        total, big = 0, None
        for i in range(n):
            p = self.filtered.get_item(i)
            total += p.size
            if big is None or p.size > big.size:
                big = p
        self.stat_count.value.set_label(f"{n:,}")
        self.stat_size.value.set_label(fmt_size(total))
        self.stat_big.value.set_label(big.name if big and big.size else "—")
        if self.stack.get_visible_child_name() in ("loading", "error"):
            if not self.programs:
                return
        if n == 0:
            searching = bool(self.search_entry.get_text().strip())
            unused = self.category == "unused" and not searching
            self.empty.set_title(_("No results") if searching else _("All tidy!") if unused
                                 else _("Nothing installed here"))
            self.empty.set_description(_("Try a different search.") if searching else
                                       _("No unused dependencies were found.") if unused else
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
        self.action_bar.set_revealed(on)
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
            targets = [p for p in self.programs if p.selected]
        for p in targets:
            if not p.protected and p.selected != on:
                p.selected = on

    def _on_row_activated(self, _lv, pos):
        item = self.sorted.get_item(pos)
        if self.select_mode:
            if not item.protected:
                item.selected = not item.selected
        else:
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
                                   else "package-x-generic-symbolic")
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
        for title, val in rows:
            r = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(val or "—"), subtitle_selectable=True)
            r.add_css_class("property")
            group.add(r)
        page.append(group)
        loc_group = Adw.PreferencesGroup(title=_("Locations"), margin_top=12)
        loading = Adw.ActionRow(title=_("Looking for files…"))
        loading.add_prefix(Adw.Spinner(width_request=16, height_request=16))
        loc_group.add(loading)
        page.append(loc_group)
        self._fill_locations(p, loc_group, loading)
        btn = Gtk.Button(label=_("Uninstall…") if not p.protected else _("Protected system package"),
                         halign=Gtk.Align.CENTER, margin_top=18, sensitive=not p.protected)
        btn.add_css_class("destructive-action")
        btn.add_css_class("pill")
        btn.connect("clicked", lambda *_: (dlg.close(), self.confirm_uninstall([p])))
        page.append(btn)
        tv.set_content(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER))
        dlg.set_child(tv)
        dlg.present(self)

    def _fill_locations(self, p, group, placeholder):
        def worker():
            try:
                res = backend.locate([p])[p.key]
            except Exception as exc:  # noqa: BLE001
                res = {"error": str(exc)}
            GLib.idle_add(done, res)

        def done(res):
            group.remove(placeholder)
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
                group.add(Adw.ActionRow(title=res.get("error") or _("No install folder or user data found")))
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

        item(_("Show Details"), lambda: self.show_details(p))
        item(_("Open Install Location"), lambda: self.open_location(p, "install"))
        if p.kind != "unused":
            item(_("Open Data Folder"), lambda: self.open_location(p, "data"))
        item(_("Copy Package Name"), lambda: (self.get_clipboard().set(p.pkg),
                                           self.toasts.add_toast(Adw.Toast(title=_("Copied")))))
        box.append(Gtk.Separator(margin_top=4, margin_bottom=4))
        b = item(_("Uninstall…"), lambda: self.confirm_uninstall([p]), destructive=True)
        b.set_sensitive(not p.protected)
        pop.set_child(box)
        pop.connect("closed", lambda *_: GLib.idle_add(pop.unparent))
        pop.popup()

    def open_location(self, p, kind):
        def worker():
            try:
                res = backend.locate([p])[p.key][kind]
            except Exception:  # noqa: BLE001
                res = []
            GLib.idle_add(done, res)

        def done(res):
            if not res:
                self.toasts.add_toast(Adw.Toast(title=_("No install folder found") if kind == "install"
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
        sources = {i.source for i in items}
        dlg = Adw.AlertDialog(heading=_("Uninstall {name}?").format(name=items[0].name) if n == 1
                           else _("Uninstall {n} programs?").format(n=n))
        notes = []
        if "appimage" in sources:
            notes.append(_("AppImage files are deleted permanently."))
        if "rpm" in sources:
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
                        if it.source != "flatpak" and not backend.is_safe_data_path(e["path"]):
                            continue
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

        rpm_items = [i for i in items if i.source == "rpm"]
        if rpm_items:
            status = Gtk.Box(spacing=10)
            spin = Adw.Spinner(width_request=18, height_request=18)
            status_lbl = Gtk.Label(label=_("Checking what else would be removed…"), xalign=0, wrap=True, hexpand=True)
            status.append(spin)
            status.append(status_lbl)
            box.append(status)
            dlg.set_response_enabled("remove", False)

            def worker():
                try:
                    res = backend.preview_rpm_removal([i.pkg for i in rpm_items])
                except Exception:  # noqa: BLE001
                    res = None
                GLib.idle_add(show_preview, res)

            def show_preview(res):
                status.remove(spin)
                chosen = {i.pkg.rsplit(".", 1)[0] for i in rpm_items}
                extra = [(nm, role) for nm, role in (res or []) if nm not in chosen and role != "target"]
                if res is None:
                    status_lbl.set_label(_("Couldn’t check dependencies; dnf will refuse unsafe removals."))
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
                    status_lbl.set_label("\n".join(parts))
                    if dep:
                        status_lbl.add_css_class("warning")
                dlg.set_response_enabled("remove", True)
                return False

            threading.Thread(target=worker, daemon=True).start()

        dlg.set_extra_child(box)

        def on_response(_d, response):
            if response == "remove":
                paths = {}
                if data_exp is not None and data_exp.get_enable_expansion():
                    for it, path, chk in data_checks:
                        if chk.get_active():
                            paths.setdefault(it.key, []).append(path)
                self.start_uninstall(items, paths)

        dlg.connect("response", on_response)
        dlg.present(self)

    def start_uninstall(self, items, data_paths):
        steps = backend.build_steps(items, data_paths)
        dlg = Adw.Dialog(can_close=False, content_width=360)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=32, margin_bottom=32,
                      margin_start=24, margin_end=24)
        box.append(Adw.Spinner(width_request=40, height_request=40))
        label = Gtk.Label(label=_("Starting…"), wrap=True, justify=Gtk.Justification.CENTER)
        label.add_css_class("title-4")
        box.append(label)
        dlg.set_child(box)
        dlg.present(self)

        def worker():
            results = []
            for s in steps:
                GLib.idle_add(label.set_label, _("Removing {label}…").format(label=s.label))
                results.append(backend.run_step(s))
            gone = [i for r in results if r.ok for i in r.step.items]
            data_step = backend.build_data_step(gone, data_paths) if data_paths else None
            if data_step:
                GLib.idle_add(label.set_label, _("Deleting leftover data…"))
                results.append(backend.run_step(data_step))
            GLib.idle_add(self._finish_uninstall, dlg, results)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_uninstall(self, dlg, results):
        dlg.force_close()
        removed = sum(len(r.step.items) for r in results if r.ok)
        failed = [r for r in results if not r.ok]
        if removed:
            self.toasts.add_toast(Adw.Toast(title=ngettext("Uninstalled {n} program", "Uninstalled {n} programs",
                                                         removed).format(n=removed)))
        if failed:
            err = Adw.AlertDialog(heading=_("Some programs couldn’t be uninstalled"),
                                  body="\n".join(f"• {r.step.label}" for r in failed))
            text = "\n\n".join(r.output or _("The command failed without output "
                                         "(the password prompt may have been cancelled).") for r in failed)
            view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
            view.get_buffer().set_text(text[-4000:])
            sc = Gtk.ScrolledWindow(child=view, min_content_height=120, max_content_height=220)
            sc.add_css_class("card")
            err.set_extra_child(sc)
            err.add_response("ok", _("Close"))
            err.present(self)
        self.load()
        return False

    def clean_flatpak(self):
        dlg = Adw.AlertDialog(heading=_("Remove unused runtimes?"),
                              body=_("Deletes Flatpak runtimes and extensions that no installed app needs anymore. "
                                     "This is safe and usually frees several gigabytes."))
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("go", _("Remove Unused"))
        dlg.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_close_response("cancel")

        def on_response(_d, r):
            if r != "go":
                return

            def worker():
                res = backend.remove_unused_flatpak_runtimes()
                GLib.idle_add(done, res)

            def done(res):
                msg = _("Unused runtimes removed") if res.ok else _("Couldn’t remove unused runtimes")
                self.toasts.add_toast(Adw.Toast(title=msg))
                return False

            self.toasts.add_toast(Adw.Toast(title=_("Removing unused runtimes…")))
            threading.Thread(target=worker, daemon=True).start()

        dlg.connect("response", on_response)
        dlg.present(self)

    def show_preferences(self):
        dlg = Adw.PreferencesDialog(title=_("Preferences"))
        page = Adw.PreferencesPage(title=_("General"), icon_name="preferences-system-symbolic")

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
                          f"Ctrl+R / F5   {_('Rescan')}", f"Ctrl+,   {_('Preferences')}", f"Ctrl+Q   {_('Quit')}"])
        dlg = Adw.AlertDialog(heading=_("Keyboard Shortcuts"), body=body)
        dlg.add_response("ok", _("Close"))
        dlg.present(self)
