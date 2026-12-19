# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The optional "Distrobox" section: other Linux distributions in containers, called "boxes" here."""
import time

from gi.repository import Adw, Gio, GLib, Gtk

import backend
import boxes
import exchange
from i18n import _, load_settings, save_settings

CATEGORY = "boxes"


def is_boxes(category):
    return category == CATEGORY


def short_path(path):
    return path.replace(GLib.get_home_dir(), "~", 1)


def flat_button(icon, text, clicked):
    button = Gtk.Button(icon_name=icon, tooltip_text=text, valign=Gtk.Align.CENTER)
    button.add_css_class("flat")
    button.connect("clicked", lambda *_a: clicked())
    return button


class BoxesMixin:
    """Part of ControlPanelWindow."""

    def _init_boxes(self):
        self.boxes_enabled = bool(load_settings().get("boxes", False))
        self.boxes_info = None   # what boxes.load() returned
        self._boxes_error = ""
        self._boxes_loading = self._boxes_again = False
        self._boxes_time = 0     # when they were read
        self._box_update_row = None
        self._boxes_count = None  # the number in the sidebar
        self._distros_loading = False
        self._distros_changed = None  # called with new distributions, while the "New Box" dialog is open
        self.connect("notify::is-active", lambda *_a: self._boxes_focus())

    def _box_categories(self):
        return [(CATEGORY, _("Boxes"), "utilities-terminal-symbolic", lambda p: False)] if self.boxes_enabled else []

    # --------------------------------------------------------- preferences
    def _boxes_preferences(self):
        group = Adw.PreferencesGroup(title="Distrobox")
        row = Adw.SwitchRow(title=_("Show the Distrobox section"), active=self.boxes_enabled, subtitle=_(
            "Use other Linux distributions inside yours, each in its own box. Distrobox is included in this app."))
        row.connect("notify::active", lambda r, _p: self.set_boxes_enabled(r.get_active()))
        group.add(row)
        auto = self._box_update_row = Adw.SwitchRow(
            title=_("Update boxes automatically"), active=bool(load_settings().get("box_updates")), sensitive=self.boxes_enabled,
            subtitle=_("As often as updates are looked for, otherwise once a week. Uses the icon in the system tray."))
        auto.connect("notify::active", lambda r, _p: self.set_automatic("box_updates", r.get_active()))
        group.add(auto)
        return group

    def set_boxes_enabled(self, on):
        if on == self.boxes_enabled:
            return
        self.boxes_enabled = on
        save_settings(dict(load_settings(), boxes=on))
        if self._box_update_row:
            self._box_update_row.set_sensitive(on)
        if not on and is_boxes(self.category):
            self.category = "apps"
        self._refresh_categories()

    # ---------------------------------------------------------------- page
    def _build_boxes_page(self):
        from window import shrinking_button
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=8, margin_bottom=24, margin_start=12,
                       margin_end=12)
        head = Gtk.Box(spacing=12)
        title = Gtk.Label(label="Distrobox", xalign=0, hexpand=True)
        title.add_css_class("hero-title")
        head.append(title)
        self.boxes_update_btn = shrinking_button(_("Update All"), "pill")
        self.boxes_update_btn.connect("clicked", lambda *_a: self.update_boxes(self.boxes_info["boxes"]))
        self.boxes_new_btn = shrinking_button(_("New Box…"), "pill", "suggested-action")
        self.boxes_new_btn.connect("clicked", lambda *_a: self.new_box())
        head.append(self.boxes_update_btn)
        head.append(self.boxes_new_btn)
        page.append(head)
        blurb = Gtk.Label(label=_("Each box is another Linux distribution inside yours. You can install programs in it without "
                                  "changing your system."), xalign=0, wrap=True)
        blurb.add_css_class("hero-sub")
        page.append(blurb)
        self.boxes_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        self.boxes_list.add_css_class("boxed-list")
        self.boxes_list.connect("row-activated", lambda _l, row: self.show_box(row.box))
        self.boxes_empty = Adw.StatusPage(vexpand=True)
        self.boxes_stack = Gtk.Stack(vexpand=True, vhomogeneous=False)
        self.boxes_stack.add_named(Adw.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER), "loading")
        self.boxes_stack.add_named(self.boxes_list, "list")
        self.boxes_stack.add_named(self.boxes_empty, "empty")
        page.append(self.boxes_stack)
        self.stack.add_named(Gtk.ScrolledWindow(child=Adw.Clamp(child=page, maximum_size=940, tightening_threshold=700),
                                                hscrollbar_policy=Gtk.PolicyType.NEVER), CATEGORY)

    def _update_boxes_view(self):
        """The Distrobox half of _update_view()."""
        if self.system is None:
            return  # keep showing the spinner (or the error)
        self.stack.set_visible_child_name(CATEGORY)
        if self.boxes_info is None and not self._boxes_error:
            self.load_boxes()
        self._look_for_distros()
        self._fill_boxes()

    def _boxes_focus(self):
        """A box may have been started or stopped in a terminal meanwhile."""
        if (self.is_active() and is_boxes(self.category) and self.boxes_enabled and not self.updating
                and time.monotonic() - self._boxes_time > 5):
            self.load_boxes()

    def reload_boxes(self):
        self.load_boxes()
        self._look_for_distros(force=True)

    def _look_for_distros(self, force=False):
        """New versions appear by themselves. Without a connection, the list stays as it was."""
        if self._distros_loading or not (force or boxes.distros_due()):
            return
        self._distros_loading = True

        def done(_res, err):
            self._distros_loading = False
            if not err and self._distros_changed:
                self._distros_changed()

        exchange.in_background(boxes.look_for_distros, done)

    def _count_boxes(self):
        if self._boxes_count:
            found = self.boxes_info["boxes"] if self.boxes_info else []
            self._boxes_count.set_label(str(len(found)))
            self._boxes_count.set_visible(self.boxes_info is not None)

    def load_boxes(self):
        if self._boxes_loading:
            self._boxes_again = True
            return
        self._boxes_loading = True
        exchange.in_background(boxes.load, self._boxes_loaded)

    def _boxes_loaded(self, info, err):
        self._boxes_loading = False
        self._boxes_time = time.monotonic()
        if self._boxes_again:
            self._boxes_again = False
            self.load_boxes()
            return
        self.boxes_info, self._boxes_error = info, err or ""
        self._count_boxes()
        self._fill_boxes()

    def _fill_boxes(self):
        info = self.boxes_info
        usable = bool(info and info["engine"] and info["distrobox"])
        self.boxes_new_btn.set_visible(usable)
        self.boxes_update_btn.set_visible(usable and bool(info["boxes"]))
        if usable and info["boxes"]:
            self.boxes_list.remove_all()
            for box in info["boxes"]:
                self.boxes_list.append(self._box_row(box))
            self.boxes_stack.set_visible_child_name("list")
            return
        button = None
        if self._boxes_error:
            icon, title, text = "dialog-error-symbolic", _("Couldn’t read the boxes"), self._boxes_error[-600:]
            button = (_("Try Again"), self._retry_boxes)
        elif info is None:
            self.boxes_stack.set_visible_child_name("loading")
            return
        elif not info["engine"]:
            icon, title = "cp-package-symbolic", _("Podman is missing")
            text = _("Boxes are run by Podman, which has to be installed on your system.")
            if boxes.engine_step():
                button = (_("Install Podman"), self._install_engine)
        elif not info["distrobox"]:
            icon, title = "cp-package-symbolic", _("Distrobox is missing")
            text = _("It is only included in the Flatpak of this app.")
        else:
            icon, title = "utilities-terminal-symbolic", _("No boxes yet")
            text = _("Choose a distribution to make your first one.")
            button = (_("New Box…"), self.new_box)
        self.boxes_empty.set_icon_name(icon)
        self.boxes_empty.set_title(title)
        self.boxes_empty.set_description(GLib.markup_escape_text(text))
        child = None
        if button:
            child = Gtk.Button(label=button[0], halign=Gtk.Align.CENTER)
            child.add_css_class("pill")
            child.add_css_class("suggested-action")
            child.connect("clicked", lambda *_a: button[1]())
        self.boxes_empty.set_child(child)
        self.boxes_stack.set_visible_child_name("empty")

    def _retry_boxes(self):
        self._boxes_error = ""
        self.load_boxes()
        self._fill_boxes()

    def _box_row(self, box):
        from window import fmt_size
        system, colour = box.system
        parts = [system, _("Running") if box.running else _("Stopped"), fmt_size(box.size + box.home_size)]
        row = Adw.ActionRow(title=GLib.markup_escape_text(box.name), activatable=True,
                            subtitle=GLib.markup_escape_text("  ·  ".join(parts)))
        row.box = box
        tile = Gtk.Image(icon_name="utilities-terminal-symbolic", pixel_size=20, valign=Gtk.Align.CENTER, margin_top=8, margin_bottom=8)
        tile.add_css_class("info-tile")
        tile.add_css_class(f"tile-{colour}")
        row.add_prefix(tile)
        row.add_suffix(flat_button("utilities-terminal-symbolic", _("Open Terminal"), lambda: self.open_box_terminal(box)))
        row.add_suffix(flat_button("folder-open-symbolic", _("Open Folder"), lambda: backend.open_path(box.home)))
        menu = Gio.Menu()
        group = Gio.SimpleActionGroup()

        def add(section, name, label, run, enabled=True):
            action = Gio.SimpleAction.new(name, None)
            action.set_enabled(enabled)
            action.connect("activate", lambda *_a: run())
            group.add_action(action)
            section.append(label, f"box.{name}")

        first, second = Gio.Menu(), Gio.Menu()
        add(first, "update", _("Update"), lambda: self.update_boxes([box]))
        add(first, "stop", _("Stop"), lambda: self.stop_box(box), box.running)
        add(second, "data", _("Delete Data…"), lambda: self.confirm_box_data(box), box.deletable)
        add(second, "remove", _("Uninstall…"), lambda: self.confirm_remove_box(box))
        menu.append_section(None, first)
        menu.append_section(None, second)
        row.insert_action_group("box", group)
        more = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu, valign=Gtk.Align.CENTER, tooltip_text=_("More"))
        more.add_css_class("flat")
        row.add_suffix(more)
        return row

    # ------------------------------------------------------------- one box
    def show_box(self, box):
        from window import fmt_size
        dlg = Adw.Dialog(content_width=440, content_height=640, title=box.name)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=24, margin_start=18,
                       margin_end=18)
        name = Gtk.Label(label=box.name, wrap=True, justify=Gtk.Justification.CENTER)
        name.add_css_class("title-1")
        page.append(name)
        group = Adw.PreferencesGroup()

        def prop(title, text, button=None, into=group):
            row = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(text or "—"), subtitle_selectable=True)
            row.add_css_class("property")
            if button:
                row.add_suffix(button)
            into.add(row)

        prop(_("Image"), box.image)
        prop(_("Status"), _("Running") if box.running else _("Stopped"))
        prop(_("Installed"), box.created)
        prop(_("Size of the system"), fmt_size(box.size))
        page.append(group)
        home = Adw.PreferencesGroup(title=_("Home folder"), description=_(
            "Only this box uses it, and the box can’t see your own files.") if box.isolated and self.boxes_info.get("apart", True) else _(
            "Only this box uses it. Your own files are still reachable from inside.") if box.own_home else _(
            "This box uses your own home folder, so its data can’t be deleted separately."))
        prop(_("Folder"), short_path(box.home), flat_button("folder-open-symbolic", _("Open in file manager"),
                                                            lambda: backend.open_path(box.home)), home)
        if box.own_home:
            prop(_("Size"), fmt_size(box.home_size), None, home)
        page.append(home)
        command = boxes.terminal_command(self.boxes_info, box.name)
        run = Adw.PreferencesGroup(title=_("Run from a terminal"))
        prop(_("Command"), command, flat_button("edit-copy-symbolic", _("Copy"), lambda: (
            self.get_clipboard().set(command), self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Copied"))))), run)
        page.append(run)

        def action(text, css, act, enabled=True):
            button = Gtk.Button(label=text, halign=Gtk.Align.CENTER, sensitive=enabled)
            for c in ("pill", *css):
                button.add_css_class(c)
            button.connect("clicked", lambda *_a: (dlg.close(), act()))
            page.append(button)

        action(_("Open Terminal"), ["suggested-action"], lambda: self.open_box_terminal(box))
        action(_("Update"), [], lambda: self.update_boxes([box]))
        if box.own_home:
            action(_("Delete Data…"), [], lambda: self.confirm_box_data(box), box.deletable)
        action(_("Uninstall…"), ["destructive-action"], lambda: self.confirm_remove_box(box))
        view.set_content(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER))
        dlg.set_child(view)
        dlg.present(self)

    def open_box_terminal(self, box):
        self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Opening a terminal…"), timeout=2))

        def done(answer, err):
            terminal, problem = answer or (None, err)
            if not terminal:
                command = boxes.terminal_command(self.boxes_info, box.name)
                exchange.show_problems(self, _("Couldn’t open a terminal"), _(
                    "No terminal program could be started. You can open one yourself and type:") + "\n" + command, err or problem)

        info, hint = self.boxes_info, _("The box didn’t start. Press Enter to close this window.")
        exchange.in_background(lambda: boxes.open_terminal(info, box.name, hint), done)

    # ------------------------------------------------------------- actions
    def _box_steps(self, steps, doing, failed_title, ok_text, then=None):
        def finished(results, err):
            failed = [r for r in results if not r.ok]
            if failed or err:
                exchange.show_problems(self, failed_title, ", ".join(r.step.label for r in failed),
                                       err or "\n\n".join(r.output for r in failed))
            else:
                self.toasts.add_toast(Adw.Toast(use_markup=False, title=ok_text))
            if then and not err:
                then(not failed)
            self.load_boxes()

        if not self.updating:
            self.run_steps(steps, doing, finished)

    def update_boxes(self, chosen):
        if not chosen:
            return
        self._box_steps(boxes.update_steps(self.boxes_info, chosen), _("Updating {label}…"), _("Some boxes couldn’t be updated"),
                        _("Finished without problems"))

    def stop_box(self, box):
        self._box_steps([boxes.stop_step(self.boxes_info, box)], _("Stopping {label}…"), _("The box couldn’t be stopped"),
                        _("{name} was stopped").format(name=box.name))

    def _install_engine(self):
        self._box_steps([boxes.engine_step()], _("Installing {label}…"), _("Podman couldn’t be installed"),
                        _("Finished without problems"), lambda _ok: self.load())

    def _confirm_box(self, heading, body, verb, act, child=None):
        dlg = Adw.AlertDialog(heading=heading, body=body)
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("go", verb)
        dlg.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        if child:
            dlg.set_extra_child(child)
        dlg.connect("response", lambda _d, r: act() if r == "go" else None)
        dlg.present(self)

    def confirm_box_data(self, box):
        from window import fmt_size
        text = "\n\n".join([
            _("Everything in this folder is deleted: the settings, logins and files of the box. The box and the programs installed "
              "in it stay. This can’t be undone."), f"{short_path(box.home)}  ({fmt_size(box.home_size)})"]
            + ([_("The box is stopped first.")] if box.running else []))
        self._confirm_box(_("Delete the data of {name}?").format(name=box.name), text, _("Delete Data"),
                          lambda: self._delete_box_data(box))

    def _delete_box_data(self, box):
        lock = self.begin_work()
        if lock is None:
            return
        busy, _label = exchange.busy_dialog(self, _("Deleting leftover data…"))

        def done(_res, err):
            self.end_work(lock)
            busy.force_close()
            if err:
                exchange.show_problems(self, _("The data couldn’t be deleted"), box.name, err)
            else:
                self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("The data of {name} was deleted").format(name=box.name)))
            self.load_boxes()

        exchange.in_background(lambda: boxes.delete_data(box), done)

    def confirm_remove_box(self, box):
        from window import fmt_size
        group = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        group.add_css_class("boxed-list")
        data = Adw.SwitchRow(title=_("Also delete its home folder"), subtitle=GLib.markup_escape_text(
            f"{short_path(box.home)}  ({fmt_size(box.home_size)})"))
        if box.deletable:
            group.append(data)
        image = Adw.SwitchRow(title=_("Also delete the downloaded image"), active=True, subtitle=_(
            "It is only needed to make the same box again. It stays if another box uses it."))
        group.append(image)
        body = _("The box and every program installed in it are deleted. This can’t be undone.")
        if not box.own_home:
            body += " " + _("Your home folder is not touched.")

        def remove():
            wipe = box.deletable and data.get_active()
            self._box_steps([boxes.remove_step(self.boxes_info, box, image.get_active())], _("Removing {label}…"),
                            _("The box couldn’t be uninstalled"), _("{name} was uninstalled").format(name=box.name),
                            lambda ok: (ok and wipe and self._delete_box_data(box),
                                        "distrobox" in backend.AVAILABLE and self.load()))

        self._confirm_box(_("Uninstall {name}?").format(name=box.name), body, _("Uninstall"), remove, group)

    # ------------------------------------------------------------- new box
    def new_box(self):
        info = self.boxes_info
        dlg = Adw.Dialog(title=_("New Box"), content_width=480, content_height=560)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.connect("clicked", lambda *_a: dlg.close())
        create = Gtk.Button(label=_("Create"))
        create.add_css_class("suggested-action")
        header.pack_start(cancel)
        header.pack_end(create)
        view.add_top_bar(header)
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(description=_(
            "The distribution is downloaded and set up, which can take several minutes and needs 1 to 4 GB of disk space."))
        found = []  # what the two lists show: [boxes.Distro]
        system = Adw.ComboRow(title=_("Distribution"))
        version = Adw.ComboRow(title=_("Version"))
        address = Adw.EntryRow(title=_("Address of the image"), visible=False)
        name = Adw.EntryRow(title=_("Name"))
        for row in (system, version, address, name):
            group.add(row)
        problem = Gtk.Label(xalign=0, wrap=True, visible=False, margin_top=6)
        problem.add_css_class("error")
        group.add(problem)
        page.add(group)
        options = Adw.PreferencesGroup()
        home = Adw.SwitchRow(title=_("Keep it apart from your files"), active=True)
        options.add(home)
        nvidia = Adw.SwitchRow(title=_("Use the NVIDIA driver of this computer"), active=bool(info["nvidia"]),
                               subtitle=_("For games and other programs that need the graphics card"))
        if info["nvidia"]:
            options.add(nvidia)
        page.add(options)
        view.set_content(page)
        dlg.set_child(view)
        typed = [False]   # the user chose a name, so don't suggest another
        writing = [False]
        filling = [False]

        def distro():
            n = system.get_selected()
            return found[n] if n < len(found) else None

        def image():
            if not distro():
                return address.get_text().strip()
            n = version.get_selected()
            return distro().versions[n if n < len(distro().versions) else 0][1]

        def fill(*_a):
            """Show what is known now, and keep what was chosen."""
            old, old_image, other = distro(), image(), bool(found) and distro() is None
            filling[0] = True
            found[:] = boxes.distros()
            system.set_model(Gtk.StringList.new([d.title for d in found] + [_("Another image…")]))
            system.set_selected(len(found) if other else next((n for n, d in enumerate(found) if old and d.id == old.id), 0))
            filling[0] = False
            fill_versions(None if other else old_image)

        def fill_versions(keep=None):
            versions = distro().versions if distro() else []
            filling[0] = True
            version.set_model(Gtk.StringList.new([v for v, _image in versions]))
            version.set_selected(next((n for n, v in enumerate(versions) if v[1] == keep), 0))
            version.set_visible(len(versions) > 1)
            filling[0] = False
            chosen()

        def check(*_a):
            wrong = boxes.check_name(name.get_text(), info["boxes"])
            valid = boxes.is_image(image())
            problem.set_label(_(wrong) if wrong else "")
            problem.set_visible(bool(wrong))
            create.set_sensitive(valid and not wrong)
            if not home.get_active():
                text = _("Off: programs in the box share the settings in your own home folder")
            elif info.get("apart", True):
                text = _("It gets its own home folder, {folder}, and can’t see yours. Its programs can still be in your menu.")
            else:
                text = _("It gets its own home folder, {folder}. On this system Distrobox still shows your own files inside the box.")
            home.set_subtitle(GLib.markup_escape_text(text.format(folder=short_path(boxes.home_for(name.get_text() or "…")))))

        def chosen(*_a):
            if filling[0]:
                return
            address.set_visible(distro() is None)
            if not typed[0]:
                writing[0] = True
                name.set_text(boxes.suggest_name(image(), info["boxes"]))
                writing[0] = False
            check()

        def renamed(*_a):
            if not writing[0]:
                typed[0] = bool(name.get_text())
            check()

        def go(*_a):
            if not create.get_sensitive():
                return
            new = name.get_text()
            step = boxes.create_step(info, new, image(), boxes.home_for(new) if home.get_active() else "",
                                     bool(info["nvidia"]) and nvidia.get_active(), isolated=home.get_active())
            dlg.close()
            self._box_steps([step], _("Creating {label}…"), _("The box couldn’t be created"),
                            _("{name} is ready").format(name=new))

        system.connect("notify::selected", lambda *_a: None if filling[0] else fill_versions())
        version.connect("notify::selected", chosen)
        address.connect("changed", chosen)
        name.connect("changed", renamed)
        name.connect("entry-activated", go)
        home.connect("notify::active", check)
        create.connect("clicked", go)
        fill()
        self._distros_changed = fill
        dlg.connect("closed", lambda *_a: setattr(self, "_distros_changed", None))
        self._look_for_distros()
        dlg.present(self)
