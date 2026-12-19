# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""A tray icon with a menu, straight on D-Bus (StatusNotifierItem and dbusmenu). No GTK in here.

KDE, Cinnamon, XFCE, Budgie, LXQt and others show these icons; GNOME needs the AppIndicator extension.
"""
from gi.repository import Gio, GLib

from launcher import WATCHER

ITEM_PATH, MENU_PATH = "/StatusNotifierItem", "/MenuBar"
ITEM_XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="WindowId" type="i" access="read"/><property name="IconName" type="s" access="read"/>
<property name="IconThemePath" type="s" access="read"/><property name="OverlayIconName" type="s" access="read"/>
<property name="AttentionIconName" type="s" access="read"/>
<property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
<method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
<signal name="NewIcon"/><signal name="NewToolTip"/><signal name="NewTitle"/>
<signal name="NewStatus"><arg type="s"/></signal></interface></node>"""
MENU_XML = """<node><interface name="com.canonical.dbusmenu">
<property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
<property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
<arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
<arg type="a(ia{sv})" direction="out"/></method>
<method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/>
<arg type="u" direction="in"/></method>
<method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
<method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/>
<arg type="ai" direction="out"/></method>
<signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
<signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})"/><arg type="a(ias)"/></signal></interface></node>"""


class Tray:
    def __init__(self, bus, app_id, theme_path, on_open):
        """`on_open(token)` is called when the icon is clicked."""
        self.bus, self.app_id, self.theme_path, self.on_open = bus, app_id, theme_path, on_open
        self.icon, self.title, self.text = app_id, "", ""
        self.menu = []      # (id, label, enabled, callback), label None: separator
        self.revision = 1
        self.token = ""
        for path, xml, call, get in ((ITEM_PATH, ITEM_XML, self._item_call, self._item_get),
                                     (MENU_PATH, MENU_XML, self._menu_call, self._menu_get)):
            bus.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], call, get, None)
        # Also registers again when the desktop's panel was restarted.
        Gio.bus_watch_name_on_connection(bus, WATCHER, Gio.BusNameWatcherFlags.NONE, self._register, None)

    def _register(self, bus, _name, _owner):
        bus.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                 GLib.Variant("(s)", (bus.get_unique_name(),)), None, Gio.DBusCallFlags.NONE, -1, None, self._registered)

    @staticmethod
    def _registered(bus, result):
        try:
            bus.call_finish(result)
        except GLib.Error as exc:
            print("tray icon:", exc.message, flush=True)

    def _emit(self, path, interface, signal, args=None):
        self.bus.emit_signal(None, path, interface, signal, args)

    def update(self, icon, title, text, menu):
        """Show another icon, tooltip and menu. `menu`: [(label, enabled, callback)], None for a separator."""
        new = [(n, *(entry or (None, True, None))) for n, entry in enumerate(menu, 1)]
        if (icon, title, text) != (self.icon, self.title, self.text):
            self.icon, self.title, self.text = icon, title, text
            for signal in ("NewIcon", "NewToolTip", "NewTitle"):
                self._emit(ITEM_PATH, "org.kde.StatusNotifierItem", signal)
        changed = [m[:3] for m in new] != [m[:3] for m in self.menu]
        self.menu = new
        if changed:
            self.revision += 1
            self._emit(MENU_PATH, "com.canonical.dbusmenu", "LayoutUpdated", GLib.Variant("(ui)", (self.revision, 0)))

    # ---------------------------------------------------------------- icon
    def _item_get(self, _bus, _sender, _path, _interface, name):
        return {
            "Category": GLib.Variant("s", "SystemServices"), "Id": GLib.Variant("s", self.app_id),
            "Title": GLib.Variant("s", self.title), "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0), "IconName": GLib.Variant("s", self.icon),
            "IconThemePath": GLib.Variant("s", self.theme_path), "OverlayIconName": GLib.Variant("s", ""),
            "AttentionIconName": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", (self.icon, [], self.title, self.text)),
            "ItemIsMenu": GLib.Variant("b", False), "Menu": GLib.Variant("o", MENU_PATH)}.get(name)

    def _item_call(self, _bus, _sender, _path, _interface, method, args, invocation):
        invocation.return_value(None)
        if method == "ProvideXdgActivationToken":
            self.token = args.unpack()[0]
        elif method in ("Activate", "SecondaryActivate"):
            token, self.token = self.token, ""
            self.on_open(token)

    # ---------------------------------------------------------------- menu
    def _properties(self, number):
        if number == 0:
            return {"children-display": GLib.Variant("s", "submenu")}
        entry = next((m for m in self.menu if m[0] == number), None)
        if entry is None:
            return {}
        if entry[1] is None:
            return {"type": GLib.Variant("s", "separator")}
        # "_" marks a shortcut letter
        return {"label": GLib.Variant("s", entry[1].replace("_", "__")), "enabled": GLib.Variant("b", entry[2]),
                "visible": GLib.Variant("b", True)}

    def _menu_get(self, _bus, _sender, _path, _interface, name):
        return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"),
                "Status": GLib.Variant("s", "normal"), "IconThemePath": GLib.Variant("as", [])}.get(name)

    def _event(self, number, kind):
        entry = next((m for m in self.menu if m[0] == number), None)
        if kind == "clicked" and entry and entry[2] and entry[3]:
            GLib.idle_add(lambda: entry[3]() and False)

    def _menu_call(self, _bus, _sender, _path, _interface, method, args, invocation):
        args = args.unpack()
        if method == "GetLayout":
            children = [] if args[0] else [GLib.Variant("(ia{sv}av)", (m[0], self._properties(m[0]), [])) for m in self.menu]
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (
                self.revision, (args[0], self._properties(args[0]), children))))
        elif method == "GetGroupProperties":
            wanted = args[0] or [0] + [m[0] for m in self.menu]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", ([(n, self._properties(n)) for n in wanted],)))
        elif method == "GetProperty":
            value = self._properties(args[0]).get(args[1]) or GLib.Variant("s", "")
            invocation.return_value(GLib.Variant("(v)", (value,)))
        elif method == "Event":
            invocation.return_value(None)
            self._event(args[0], args[1])
        elif method == "EventGroup":
            invocation.return_value(GLib.Variant("(ai)", ([],)))
            for event in args[0]:
                self._event(event[0], event[1])
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
        else:
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
