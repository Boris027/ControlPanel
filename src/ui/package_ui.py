"""Opening package files (.rpm, .deb, .flatpak, .AppImage…): what is in them, what they need, and installing them."""
import os

from gi.repository import Adw, Gio, GLib, Gtk

import backend
import exchange
from i18n import N_, _, load_settings, ngettext, save_settings
from pm import formats, registry
from pm.base import diagnose

# Why a file can't be installed: see base.file_info() and package.py.
ERRORS = {
    "damaged": N_("This file is damaged or incomplete. Download it again."),
    "unreadable": N_("The file can’t be opened. It may have been moved or deleted, or you may not be allowed to read it."),
    "unknown": N_("This isn’t a package that can be installed."),
    "name": N_("The name of this file doesn’t fit its contents. Rename it so that it ends in “{ending}”, then open it again."),
    "android": N_("This is an app for Android. It can’t be installed on this system."),
    "source": N_("This package only contains the source code of a program. Look for the one without “src” in its name."),
    "foreign": N_("This package is made for {systems}. Installing it on {system} could damage your system, so look for a version "
                  "of the program that is made for yours."),
    "no_tool": N_("{name} isn’t installed on your system, and it is needed to install this file."),
    "arch": N_("This package is made for another type of processor ({arch}). Look for a version for yours."),
    "missing": N_("It needs other packages that none of your package sources have."),
    "conflict": N_("It doesn’t go together with something that is installed on your system."),
    "failed": N_("Your package manager can’t install this file."),
}
# What happens to other packages, in the order in which it is shown.
CHANGES = (("missing", N_("Missing dependencies")), ("remove", N_("Will be removed")), ("install", N_("Will be installed too")),
           ("upgrade", N_("Will be updated too")), ("downgrade", N_("Will be replaced by an older version")))
BUTTONS = {"new": N_("Install"), "newer": N_("Update"), "same": N_("Reinstall"), "older": N_("Install Older Version"),
           "other": N_("Replace")}
# These don't tell what else a file needs.
SILENT = {"snap", "slackware", "flatpakref", "flatpakrepo"}


def error_text(error, data):
    fmt = formats.BY_ID.get(data.get("format"))
    return _(ERRORS.get(error, ERRORS["failed"])).format(
        ending=fmt.endings[0] if fmt else "", systems=fmt.home if fmt else "", name=_(fmt.label) if fmt else "",
        system=backend.SYSTEM.get("pretty", "Linux"), arch=data["info"]["arch"] or "?")


def failure_text(output, data):
    """Explain the output of an installation that failed."""
    if "Request dismissed" in output or "Not authorized" in output:
        return _("The password wasn’t entered, so nothing was changed.")
    error, needs = diagnose(output)
    if error == "failed":
        return ""
    return "\n".join([error_text(error, data), *(f"•  {n['name']}" for n in needs[:15])])


class PackageMixin:
    """Part of ControlPanelWindow."""

    def _init_packages(self):
        self._waiting_files = []  # several files can be opened at once: one dialog after the other
        self._package_dialog = None

    def choose_package(self):
        every = Gtk.FileFilter(name=_("Packages"))
        for ending in formats.ENDINGS:
            every.add_suffix(ending[1:])
        anything = Gtk.FileFilter(name=_("All files"))
        anything.add_pattern("*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(every)
        filters.append(anything)

        def chosen(dialog, res):
            try:
                self.open_packages([dialog.open_finish(res)])
            except GLib.Error:
                pass  # cancelled

        Gtk.FileDialog(title=_("Open Package File"), filters=filters).open(self, None, chosen)

    def open_packages(self, files):
        self._waiting_files += [f.get_path() or "" for f in files]
        self._next_package()

    def _next_package(self):
        if self._package_dialog is not None or not self._waiting_files:
            return
        if self.updating:
            self._waiting_files.clear()
            self.warn_updating()
            return
        path = self._waiting_files.pop(0)
        dlg = self._package_dialog = Adw.Dialog(title=_("Install Package"), content_width=480, content_height=640)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        wait = Adw.StatusPage(title=_("Reading the package…"), description=GLib.markup_escape_text(os.path.basename(path)))
        wait.set_child(Adw.Spinner(width_request=48, height_request=48))
        view.set_content(wait)
        dlg.set_child(view)

        def closed(_dlg):
            self._package_dialog = None
            GLib.idle_add(lambda: self._next_package() and False)

        dlg.connect("closed", closed)
        dlg.present(self)

        def read(data, err):
            if self._package_dialog is not dlg:
                return  # closed in the meantime
            if err:
                data = {"path": path, "format": None, "manager": None,
                        "info": dict(name=os.path.basename(path), title=os.path.basename(path), error="failed", detail=err, arch="")}
            self._show_package(dlg, view, data)

        exchange.in_background(lambda: backend.inspect_file(path), read)

    # ------------------------------------------------------------- the dialog
    def _show_package(self, dlg, view, data):
        from window import Program, fmt_size
        info = data["info"]
        get = info.get
        fmt = formats.BY_ID.get(data["format"])
        item = Program({"key": "file:" + data["path"], "source": data["manager"] or "", "pkg": info["name"], "name": info["title"],
                        "icon": get("icon"), "kind": "available", "extra": {"package": info["name"]}})
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=24, margin_start=18,
                       margin_end=18)
        image = Gtk.Image(pixel_size=72, halign=Gtk.Align.CENTER)
        if item.texture:
            image.set_from_paintable(item.texture)
        else:
            image.set_from_icon_name("cp-package-symbolic")
        page.append(image)
        for text, css in ((info["title"], "title-1"), (get("summary"), "dim-label")):
            if text:
                label = Gtk.Label(label=text, wrap=True, wrap_mode=2, justify=Gtk.Justification.CENTER)
                label.add_css_class(css)
                page.append(label)

        if info["error"]:
            box = Gtk.Box(spacing=12, margin_top=12)
            box.add_css_class("card")
            box.add_css_class("package-error")
            box.append(Gtk.Image(icon_name="dialog-error-symbolic", valign=Gtk.Align.START))
            box.append(Gtk.Label(label=error_text(info["error"], data), wrap=True, xalign=0, hexpand=True))
            page.append(box)
        self._package_changes(page, data)

        notes = []
        if not info["error"]:
            if get("signed") is False:
                notes.append(_("This file isn’t signed, so nobody can tell who made it. Only install it if you trust the place you "
                               "got it from."))
            else:
                notes.append(_("Only install files from places you trust."))
            if fmt.id == "appimage" and not info["facts"].get("here"):
                notes.append(_("The file is moved to the folder “Applications” in your home folder and added to your menu."))
            if fmt.id == "slackware":
                notes.append(_(registry.BY_ID["slackware"].get_note))
            if data["manager"] == "rpm-ostree":
                notes.append(_(registry.BY_ID["rpm-ostree"].get_note))
        group = Adw.PreferencesGroup(margin_top=12, description="\n".join(map(GLib.markup_escape_text, notes)) or None)
        have = get("installed")
        state = {"new": "", "newer": _("{version} (older than this file)"), "same": _("{version} (the same version)"),
                 "older": _("{version} (newer than this file)"), "other": "{version}"}[get("relation", "new")].format(version=have)
        repo = get("facts", {}).get("repo")
        for title, value in ((_("File"), os.path.basename(data["path"])), (_("Type"), _(fmt.label) if fmt else ""),
                             (_("Version"), get("version")), (_("Installed now"), state if have else ""), (_("Package"), info["name"]),
                             (_("Size"), fmt_size(info["size"]) if get("size") else ""), (_("Publisher"), get("publisher")),
                             (_("License"), get("license"))):
            if value and value != info["title"]:
                row = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(value), subtitle_selectable=True, subtitle_lines=3)
                row.add_css_class("property")
                group.add(row)
        page.append(group)
        if get("detail"):
            text = Gtk.Label(label=info["detail"].strip()[-4000:], wrap=True, wrap_mode=2, xalign=0, selectable=True, margin_top=8)
            text.add_css_class("monospace")
            page.append(Gtk.Expander(label=_("Show details"), child=text, margin_top=12))

        bar = Gtk.Box(halign=Gtk.Align.CENTER, spacing=12, margin_top=12, margin_bottom=12)
        if not info["error"]:
            done = repo and info["relation"] == "same"
            button = Gtk.Button(sensitive=not done, label=_("Already added") if done else _("Add Source") if repo
                                else _(BUTTONS[info["relation"]]))
            button.add_css_class("suggested-action")
            button.connect("clicked", lambda *_a: self._install_package(dlg, data, item))
        elif info["error"] in ("foreign", "arch", "missing", "conflict", "source", "no_tool") and self._can_search_for():
            button = Gtk.Button(label=_("Search for {name}").format(name=formats.program_name(data["path"])))
            button.connect("clicked", lambda *_a: (dlg.close(), self._search_for(formats.program_name(data["path"]))))
        else:
            button = Gtk.Button(label=_("Close"))
            button.connect("clicked", lambda *_a: dlg.close())
        button.add_css_class("pill")
        bar.append(button)
        view.add_bottom_bar(bar)
        view.set_content(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER))

    @staticmethod
    def _package_changes(page, data):
        """The lists of what it needs and of what else would change."""
        from window import fmt_size
        info = data["info"]
        needs = info.get("needs", [])
        for status, title in CHANGES:
            group_needs = [n for n in needs if n["status"] == status]
            if not group_needs:
                continue
            size = sum(n["size"] for n in group_needs)
            group = Adw.PreferencesGroup(title=f"{_(title)} ({len(group_needs)})", margin_top=12)
            if size and status == "install":
                group.set_description(fmt_size(size))
            box = Adw.ExpanderRow(title=GLib.markup_escape_text(", ".join(n["name"] for n in group_needs)), title_lines=2) \
                if len(group_needs) > 6 else None
            for n in group_needs:
                row = Adw.ActionRow(title=GLib.markup_escape_text(n["name"]), subtitle=GLib.markup_escape_text(n["version"]),
                                    title_selectable=True)
                if status in ("missing", "remove"):
                    row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
                (box.add_row if box else group.add)(row)
            if box:
                group.add(box)
            page.append(group)
        if not needs and not info["error"] and data["format"] not in SILENT:
            label = Gtk.Label(label="✓  " + _("Everything it needs is already installed."), wrap=True, margin_top=12)
            label.add_css_class("success")
            page.append(label)

    def _can_search_for(self):
        return self.system is not None and bool(backend.search_managers())

    def _search_for(self, name):
        self.set_install_enabled(True)
        self.open_section("install")
        self.find_entry.set_text(name)
        self.find_programs(name)

    # ------------------------------------------------------------- installing
    def _install_package(self, dlg, data, item):
        removed = {n["name"].split(":")[0] for n in data["info"]["needs"] if n["status"] == "remove"}
        vital = removed & {p.extra.get("package", p.pkg) for p in self.programs if p.protected}
        if vital:
            exchange.show_problems(self, _("{name} couldn’t be installed").format(name=item.name),
                                   _("This would also remove protected system packages: {names}").format(names=", ".join(sorted(vital))))
            return
        if data["path"] in self._waiting_files:
            self._waiting_files.remove(data["path"])
        waiting, self._waiting_files = self._waiting_files, []  # not while the installation is running
        dlg.close()

        def finished(results, err):
            self._package_installed(data, item, results, err)
            self._waiting_files = waiting + self._waiting_files
            self._next_package()

        if not self.run_steps(backend.build_file_steps(data, item), _("Installing {label}…"), finished):
            self._waiting_files = waiting

    def _package_installed(self, data, item, results, err):
        failed = [r for r in results if not r.ok]
        if failed or err:
            output = err or "\n\n".join(r.output or _("The command failed without output "
                                                      "(the password prompt may have been cancelled).") for r in failed)
            exchange.show_problems(self, _("{name} couldn’t be installed").format(name=item.name), failure_text(output, data), output)
        else:
            if data["info"]["facts"].get("repo"):
                self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("{name} was added").format(name=item.name)))
                self.sources_changed()
            else:
                self.toasts.add_toast(Adw.Toast(use_markup=False,
                    title=ngettext("Installed {n} program", "Installed {n} programs", 1).format(n=1) + f": {item.name}"))
            if any(r.step.items and backend.needs_restart(r) for r in results):
                self.restart_needed = True
                self.restart_banner.set_revealed(True)
        self.load()

    # ------------------------------------------------- opening them from the file manager
    def _file_type_preferences(self):
        group = Adw.PreferencesGroup(title=_("Package files"))
        row = Adw.SwitchRow(title=_("Open package files with Control Panel"), sensitive=False,
                            subtitle=_("A double click on an .rpm, .deb, .flatpak, .AppImage… shows what is in it and installs it."))
        group.add(row)

        def known(state, _err):
            if state:
                row.set_active(state["on"])
                row.set_sensitive(state["available"])
                row.connect("notify::active", lambda r, _p: self.set_file_types(r.get_active()))

        exchange.in_background(lambda: backend.file_types("status"), known)
        return group

    def set_file_types(self, on):
        data = load_settings()
        previous = data.get("file_types")

        def done(state, err):
            if err:
                exchange.show_problems(self, _("Couldn’t change what opens package files"), "", err)
            else:
                # What opened them before, so that it can be put back.
                save_settings(dict(load_settings(), file_types=state["previous"] if on else {}))

        exchange.in_background(lambda: backend.file_types("on" if on else "off", previous if isinstance(previous, dict) else {}), done)

    def offer_file_types(self):
        """Ask once, after the first scan, if package files should be opened with this app."""
        if "file_types" in load_settings() or self._package_dialog is not None or self._waiting_files:
            return

        def known(state, _err):
            if not state or not state["available"] or "file_types" in load_settings() or self.get_visible_dialog():
                return
            save_settings(dict(load_settings(), file_types={}))
            if state["on"]:
                return
            dlg = Adw.AlertDialog(heading=_("Open package files with Control Panel?"), body=_(
                "When you open an .rpm, .deb, .flatpak, .AppImage or another package, you see here what it needs and can install "
                "it without any commands. You can change this in Preferences."))
            dlg.add_response("no", _("Not Now"))
            dlg.add_response("yes", _("Use Control Panel"))
            dlg.set_response_appearance("yes", Adw.ResponseAppearance.SUGGESTED)
            dlg.set_default_response("yes")
            dlg.set_close_response("no")
            dlg.connect("response", lambda _d, r: self.set_file_types(True) if r == "yes" else None)
            dlg.present(self)

        exchange.in_background(lambda: backend.file_types("status"), known)
