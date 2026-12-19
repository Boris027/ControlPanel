# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""What "Install programs" shows before anything is searched: popular, new and other programs, page by page."""
import locale

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

import backend
import exchange
from i18n import N_, _
from pm import registry

PREVIEW = 6  # programs per section on the overview
CATEGORIES = (("audiovideo", N_("Music and video")), ("game", N_("Games")), ("graphics", N_("Graphics and photos")),
              ("network", N_("Internet and chat")), ("office", N_("Office")), ("education", N_("Education")),
              ("development", N_("Programming")), ("science", N_("Science")), ("healthfitness", N_("Health and fitness")),
              ("utility", N_("Tools")), ("system", N_("System")))


class Card(Gtk.FlowBoxChild):
    """One program of the catalogue."""

    def __init__(self, win, item):
        super().__init__()
        from install_ui import set_icon
        self.item = item
        self.add_css_class("app-card")
        box = Gtk.Box(spacing=12)
        icon = Gtk.Image(pixel_size=48, valign=Gtk.Align.START)
        icon.add_css_class("card-icon")
        set_icon(icon, item)
        box.append(icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        title = Gtk.Label(label=item.name, xalign=0, ellipsize=3)
        title.add_css_class("row-title")
        text.append(title)
        # Always two lines high, so that the cards of a row line up.
        about = Gtk.Label(label=item.summary.strip() or item.pkg, xalign=0, yalign=0, wrap=True, lines=2, ellipsize=3,
                          width_chars=16, max_width_chars=24, height_request=36)
        about.add_css_class("row-sub")
        text.append(about)
        bottom = Gtk.Box(spacing=6, margin_top=4)
        facts = []
        if item.extra.get("installs"):
            facts.append(_("{n} a month").format(n=locale.format_string("%d", item.extra["installs"], grouping=True)))
        elif item.source != "flatpak":
            facts.append(registry.BY_ID[item.source].label)
        note = Gtk.Label(label="  ·  ".join(facts), xalign=0, hexpand=True, ellipsize=3)
        note.add_css_class("card-note")
        if item.extra.get("installs"):
            note.set_tooltip_text(_("Installations in the last month"))
        bottom.append(note)
        self.button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.button.connect("clicked", lambda *_a: win.confirm_install(item))
        bottom.append(self.button)
        text.append(bottom)
        box.append(text)
        self.set_child(box)
        self.refresh()

    def refresh(self):
        have = self.item.installed is not None
        self.button.set_label(_("Installed") if have else _("Install"))
        self.button.set_sensitive(not have)
        self.button.set_css_classes(["pill-small", "card-button"] + ([] if have else ["suggested-action"]))


def pill_box():
    """A row of filter buttons that wraps to more lines when they don't fit (a plain box with old libadwaita)."""
    if hasattr(Adw, "WrapBox"):
        return Adw.WrapBox(child_spacing=6, line_spacing=6)
    return Gtk.Box(spacing=6)


class DiscoverMixin:
    """Part of ControlPanelWindow, next to InstallMixin. A place is None (the overview) or (manager id, section id)."""

    def _init_discover(self):
        self._place = None
        self._page_no = 1
        self._pages = {}      # {(manager id, section, page): ([Program], number of pages) or error text}
        self._loading = set()
        self._shown = None    # what the widgets currently show
        self._cards = []
        self._section_buttons = {}

    # ------------------------------------------------------------------ UI
    def _build_discover(self):
        self.section_box = pill_box()
        self.category_btn = Gtk.MenuButton(label=_("Categories"))
        self.category_btn.add_css_class("kind-filter")
        browse = Gio.SimpleAction.new("category", GLib.VariantType.new("s"))
        browse.connect("activate", lambda _a, value: self.browse_category(value.get_string()))
        self.add_action(browse)

        self.discover_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22, margin_top=8, margin_bottom=20,
                                     margin_start=12, margin_end=12)
        clamp = Adw.Clamp(child=self.discover_body, maximum_size=940, tightening_threshold=700)
        self.discover_scroll = Gtk.ScrolledWindow(child=clamp, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)

        self.pager = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER, margin_top=8, margin_bottom=8, visible=False)
        self.prev_btn = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=_("Previous page"))
        self.next_btn = Gtk.Button(icon_name="go-next-symbolic", tooltip_text=_("Next page"))
        self.page_label = Gtk.Label()
        self.page_label.add_css_class("heading")
        for btn, step in ((self.prev_btn, -1), (self.next_btn, 1)):
            btn.add_css_class("circular")
            btn.connect("clicked", lambda _b, step=step: self._turn_page(step))
        for w in (self.prev_btn, self.page_label, self.next_btn):
            self.pager.append(w)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self.discover_scroll)
        page.append(self.pager)
        return page

    def _places(self):
        """Sections of all catalogues on this system: [((manager id, section id), title)]."""
        return [((m.id, sid), title) for m in backend.browse_managers() for sid, title in m.sections]

    def _refresh_sections(self):
        """The buttons above the programs."""
        wanted = [None] + [place for place, _title in self._places()]
        if list(self._section_buttons) != wanted:
            while (child := self.section_box.get_first_child()) is not None:
                self.section_box.remove(child)
            self._section_buttons = {}
            for place, title in [(None, N_("Discover"))] + self._places():
                btn = Gtk.ToggleButton(label=_(title), group=self._section_buttons.get(None))
                btn.add_css_class("kind-filter")
                btn.connect("clicked", lambda _b, place=place: self.open_place(place))
                self._section_buttons[place] = btn
                self.section_box.append(btn)
                if place is None:
                    self.section_box.append(self.category_btn)  # near the start, where it is always seen
            menu = Gio.Menu()
            for cid, title in CATEGORIES:
                if any(cid in m.categories for m in backend.browse_managers()):
                    menu.append(_(title), f"win.category::{cid}")
            self.category_btn.set_menu_model(menu)
        category = self._place is not None and self._place[1].startswith("category/")
        for place, btn in self._section_buttons.items():
            btn.set_active(place == self._place)
        self.category_btn.set_label(self._title(self._place) if category else _("Categories"))
        (self.category_btn.add_css_class if category else self.category_btn.remove_css_class)("chosen")

    def _title(self, place):
        mid, section = place
        if section.startswith("category/"):
            own = {name: cid for cid, name in registry.BY_ID[mid].categories.items()}
            return _(dict(CATEGORIES)[own[section.split("/", 1)[1]]])
        return _(dict(registry.BY_ID[mid].sections)[section])

    # ---------------------------------------------------------- navigation
    def browse_category(self, cid):
        m = next((m for m in backend.browse_managers() if cid in m.categories), None)
        if m:
            self.open_place((m.id, "category/" + m.categories[cid]))

    def open_place(self, place):
        self._place, self._page_no = place, 1
        self._refresh_discover()

    def _turn_page(self, step):
        self._page_no += step
        self._refresh_discover()

    def _reload_catalogue(self, only_errors=False):
        """Forget pages (all, or those that failed) and load them again."""
        self._pages = {k: v for k, v in self._pages.items() if only_errors and not isinstance(v, str)}
        self._shown = None

    def _page(self, place, number):
        """The wanted page, or None: it is being loaded, and the view is refreshed afterwards."""
        key = (*place, number)
        if key not in self._pages and key not in self._loading:
            self._loading.add(key)

            def done(res, err):
                from window import Program
                self._loading.discard(key)
                if err:
                    self._pages[key] = err
                else:
                    m = registry.BY_ID[place[0]]
                    self._pages[key] = [p for p in map(Program, res[0]) if m.can_get(p)], res[1]
                if not self._query:
                    self._refresh_discover()

            exchange.in_background(lambda: backend.browse(*key), done)
        return self._pages.get(key)

    # ------------------------------------------------------------- content
    def _refresh_discover(self):
        from install_ui import is_install
        if not is_install(self.category) or self.system is None or self._query:
            return
        if self._place is not None and self._place[0] not in [m.id for m in backend.browse_managers()]:
            self._place, self._page_no = None, 1
        self._refresh_sections()
        places = [self._place] if self._place else [p for p, _t in self._places()]
        data = {p: self._page(p, self._page_no) for p in places}
        for programs in (d[0] for d in data.values() if isinstance(d, tuple)):
            self._mark_installed(programs)
        signature = (self._place, self._page_no, [id(d) if d is not None else 0 for d in data.values()])
        if signature == self._shown:  # nothing new: only the buttons may change
            for card in self._cards:
                card.refresh()
            return
        if self._shown is None or self._shown[:2] != signature[:2]:
            self.discover_scroll.get_vadjustment().set_value(0)
        self._shown = signature

        while (child := self.discover_body.get_first_child()) is not None:
            self.discover_body.remove(child)
        self._cards = []
        for place, content in data.items():
            self.discover_body.append(self._section(place, content))
        content = data.get(self._place)
        pages = content[1] if isinstance(content, tuple) else 0
        if self._place and (pages > 1 or self._page_no > 1):
            self.page_label.set_label(_("Page {n} of {total}").format(n=self._page_no, total=max(pages, self._page_no))
                                      if pages else _("Page {n}").format(n=self._page_no))
            self.prev_btn.set_sensitive(self._page_no > 1)
            self.next_btn.set_sensitive(self._page_no < pages)
            self.pager.set_visible(True)
        else:
            self.pager.set_visible(False)

    def _section(self, place, content):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        head = Gtk.Box(spacing=12)
        title = Gtk.Label(label=self._title(place), xalign=0, hexpand=True, ellipsize=3)
        title.add_css_class("title-3")
        head.append(title)
        if self._place is None:
            more = Gtk.Button(label=_("See all"), valign=Gtk.Align.CENTER)
            more.add_css_class("flat")
            more.connect("clicked", lambda *_a: self.open_place(place))
            head.append(more)
        box.append(head)
        if content is None:
            spinner = Adw.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER, margin_top=40,
                                  margin_bottom=40)
            box.append(spinner)
        elif isinstance(content, str):
            row = Gtk.Box(spacing=12)
            row.append(Gtk.Label(label=_("Couldn’t load this. Check your internet connection."), xalign=0, wrap=True,
                                 hexpand=True, tooltip_text=content[-300:]))
            again = Gtk.Button(label=_("Try Again"), valign=Gtk.Align.CENTER)
            again.connect("clicked", lambda *_a: (self._reload_catalogue(only_errors=True), self._refresh_discover()))
            row.append(again)
            box.append(row)
        elif not content[0]:
            box.append(Gtk.Label(label=_("No programs of this kind were found."), xalign=0))
        else:
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, min_children_per_line=1,
                               max_children_per_line=3, column_spacing=10, row_spacing=10, activate_on_single_click=True)
            flow.connect("child-activated", lambda _f, card: self.show_result(card.item))
            for p in content[0][:PREVIEW] if self._place is None else content[0]:
                card = Card(self, p)
                card.set_cursor(Gdk.Cursor.new_from_name("pointer"))
                self._cards.append(card)
                flow.append(card)
            box.append(flow)
        return box
