# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Main menu → Health Check: does the system need attention, and what can be done about it (see health.py)."""
from gi.repository import Adw, GLib, Gtk

import backend
import exchange
from i18n import N_, _, ngettext

# id: (title, what is said if all is well, what to do if not)
CHECKS = {
    "disks": (N_("Disk space"), N_("There is enough free space."),
              N_("A full disk makes programs fail and updates impossible. Delete or move what you don’t need.")),
    "read_only": (N_("Home folder"), "", N_("Nothing can be saved at the moment, which often means that the disk has errors. Back up your files.")),
    "drives": (N_("Condition of the drives"), N_("Your drives report no problems."),
               N_("This drive reports that it is failing. Back up your files now and replace it.")),
    "services": (N_("System services"), N_("All services are running."), N_("These parts of the system stopped with an error. The details say why.")),
    "restart": (N_("Restart"), N_("No restart is needed."), N_("Updates only take effect after you restart your computer.")),
    "packages": (N_("Installed packages"), N_("No package is incomplete."),
                 N_("These packages were left half installed or lack something they need. Installing all updates often repairs them.")),
    "crashes": (N_("Crashes"), N_("No program crashed repeatedly this week."),
                N_("These programs crashed several times this week. An update of them may help.")),
    "updates": (N_("Updates"), N_("Everything is up to date."), N_("Updates also close security holes.")),
}
ICONS = {"ok": ("object-select-symbolic", "success"), "warning": ("dialog-warning-symbolic", "warning"),
         "bad": ("dialog-error-symbolic", "error")}


def findings(check):
    """One line for each thing that was found."""
    from window import fmt_size
    lines = []
    for i in check["items"]:
        if check["id"] == "disks":
            lines.append(_("{disk}: {free} free of {total}").format(disk=i["name"], free=fmt_size(i["free"]), total=fmt_size(i["total"])))
        elif check["id"] == "crashes":
            lines.append(ngettext("{name}: {n} crash", "{name}: {n} crashes", i["count"]).format(name=i["name"], n=i["count"]))
        else:
            lines.append(i["name"] + (f" – {i['detail']}" if i.get("detail") else ""))
    return lines


def own_checks(win, checks):
    """Adds what the window knows already: updates, and whether one of them needs a restart."""
    checks = [dict(c) for c in checks]
    if win.restart_needed:
        checks = [c for c in checks if c["id"] != "restart"] + [{"id": "restart", "level": "warning", "items": []}]
    if win.updates_enabled and win.last_check:
        n = sum(1 for u in win.updates if not u.protected)
        checks.append({"id": "updates", "level": "warning" if n else "ok",
                       "items": [{"name": ngettext("{n} update available", "{n} updates available", n).format(n=n)}] if n else []})
    return sorted(checks, key=lambda c: (-list(ICONS).index(c["level"]), list(CHECKS).index(c["id"])))


class HealthCheck:
    """The dialog."""

    def __init__(self, win):
        self.win = win
        self.rows = []
        self.stack = Gtk.Stack()
        loading = Adw.StatusPage(title=_("Checking your system…"))
        loading.set_child(Adw.Spinner(width_request=48, height_request=48))
        self.stack.add_named(loading, "loading")
        page = Adw.PreferencesPage()
        self.group = Adw.PreferencesGroup()
        page.add(self.group)
        self.stack.add_named(page, "list")
        self.failed = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("Couldn’t check the system"))
        self.stack.add_named(self.failed, "error")
        self.again = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Check again"))
        self.again.connect("clicked", lambda _b: self.load())
        header = Adw.HeaderBar()
        header.pack_start(self.again)
        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(header)
        self.dialog = Adw.Dialog(title=_("Health Check"), content_width=600, content_height=680, child=view)
        self.dialog.present(win)
        self.load()

    def load(self):
        self.again.set_sensitive(False)
        self.stack.set_visible_child_name("loading")
        exchange.in_background(backend.check_health, self._loaded)

    def _loaded(self, checks, err):
        self.again.set_sensitive(True)
        if err:
            self.failed.set_description(GLib.markup_escape_text(err[-600:]))
            self.stack.set_visible_child_name("error")
            return
        self.show(own_checks(self.win, checks))
        self.stack.set_visible_child_name("list")

    def show(self, checks):
        for row in self.rows:
            self.group.remove(row)
        n = sum(1 for c in checks if c["level"] != "ok")
        self.group.set_title(ngettext("{n} thing needs your attention", "{n} things need your attention", n).format(n=n) if n
                             else _("Your system looks healthy"))
        self.group.set_description(_("This only looks at your system and changes nothing. What can’t be checked on it isn’t listed."))
        self.rows = [self._row(c) for c in checks]
        for row in self.rows:
            self.group.add(row)

    def _row(self, check):
        title, fine, advice = CHECKS[check["id"]]
        text = _(fine) if check["level"] == "ok" else "\n".join([*findings(check), _(advice)])
        if check.get("dkms"):
            text = _("dkms.service couldn’t build drivers for the running kernel, but your system has them already. Nothing is missing.") + (
                "\n" + text if check["level"] != "ok" else "")
        row = Adw.ActionRow(title=_(title), subtitle=GLib.markup_escape_text(text), subtitle_selectable=check["level"] != "ok")
        icon, colour = ICONS[check["level"]]
        img = Gtk.Image(icon_name=icon)
        img.add_css_class(colour)
        row.add_prefix(img)
        action = self._action(check)
        if action:
            button = Gtk.Button(label=action[0], valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _b: action[1]())
            row.add_suffix(button)
        return row

    def _action(self, check):
        """(label, what it does) of the button of a problem, or None."""
        if check["level"] == "ok":
            return None
        if check["id"] == "disks" and self.win.space_enabled:
            return _("Free Up Space"), lambda: self._go("space")
        if check["id"] in ("updates", "packages") and self.win.updates_enabled:
            return _("Show Updates"), lambda: self._go("updates")
        log = "\n\n".join(i["log"] for i in check["items"] if i.get("log"))
        if log:
            return _("Details"), lambda: exchange.show_problems(self.win, _("What the services said"), "", log)
        return None

    def _go(self, category):
        self.dialog.close()
        self.win.open_section(category)
