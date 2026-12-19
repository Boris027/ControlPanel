# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The optional "Updates" part of the main window: sidebar section, checking, confirming and installing."""
import time
from collections import deque

from gi.repository import Adw, Gio, GLib, Gtk

import backend
import exchange
import launcher
import state
from i18n import _, load_settings, ngettext, save_settings
from pm import registry


def is_updates(category):
    """Sidebar sections of the updates are called "updates" and "updates:<manager>"."""
    return category.split(":")[0] == "updates"


class UpdatesMixin:
    """Part of ControlPanelWindow. `self.updates` are Program objects of kind "update", stored after the programs."""

    def _init_updates(self):
        self.updates_wanted = bool(load_settings().get("updates", False))  # the setting
        self._updates_row = self._interval_row = self._auto_row = self._tray_row = None
        self.updates = []
        self.update_errors = {}
        self.last_check = 0      # when the last check finished
        self.last_fresh = False  # package lists were downloaded since the app was started
        self.restart_needed = False
        self.updating = False    # updates or programs are being installed
        self._checking = False
        self._check_again = None
        self._quiet = False      # sidebar changes that the user didn't make
        self._stored = {"time": 0, "installed": 0}  # what we know of the file shared with the background service
        self._state_monitor = Gio.File.new_for_path(state.path()).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._state_monitor.connect("changed", lambda *_a: self._state_changed())
        self.connect("close-request", self._on_close_request)

    @property
    def updates_enabled(self):
        """Switched on, and possible on the operating system that was detected."""
        return self.updates_wanted and self.system is not None and backend.can_update_os()

    def _take_over_updates(self, old):
        for name in ("updates", "update_errors", "last_check", "last_fresh", "restart_needed"):
            setattr(self, name, getattr(old, name))
        self._stored = old._stored
        for u in self.updates:
            u.selected = False

    # -------------------------------------------------- shared with the background service
    def check_if_due(self):
        """After a scan: show what the last check found, and look again if the schedule says so."""
        if not self.updates_enabled:
            return
        self._load_updates()
        if state.is_due(state.load(), state.interval()):
            self.check_updates()

    def _load_updates(self):
        from window import Program
        data = self._stored = state.load()
        if not data["time"]:
            return
        self.update_errors = data["errors"]
        self.last_check = data["time"]
        self.restart_needed = self.restart_needed or data["restart"]
        self.restart_banner.set_revealed(self.restart_needed)
        self._set_updates([Program(u) for u in data["updates"] if u["source"] in registry.BY_ID])

    def _store_updates(self):
        state.save(time=self.last_check, updates=[state.record(u) for u in self.updates], errors=self.update_errors,
                   restart=self.restart_needed, system=self.system["pretty"])
        self._stored = state.load()

    def _state_changed(self):
        """The file was written: by us, or by the background service."""
        data = state.load()
        if data["boxes"] != self._stored.get("boxes") and self.boxes_enabled and self.boxes_info and not self.updating:
            self.load_boxes()
        if data == self._stored or not self.updates_enabled or self.updating:
            self._stored["boxes"] = data["boxes"]
            return
        if data["installed"] != self._stored["installed"]:
            self._stored = data
            self.load()  # it installed updates: the list of programs has other versions now (again, if it is scanning)
        elif not self._checking and not self._scanning:
            self._load_updates()

    def lock_system(self):
        """The lock for installing or removing something, or None (and a message) while the service is busy with it."""
        lock = state.install_lock()
        if lock is None:
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Updates are being installed in the background. Please wait.")))
        return lock

    def begin_work(self):
        """Call before changing the system: takes the lock and keeps the window open. None: not possible now, the user was
        told. Give the result to end_work()."""
        if self.updating:
            self.warn_updating()
            return None
        lock = self.lock_system()
        self.updating = lock is not None
        return lock

    def end_work(self, lock):
        self.updating = False
        lock.close()

    # ------------------------------------------------------------------ UI
    def _updates_preferences(self):
        group = Adw.PreferencesGroup(title=_("Updates"))
        row = self._updates_row = Adw.SwitchRow(title=_("Show the Updates section"))
        self._refresh_updates_row()
        row.connect("notify::active", lambda r, _p: r.is_sensitive() and self.set_updates_enabled(r.get_active()))
        group.add(row)
        titles = [_(title) for _id, title, _s in state.INTERVALS]
        ids = [i[0] for i in state.INTERVALS]
        when = self._interval_row = Adw.ComboRow(title=_("Look for updates"), model=Gtk.StringList.new(titles),
                                                 selected=ids.index(state.interval()))
        when.set_subtitle(_("You can always look yourself with “Check for Updates”."))
        when.connect("notify::selected", lambda r, _p: self._set_interval(ids[r.get_selected()]))
        self._refresh_updates_row()
        group.add(when)
        auto = self._auto_row = Adw.SwitchRow(title=_("Install updates automatically"), active=bool(load_settings().get("auto_update")))
        auto.connect("notify::active", lambda r, _p: self.set_automatic("auto_update", r.get_active()))
        self._refresh_auto_row()
        group.add(auto)
        return group

    def _refresh_auto_row(self):
        if self._auto_row is None:
            return
        self._auto_row.set_sensitive(self.updates_enabled and state.interval() != "manual")
        self._auto_row.set_subtitle(_("First choose how often to look for updates.") if state.interval() == "manual" else _(
            "Everything that needs no password, for example Flatpaks. For the rest you get a notification. Uses the icon in the "
            "system tray."))

    def set_automatic(self, key, on):
        """Switch "auto_update" or "box_updates". The helper behind the tray icon does the work, so it has to run."""
        data = load_settings()
        if bool(data.get(key)) == on:
            return
        data[key] = on
        save_settings(data)
        if on and not data.get("tray"):
            if self._tray_row:
                self._tray_row.set_active(True)
            self.set_tray_enabled(True)

    def _set_interval(self, value):
        data = load_settings()
        if state.interval(data) != value:
            data["update_interval"] = value
            save_settings(data)
        self._refresh_auto_row()

    def _tray_preferences(self):
        group = Adw.PreferencesGroup(title=_("Background"))
        row = self._tray_row = Adw.SwitchRow(title=_("Show an icon in the system tray"), active=bool(load_settings().get("tray")))
        text = _("A small helper keeps running after you close this window, and starts when you log in. It looks for "
                 "updates, can install them, and opens this window.")
        if not launcher.name_has_owner(launcher.WATCHER):
            text += " " + _("Your desktop doesn’t show tray icons at the moment. On GNOME, install the extension "
                            "“AppIndicator and KStatusNotifierItem Support”.")
        row.set_subtitle(GLib.markup_escape_text(text))
        row.connect("notify::active", lambda r, _p: self.set_tray_enabled(r.get_active()))
        group.add(row)
        return group

    def set_tray_enabled(self, on):
        data = load_settings()
        if bool(data.get("tray")) != on:
            data["tray"] = on
            save_settings(data)
            if not on:  # nothing can run by itself without it
                for row in (self._auto_row, self._box_update_row):
                    if row:
                        row.set_active(False)
                save_settings(dict(load_settings(), auto_update=False, box_updates=False))
            exchange.in_background(lambda: launcher.set_background(on), lambda _res, err: err and exchange.show_problems(
                self, _("Couldn’t change the background service"), "", err))

    def _refresh_updates_row(self):
        """The switch can only be used once the system is known and supported. Also called after each scan."""
        row = self._updates_row
        if row is None:
            return
        supported = self.system is not None and backend.can_update_os()
        if self.system is None:
            text = _("Your system hasn’t been detected yet.")
        elif not supported:
            text = _("Not available: {system} can’t be updated from this app.").format(system=self.system["pretty"])
        else:
            text = _("Check for new versions of your system and programs, and install them here.")
        row.set_subtitle(GLib.markup_escape_text(text))
        row.set_sensitive(supported)
        row.set_active(self.updates_enabled)
        if self._interval_row:
            self._interval_row.set_sensitive(self.updates_enabled)
        self._refresh_auto_row()

    def _build_restart_banner(self):
        self.restart_banner = Adw.Banner(title=_("Restart your computer to finish updating."))
        return self.restart_banner

    def _build_update_buttons(self, box):
        from window import shrinking_button
        self.check_btn = shrinking_button(_("Check for Updates"), "pill")
        self.check_btn.connect("clicked", lambda *_a: self.check_updates(fresh=True))
        self.update_btn = shrinking_button(_("Update All"), "pill", "suggested-action")
        self.update_btn.connect("clicked", lambda *_a: self.confirm_update(
            [u for u in self.updates if self._predicate(u)]))
        self._set_update_buttons(False)
        buttons = Gtk.Box(spacing=12)
        buttons.append(self.check_btn)
        buttons.append(self.update_btn)
        box.append(buttons)

    def _set_update_buttons(self, visible):
        self.check_btn.set_visible(visible)
        self.update_btn.set_visible(visible)

    def _build_update_pages(self):
        page = Adw.StatusPage(title=_("Checking for updates…"), description=_("This can take a minute."))
        page.set_child(Adw.Spinner(width_request=48, height_request=48))
        self.stack.add_named(page, "checking")

    def _update_categories(self):
        if not self.updates_enabled:
            return []
        cats = [("updates", _("All updates"), "cp-update-symbolic", lambda p: p.kind == "update")]
        for m in backend.update_managers():
            if any(u.source == m.id for u in self.updates):
                cats.append((f"updates:{m.id}", m.label, m.icon,
                             lambda p, i=m.id: p.kind == "update" and p.source == i))
        return cats

    def _set_updates_mode(self, on):
        """Switch the buttons and captions of the content area between programs and updates."""
        self._set_update_buttons(on)
        self.stat_count.caption.set_label(_("Updates") if on else _("Programs"))
        self.stat_size.caption.set_label(_("To download") if on else _("Disk space used"))
        self.stat_big.caption.set_label(_("Last checked") if on else _("Biggest"))
        text = _("Update Selected") if on else _("Uninstall Selected")
        self.batch_btn.text.set_label(text)
        self.batch_btn.set_tooltip_text(text)
        (self.batch_btn.add_css_class if on else self.batch_btn.remove_css_class)("suggested-action")
        (self.batch_btn.remove_css_class if on else self.batch_btn.add_css_class)("destructive-action")

    def _updates_blurb(self):
        stale = [m.label for m in backend.update_managers() if m.refresh_cmd]
        if not stale or self.last_fresh:
            return ""
        return _("For {names}, this shows what your system already knows. “Check for Updates” looks for newer "
                 "versions and asks for your password.").format(names=", ".join(stale))

    def _update_updates_view(self, n, total):
        """The updates half of _update_view()."""
        from window import fmt_size
        self.stat_size.value.set_label(fmt_size(total))
        self.stat_big.value.set_label(self._last_checked())
        self.check_btn.set_sensitive(not self._checking and not self._scanning)
        self.update_btn.set_sensitive(not self._checking and not self._scanning and any(
            self._predicate(u) and not u.protected for u in self.updates))
        if self._scanning or self.system is None:
            return
        if self._checking and not self.updates:
            self.stack.set_visible_child_name("checking")
        elif n:
            self.stack.set_visible_child_name("list")
        else:
            failed = ", ".join(self._manager_name(i) for i in self.update_errors)
            if self._words:
                self.empty.set_title(_("No results"))
                self.empty.set_description(_("Try a different search."))
            elif failed:
                self.empty.set_title(_("Couldn’t check for updates"))
                self.empty.set_description(failed)
            elif not self.last_check:
                self.empty.set_title(_("Not checked for updates yet"))
                self.empty.set_description(_("Press “Check for Updates” to look for them."))
            else:
                self.empty.set_title(_("Everything is up to date"))
                self.empty.set_description(_("No updates were found."))
            self.stack.set_visible_child_name("empty")

    def _last_checked(self):
        if not self.last_check:
            return "—"
        when, now = GLib.DateTime.new_from_unix_local(int(self.last_check)), GLib.DateTime.new_now_local()
        return when.format("%H:%M" if when.format("%F") == now.format("%F") else "%x")

    @staticmethod
    def _manager_name(mid):
        return registry.BY_ID[mid].label if mid in registry.BY_ID else _("Updates")

    def set_updates_enabled(self, on):
        if on == self.updates_enabled or (on and (self.system is None or not backend.can_update_os())):
            return
        self.updates_wanted = on
        data = load_settings()
        data["updates"] = on
        save_settings(data)
        if not on and is_updates(self.category):
            self.set_select_mode(False)
            self.category = "apps"
        if self.system is not None:
            self._set_updates(self.updates if on else [])
        self.restart_banner.set_revealed(on and self.restart_needed)
        if self._interval_row:
            self._interval_row.set_sensitive(on)
        self._refresh_auto_row()
        if on:
            self.check_updates()

    # ------------------------------------------------------------ checking
    def check_updates(self, fresh=False):
        """Look for updates in the background. `fresh`: the user asked, so download new package lists first."""
        if not self.updates_enabled or self.system is None or self.updating:
            return  # after a scan / an installation it is called again
        if self._checking:
            self._check_again = bool(self._check_again) or fresh
            return
        self._checking = True
        self._update_view()

        def work():
            refused = {}
            if fresh:
                for step in backend.build_refresh_steps():
                    result = backend.run_step(step)
                    if not result.ok:
                        refused[step.label] = result.output or _("The password prompt may have been cancelled.")
            return backend.check_updates(fresh), refused

        exchange.in_background(work, lambda res, err: self._checked(res, err, fresh))

    def _checked(self, res, err, fresh):
        self._checking = False
        self.last_fresh = self.last_fresh or (fresh and res is not None and not res[1])
        if self._check_again is not None:
            again, self._check_again = self._check_again, None
            self.check_updates(fresh=again)
            return
        from window import Program
        data, refused = res or ({"updates": [], "errors": {"": err}, "restart": self.restart_needed}, {})
        self.update_errors = data["errors"]
        self.last_check = time.time()
        self.restart_needed = self.restart_needed or data["restart"]
        if not self.updates_enabled:  # switched off in the meantime
            return
        self.restart_banner.set_revealed(self.restart_needed)
        # A manager that couldn't be asked keeps what was known about it.
        kept = [u for u in self.updates if u.source in self.update_errors or "" in self.update_errors]
        self._set_updates(kept + [Program(d) for d in data["updates"]])
        self._store_updates()
        problems = {self._manager_name(i): text for i, text in self.update_errors.items()}
        problems.update({name: text for name, text in refused.items() if name not in problems})
        if problems and fresh:
            exchange.show_problems(self, _("Couldn’t check for updates"), ", ".join(problems),
                                   "\n\n".join(f"{name}: {text}" for name, text in problems.items()))
        elif problems:
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Couldn’t check {name} for updates").format(
                name=", ".join(problems))))

    def _set_updates(self, updates):
        """Replace the known updates and show them. Programs stay untouched."""
        for u in self.updates:
            if u.selected:
                u.selected = False
        self.updates = updates
        self._link_updates()
        first = len(self.programs)
        self.categories = self._all_categories()
        self._quiet = True
        try:
            self.store.splice(first, self.store.get_n_items() - first, self.updates)
            self._rebuild_sidebar()
        finally:
            self._quiet = False
        self._update_view()

    def _link_updates(self):
        """Connect self.updates with the window and with the installed programs. Safe to call repeatedly."""
        current = set(self.updates)
        self._selected_handlers = [h for h in self._selected_handlers if h[0].kind != "update" or h[0] in current]
        known = {p for p, _handler in self._selected_handlers}
        self._selected_handlers += [(u, u.connect("notify::selected", self._on_program_selected))
                                    for u in self.updates if u not in known]
        installed = {}
        for p in self.programs:
            if p.kind != "unused":
                for name in (p.extra.get("package"), p.pkg):
                    if name:
                        installed[(p.source, p.extra.get("installation"), name)] = p
        done = set()
        for u in self.updates:
            scope = u.extra.get("installation")
            p = installed.get((u.source, scope, u.pkg)) or installed.get((u.source, scope, u.extra.get("package")))
            if p:
                u.link(p)
            if p and u.version and p.version == u.version and u.source != "flatpak":
                done.add(u)  # installed with another tool since the last check (a Flatpak may keep its version)
        if done:
            self.updates = [u for u in self.updates if u not in done]

    # ---------------------------------------------------------- installing
    def _on_batch(self, *_a):
        if is_updates(self.category):
            self.confirm_update([u for u in self.updates if u.selected])
        else:
            self.confirm_uninstall([p for p in self.programs if p.selected])

    def confirm_update(self, items):
        from window import fmt_size
        chosen = len(items)
        items = backend.complete_selection([i for i in items if not i.protected], self.updates)
        if not items:
            return
        n = len(items)
        dlg = Adw.AlertDialog(heading=_("Update {name}?").format(name=items[0].name) if n == 1
                              else _("Install {n} updates?").format(n=n))
        notes = []
        size = sum(i.size for i in items)
        if size:
            notes.append(_("{size} to download.").format(size=fmt_size(size)))
        for m in (registry.BY_ID[s] for s in dict.fromkeys(i.source for i in items)):
            if n > chosen and not m.can_pick(backend.SYSTEM):
                notes.append(_("{name} can only update everything together, so all of its updates are included.").format(
                    name=m.label))
            if m.update_note:
                notes.append(_(m.update_note))
        if backend.needs_root(items):
            notes.append(_("You’ll be asked for your password."))
        notes.append(_("Don’t turn off the computer until it is finished."))
        dlg.set_body("\n".join(notes))
        if n > 1:
            text = Gtk.Label(label="\n".join(f"•  {i.name}  ({i.chip[1]})" for i in items), xalign=0, margin_top=8,
                             margin_bottom=8, margin_start=12, margin_end=12, wrap=True)
            scroll = Gtk.ScrolledWindow(child=text, max_content_height=200, propagate_natural_height=True)
            scroll.add_css_class("card")
            dlg.set_extra_child(scroll)
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("update", _("Update"))
        dlg.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("update")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: self.start_update(items) if r == "update" else None)
        dlg.present(self)

    def start_update(self, items):
        if not self.updating:
            self.run_steps(backend.build_update_steps(items, self.updates), _("Updating {label}…"), self._finish_update)

    def run_steps(self, steps, doing, then):
        """Run commands with a progress dialog, then then(results, error text). `doing`: text with {label}.
        Returns False if that isn't possible now; the user has been told."""
        lock = self.begin_work()
        if lock is None:
            return False
        app = self.get_application()
        cookie = app.inhibit(self, Gtk.ApplicationInhibitFlags.SUSPEND | Gtk.ApplicationInhibitFlags.LOGOUT,
                             _("Installing programs"))

        dlg = Adw.Dialog(can_close=False, content_width=620)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=32, margin_bottom=24,
                      margin_start=24, margin_end=24)
        box.append(Adw.Spinner(width_request=40, height_request=40))
        title = Gtk.Label(label=_("Starting…"), wrap=True, justify=Gtk.Justification.CENTER)
        title.add_css_class("title-4")
        box.append(title)
        status = Gtk.Label(ellipsize=3, max_width_chars=60)
        status.add_css_class("dim-label")
        box.append(status)
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
        scroll = Gtk.ScrolledWindow(child=view, min_content_height=220)
        scroll.add_css_class("card")
        box.append(Gtk.Expander(label=_("Show details"), child=scroll))
        dlg.set_child(box)
        dlg.present(self)

        lines = deque()  # written by the worker, shown a few times per second: package managers print a lot
        buffer = view.get_buffer()

        def show_output():
            new = [lines.popleft() for _i in range(len(lines))]
            if new:
                status.set_label(new[-1].strip())
                buffer.insert(buffer.get_end_iter(), "\n".join(new) + "\n")
                bar = scroll.get_vadjustment()
                bar.set_value(bar.get_upper())
            return GLib.SOURCE_CONTINUE

        timer = GLib.timeout_add(250, show_output)

        def work():
            results = []
            for number, step in enumerate(steps, 1):
                text = doing.format(label=step.label)
                GLib.idle_add(title.set_label, text if len(steps) == 1 else f"{text}  ({number}/{len(steps)})")
                results.append(backend.run_step(step, on_line=lines.append))
            return results

        def finished(results, err):
            GLib.source_remove(timer)
            if cookie:
                app.uninhibit(cookie)
            self.end_work(lock)
            dlg.force_close()
            then(results or [], err)

        exchange.in_background(work, finished)
        return True

    def _finish_update(self, results, err):
        done = sum(len(r.done) for r in results)
        failed = [r for r in results if not r.ok]
        if any(backend.needs_restart(r) for r in results):
            self.restart_needed = True
            self.restart_banner.set_revealed(True)
        if done:
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=ngettext("Installed {n} update", "Installed {n} updates",
                                                           done).format(n=done)))
        if failed or err:
            body = ", ".join(r.step.label for r in failed)
            if backend.can_repair() and any(r.step.items and r.step.items[0].source == "rpm" for r in failed):
                body += "\n" + _("The section “Repair updates” has tools that can fix this.")
            exchange.show_problems(
                self, _("Some updates couldn’t be installed"), body,
                err or "\n\n".join(r.output or _("The command failed without output "
                                                "(the password prompt may have been cancelled).") for r in failed))
        gone = {i.key for r in results for i in r.done}
        self._set_updates([u for u in self.updates if u.key not in gone])
        self._store_updates()
        self.load()  # new versions

    def warn_updating(self):
        self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Please wait until the installation is finished.")))

    def _on_close_request(self, *_a):
        if self.updating:
            self.warn_updating()
        return self.updating
