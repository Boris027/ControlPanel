# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Opening package files (.rpm, .deb, .flatpak, .AppImage…): what is in them, what they need, and installing them.
A .deb on a system with RPM (or an .rpm on one with APT) is converted with alien first: see convert.py."""
import os
from collections import deque

from gi.repository import Adw, Gio, GLib, Gtk

import backend
import boxes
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
    "too_new": N_("It was made for a newer system than yours: it needs newer versions of basic system libraries."),
    "convert_failed": N_("This package couldn’t be converted to {target}, so it can’t be installed here. Look for a version of "
                         "the program that is made for {system}."),
}
# What convert.py is doing, and about how far along that is.
STAGES = {"read": (0.05, N_("Reading the package…")), "unpack": (0.2, N_("Unpacking it with alien…")),
          "build": (0.55, N_("Building the {format} package…")), "check": (0.85, N_("Checking if it works with your system…"))}
# Debian's names of install scripts, as the confirmation shows them.
SCRIPT_NAMES = {"preinst": N_("Before installing"), "postinst": N_("After installing"), "prerm": N_("Before removing"),
                "postrm": N_("After removing")}
# What happens to other packages, in the order in which it is shown.
CHANGES = (("missing", N_("Missing dependencies")), ("remove", N_("Will be removed")), ("install", N_("Will be installed too")),
           ("upgrade", N_("Will be updated too")), ("downgrade", N_("Will be replaced by an older version")))
BUTTONS = {"new": N_("Install"), "newer": N_("Update"), "same": N_("Reinstall"), "older": N_("Install Older Version"),
           "other": N_("Replace")}
# These don't tell what else a file needs.
SILENT = {"snap", "slackware", "flatpakref", "flatpakrepo"}


def error_text(error, data):
    fmt = formats.BY_ID.get(data.get("format"))
    target = formats.BY_ID.get((data.get("convert") or {}).get("to"))
    return _(ERRORS.get(error, ERRORS["failed"])).format(
        ending=fmt.endings[0] if fmt else "", systems=fmt.home if fmt else "", name=_(fmt.label) if fmt else "",
        system=backend.SYSTEM.get("pretty", "Linux"), arch=data["info"]["arch"] or "?", target=_(target.label) if target else "")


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
        self._export_next = None  # a file to convert once it is open again, after the tools were installed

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
        wait = Adw.StatusPage(title=_("Reading the package…"), description=GLib.markup_escape_text(os.path.basename(path)))
        wait.set_child(Adw.Spinner(width_request=48, height_request=48))
        self._package_view(dlg).set_content(wait)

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
            convert = data.get("convert")
            export, self._export_next = self._export_next == path, None
            if convert and export:
                self._convert_package(dlg, data, False, export=True)
            elif convert and convert["native"] and data["manager"] is None and data["info"]["error"] == "foreign":
                self._convert_package(dlg, data, False)  # a .deb on Fedora: made into an .rpm right away
            else:
                self._show_package(dlg, data)

        exchange.in_background(lambda: backend.inspect_file(path), read)

    @staticmethod
    def _package_view(dlg):
        """A new, empty page for the dialog."""
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        dlg.set_child(view)
        return view

    # ------------------------------------------------------------- the dialog
    def _show_package(self, dlg, data):
        from window import Program, fmt_size
        info = data["info"]
        get = info.get
        fmt = formats.BY_ID.get(data["format"])
        item = Program({"key": "file:" + data["path"], "source": data["manager"] or "", "pkg": info["name"], "name": info["title"],
                        "icon": get("icon"), "kind": "available", "extra": {"package": info["name"]}})
        converted = data.get("converted")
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
        if converted:
            notes += self._conversion_notes(data)
        group = Adw.PreferencesGroup(margin_top=12, description="\n".join(map(GLib.markup_escape_text, notes)) or None)
        have = get("installed")
        state = {"new": "", "newer": _("{version} (older than this file)"), "same": _("{version} (the same version)"),
                 "older": _("{version} (newer than this file)"), "other": "{version}"}[get("relation", "new")].format(version=have)
        repo = get("facts", {}).get("repo")
        for title, value in ((_("File"), os.path.basename(data["path"])),
                             (_("Converted from"), os.path.basename(converted["original"]) if converted else ""),
                             (_("Type"), _(fmt.label) if fmt else ""),
                             (_("Version"), get("version")), (_("Installed now"), state if have else ""), (_("Package"), info["name"]),
                             (_("Size"), fmt_size(info["size"]) if get("size") else ""), (_("Publisher"), get("publisher")),
                             (_("License"), get("license"))):
            if value and value != info["title"]:
                row = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(value), subtitle_selectable=True, subtitle_lines=3)
                row.add_css_class("property")
                group.add(row)
        page.append(group)
        if converted and converted["scripts"]:
            page.append(self._scripts_switch(dlg, data))
        if get("detail"):
            text = Gtk.Label(label=info["detail"].strip()[-4000:], wrap=True, wrap_mode=2, xalign=0, selectable=True, margin_top=8)
            text.add_css_class("monospace")
            page.append(Gtk.Expander(label=_("Show details"), child=text, margin_top=12))

        bar = Gtk.Box(halign=Gtk.Align.CENTER, spacing=12, margin_top=12, margin_bottom=12)
        convert = data.get("convert")
        if converted:
            save = Gtk.Button(label=_("Save As…"), tooltip_text=_("Save the converted package, for example to install it on "
                                                                 "another computer"))
            save.add_css_class("pill")
            save.connect("clicked", lambda *_a: self._save_converted(data))
            bar.append(save)
        elif convert and data["format"] in formats.CONVERT_TO and not convert.get("failed"):
            label = _(formats.BY_ID[convert["to"]].label)
            other = Gtk.Button(label=_("Convert to {format}…").format(format=label),
                               tooltip_text=_("Convert it to {format} with alien, to save it").format(format=label))
            other.add_css_class("pill")
            other.connect("clicked", lambda *_a: self._convert_package(dlg, data, False, export=True))
            bar.append(other)
        if self._box_can_help(data):
            in_box = Gtk.Button(label=_("Install in a Box…"), tooltip_text=_("Install it in another Linux system inside yours, "
                                                                            "made with Distrobox"))
            in_box.add_css_class("pill")
            in_box.connect("clicked", lambda *_a: self._install_in_box(dlg, data))
            bar.append(in_box)
        if converted and converted["export"] and not info["error"]:
            save.add_css_class("suggested-action")  # only made to be saved
            button = None
        elif not info["error"]:
            done = repo and info["relation"] == "same"
            button = Gtk.Button(sensitive=not done, label=_("Already added") if done else _("Add Source") if repo
                                else _(BUTTONS[info["relation"]]))
            button.add_css_class("suggested-action")
            button.connect("clicked", lambda *_a: self._install_package(dlg, data, item))
        elif info["error"] in ("foreign", "arch", "missing", "conflict", "source", "no_tool", "too_new", "convert_failed") \
                and self._can_search_for():
            button = Gtk.Button(label=_("Search for {name}").format(name=formats.program_name(data["path"])))
            button.connect("clicked", lambda *_a: (dlg.close(), self._search_for(formats.program_name(data["path"]))))
        elif not bar.get_first_child():
            button = Gtk.Button(label=_("Close"))
            button.connect("clicked", lambda *_a: dlg.close())
        else:
            button = None
        if button:
            button.add_css_class("pill")
            bar.append(button)
        view = self._package_view(dlg)
        view.add_bottom_bar(bar)
        view.set_content(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER))

    # ------------------------------------------------------------- installing in a box
    @staticmethod
    def _box_can_help(data):
        """A file that this system can't install (or can't satisfy) can still go into a box of a distribution it is made for."""
        source = data.get("original") or data
        error = data["info"]["error"]
        return bool(error) and source.get("format") in boxes.FOR_FORMAT and error not in (
            "damaged", "unreadable", "arch", "source", "name", "unknown", "android")

    def _install_in_box(self, dlg, data):
        source = data.get("original") or data  # the file as it was opened, in its own format
        busy, _label = exchange.busy_dialog(self, _("Looking for a box…"))

        def found(res, err):
            busy.force_close()
            if err:
                exchange.show_problems(self, _("Boxes aren’t available"), "", err)
                return
            info, catalogue = res
            if not info["distrobox"]:
                exchange.show_problems(self, _("Boxes aren’t available"), _("Distrobox isn’t installed."))
            elif not info["engine"]:
                self._box_engine_first(dlg, data)
            else:
                self._confirm_box(dlg, source, info, *boxes.box_for(source["format"], info["boxes"], catalogue))

        exchange.in_background(lambda: (boxes.load(), boxes.distros()), found)

    def _box_engine_first(self, dlg, data):
        step = boxes.engine_step()
        if step is None:
            exchange.show_problems(self, _("Boxes aren’t available"), _("Boxes need Podman or Docker. Install Podman with your "
                                                                        "package manager, then try again."))
            return
        ask = Adw.AlertDialog(heading=_("Podman is needed"), body=_(
            "Boxes need Podman, which isn’t installed. Install it now? Afterwards the package can be installed in a box."))
        ask.add_response("cancel", _("Cancel"))
        ask.add_response("install", _("Install Podman"))
        ask.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        ask.set_close_response("cancel")

        def answered(_d, response):
            if response != "install":
                return

            def done(results, err):
                if err or not all(r.ok for r in results):
                    exchange.show_problems(self, _("Podman couldn’t be installed"), "",
                                           err or "\n\n".join(r.output for r in results if not r.ok))
                elif self._package_dialog is dlg:
                    self._install_in_box(dlg, data)

            self.run_steps([step], _("Installing {label}…"), done)

        ask.connect("response", answered)
        ask.present(dlg)

    def _confirm_box(self, dlg, source, info, box, image):
        if box is None and image is None:
            exchange.show_problems(self, _("Boxes aren’t available"), _("There is no distribution for this kind of package."))
            return
        name = source["info"]["title"] or formats.program_name(source["path"])
        fmt = formats.BY_ID[source["format"]]
        # A new box is isolated; whether it really can't see the user's files depends on the system.
        apart = (box.isolated if box is not None else True) and info.get("apart", True)
        if box is not None:
            box_name = box.name
            body = (_("{name} is made for {systems}. It can be installed in your box “{box}” ({system}): another Linux system "
                      "inside yours, kept apart from your files. Its programs then appear in your menu.") if apart else
                    _("{name} is made for {systems}. It can be installed in your box “{box}” ({system}): another Linux system "
                      "inside yours, which shares your home folder. Its programs then appear in your menu.")).format(
                name=name, systems=fmt.home, box=box.name, system=box.system[0])
        else:
            box_name = boxes.suggest_name(image, info["boxes"])
            system = boxes.Box(box_name, image, False, "", 0, "", False, 0, False).system[0]
            body = (_("{name} is made for {systems}. Control Panel can make a box with {system} for it: another Linux system "
                      "inside yours, kept apart from your files. That downloads a few hundred megabytes. Its programs then appear "
                      "in your menu.") if apart else
                    _("{name} is made for {systems}. Control Panel can make a box with {system} for it: another Linux system "
                      "inside yours, which shares your home folder. That downloads a few hundred megabytes. Its programs then appear "
                      "in your menu.")).format(name=name, systems=fmt.home, system=system)
        body += "\n\n" + (_("Its install scripts run inside the box. The box can’t see your files, but it isn’t a complete sandbox: "
                             "only install packages you trust.") if apart else
                           _("Its install scripts run inside the box, with your rights there. A box isn’t a sandbox: they can still "
                             "change files in your home folder. Only install packages you trust."))
        ask = Adw.AlertDialog(heading=_("Install in a box?"), body=body)
        ask.add_response("cancel", _("Cancel"))
        ask.add_response("install", _("Install in Box"))
        ask.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        ask.set_default_response("install")
        ask.set_close_response("cancel")

        def answered(_d, response):
            if response != "install":
                return
            steps = []
            if box is None:
                create = boxes.create_step(info, box_name, image, boxes.home_for(box_name), isolated=True)
                create.label = _("the box “{name}”").format(name=box_name)
                steps.append(create)
            isolated = box.isolated if box is not None else True
            install = boxes.install_file_step(info, box_name, source["path"],
                                              (box.home if box is not None else boxes.home_for(box_name)) if isolated else "")
            install.label = name
            steps.append(install)
            waiting, self._waiting_files = self._waiting_files, []
            dlg.close()

            def done(results, err):
                failed = [r for r in results if not r.ok]
                if err or failed or len(results) < len(steps):
                    output = err or "\n\n".join(r.output for r in failed)
                    exchange.show_problems(self, _("{name} couldn’t be installed").format(name=name), "", output)
                else:
                    apps = boxes.exported(results[-1].output)
                    title = _("{name} was installed in the box “{box}”").format(name=name, box=box_name)
                    if apps:
                        title += ". " + _("Its programs are in your menu.")
                    self.toasts.add_toast(Adw.Toast(use_markup=False, title=title))
                if getattr(self, "boxes_enabled", False):
                    self.load_boxes()
                self._waiting_files = waiting + self._waiting_files
                self._next_package()

            if not self.run_steps(steps, _("Installing {label}…"), done):
                self._waiting_files = waiting

        ask.connect("response", answered)
        ask.present(dlg)

    # ------------------------------------------------------------- converting .deb ↔ .rpm
    def _convert_package(self, dlg, data, scripts, export=False):
        """Make a package of the other format of `data`'s file, on a page that shows how far it is, then show that one."""
        convert = data["convert"]
        if convert["missing"]:
            self._show_tools(dlg, data, export)
            return
        target = _(formats.BY_ID[convert["to"]].label)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=24, margin_end=24, valign=Gtk.Align.CENTER)
        status = Adw.StatusPage(title=_("Converting to {format}…").format(format=target),
                                description=GLib.markup_escape_text(os.path.basename(data["path"])), child=page)
        bar = Gtk.ProgressBar(fraction=0.02)
        page.append(bar)
        doing = Gtk.Label(label=_("Starting…"), wrap=True, justify=Gtk.Justification.CENTER)
        doing.add_css_class("dim-label")
        page.append(doing)
        log = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8,
                           bottom_margin=8, left_margin=8, right_margin=8)
        scroll = Gtk.ScrolledWindow(child=log, min_content_height=180)
        scroll.add_css_class("card")
        page.append(Gtk.Expander(label=_("Show details"), child=scroll))
        self._package_view(dlg).set_content(status)

        lines, stages, process = deque(), deque(), []

        def show():
            new = [lines.popleft() for _i in range(len(lines))]
            if new:
                log.get_buffer().insert(log.get_buffer().get_end_iter(), "\n".join(new) + "\n")
                adj = scroll.get_vadjustment()
                adj.set_value(adj.get_upper())
            while stages:
                fraction, text = STAGES.get(stages.popleft(), (None, None))
                if text:
                    bar.set_fraction(fraction)
                    doing.set_label(_(text).format(format=target))
            return GLib.SOURCE_CONTINUE

        timer = GLib.timeout_add(200, show)

        def stop(*_a):  # the dialog was closed: the conversion isn't needed any more
            for proc in process:
                if proc.poll() is None:
                    proc.terminate()

        closed = dlg.connect("closed", stop)

        def done(result, err):
            GLib.source_remove(timer)
            dlg.disconnect(closed)
            if self._package_dialog is not dlg:
                return
            if err or result.get("error"):
                self._conversion_failed(dlg, data, export, err or result)
                return
            result["convert"] = dict(convert, scripts=scripts)
            result["original"] = data
            self._show_package(dlg, result)

        exchange.in_background(lambda: backend.convert(data["path"], convert["to"], scripts, lines.append, stages.append,
                                                       process.append), done)

    def _conversion_failed(self, dlg, data, export, result):
        """Show why: as the error of the original file, with what the tools said."""
        if isinstance(result, str):
            result = {"error": "failed", "detail": result}
        if result["error"] == "tools":  # they were removed in the meantime
            data["convert"]["missing"] = result.get("missing", [])
            self._show_tools(dlg, data, export)
            return
        error = result["error"] if result["error"] in ("arch", "damaged", "source") else "convert_failed"
        info = dict(data["info"], error=error, detail=result.get("detail", ""), arch=result.get("arch", ""), needs=[])
        for key in ("title", "version", "summary"):
            info[key] = result.get(key) or info.get(key, "")
        self._show_package(dlg, dict(data, info=info, convert=dict(data["convert"], failed=True)))

    def _conversion_notes(self, data):
        converted, fmt = data["converted"], formats.BY_ID[data["converted"]["from"]]
        notes = [_("Converted from {format} with alien. The original file wasn’t changed.").format(format=_(fmt.label))]
        if not converted["export"]:
            notes.append(_("Converted packages usually work, but they aren’t made for {system}. If the program doesn’t work, look "
                           "for a version that is.").format(system=backend.SYSTEM.get("pretty", "Linux")))
        for w in converted["warnings"]:
            if w["id"] == "linked":
                notes.append(_("Its libraries also get a link in {folder}, where your system looks for them.").format(folder=w["dir"]))
            elif w["id"] == "owners":
                notes.append(_("Some of its files belong to these users or groups: {names}.").format(names=", ".join(w["names"])))
            elif w["id"] == "lua":
                notes.append(_("Its script “{name}” is written in Lua and was left out.").format(name=_(SCRIPT_NAMES[w["script"]])))
        if converted["skipped"]:
            notes.append(_("Some of its scripts can’t be converted and were left out: {names}.").format(
                names=", ".join(converted["skipped"])))
        return notes

    def _scripts_switch(self, dlg, data):
        """Install scripts run as administrator, so they are only included when the user has read them and agreed."""
        converted = data["converted"]
        group = Adw.PreferencesGroup(margin_top=12)
        row = Adw.SwitchRow(title=_("Run its install scripts"), active=converted["with_scripts"],
                            subtitle=_("They run as administrator when it is installed or removed. Most programs work without "
                                       "them.") if not converted["with_scripts"] else
                            _("Included: they run as administrator when it is installed or removed."))
        group.add(row)
        original = data["original"]

        def toggled(r, _p):
            if r.get_active() == converted["with_scripts"]:
                return
            if not r.get_active():
                self._convert_package(dlg, original, False, export=converted["export"])
                return
            ask = Adw.AlertDialog(heading=_("Run the install scripts of this package?"), body=_(
                "These scripts run as administrator. They can change anything on your system, and they were written for "
                "another system, so they may fail or do something unexpected. Only allow them if you trust the package and "
                "it doesn’t work without them."))
            text = Gtk.Label(label="\n\n".join(f"# {_(SCRIPT_NAMES.get(name, name))} ({name})\n{body.strip()}"
                                                for name, body in converted["scripts"].items()),
                             xalign=0, yalign=0, selectable=True, wrap=True, wrap_mode=2, margin_top=8, margin_bottom=8,
                             margin_start=8, margin_end=8)
            text.add_css_class("monospace")
            scroll = Gtk.ScrolledWindow(child=text, min_content_height=220, max_content_height=320, propagate_natural_height=True)
            scroll.add_css_class("card")
            ask.set_extra_child(scroll)
            ask.add_response("cancel", _("Cancel"))
            ask.add_response("allow", _("Include the Scripts"))
            ask.set_response_appearance("allow", Adw.ResponseAppearance.DESTRUCTIVE)
            ask.set_default_response("cancel")
            ask.set_close_response("cancel")

            def answered(_d, response):
                if response == "allow":
                    self._convert_package(dlg, original, True, export=converted["export"])
                else:
                    r.set_active(False)

            ask.connect("response", answered)
            ask.present(dlg)

        row.connect("notify::active", toggled)
        return group

    def _save_converted(self, data):
        fd = Gtk.FileDialog(title=_("Save Converted Package"), initial_name=os.path.basename(data["path"]))

        def chosen(d, res):
            try:
                dest = d.save_finish(res).get_path()
            except GLib.Error:
                return  # cancelled
            if not dest:
                exchange.show_problems(self, _("Couldn’t save the package"), _("Choose a folder on this computer."))
                return

            def saved(path, err):
                if err:
                    exchange.show_problems(self, _("Couldn’t save the package"), "", err)
                else:
                    self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Saved {name}").format(
                        name=os.path.basename(path))))

            exchange.in_background(lambda: backend.save_converted(data["path"], dest), saved)

        fd.save(self, None, chosen)

    def _show_tools(self, dlg, data, export):
        """alien… aren't installed: offer to install them with the system's package manager."""
        convert = data["convert"]
        target, fmt = _(formats.BY_ID[convert["to"]].label), formats.BY_ID[data["format"]]
        names = ", ".join(convert["packages"] or convert["missing"])
        text = [] if export else [_("This package is made for {systems}. To install it on {system}, Control Panel can convert it "
                                    "to {format}.").format(systems=fmt.home, format=target,
                                                                       system=backend.SYSTEM.get("pretty", "Linux"))]
        text.append(_("Converting needs alien and a few other programs that aren’t installed yet: {names}.").format(names=names))
        if not convert["tools_manager"]:
            text.append(_("Install them with your package manager, then open the file again."))
        status = Adw.StatusPage(icon_name="cp-package-symbolic", title=_("Conversion Tools Needed"),
                                description=GLib.markup_escape_text("\n\n".join(text)))
        bar = Gtk.Box(halign=Gtk.Align.CENTER, spacing=12, margin_top=12, margin_bottom=12)
        if not export and self._can_search_for():
            search = Gtk.Button(label=_("Search for {name}").format(name=formats.program_name(data["path"])))
            search.connect("clicked", lambda *_a: (dlg.close(), self._search_for(formats.program_name(data["path"]))))
            search.add_css_class("pill")
            bar.append(search)
        if convert["tools_manager"]:
            button = Gtk.Button(label=_("Install Them"))
            button.add_css_class("suggested-action")
            button.connect("clicked", lambda *_a: self._install_tools(dlg, data, export))
        else:
            button = Gtk.Button(label=_("Close"))
            button.connect("clicked", lambda *_a: dlg.close())
        button.add_css_class("pill")
        bar.append(button)
        view = self._package_view(dlg)
        view.add_bottom_bar(bar)
        view.set_content(status)

    def _install_tools(self, dlg, data, export):
        waiting, self._waiting_files = self._waiting_files, []
        dlg.close()

        def finished(results, err):
            failed = [r for r in results if not r.ok]
            if failed or err:
                output = err or "\n\n".join(r.output for r in failed)
                exchange.show_problems(self, _("The conversion tools couldn’t be installed"), failure_text(output, data), output)
                self._waiting_files = waiting + self._waiting_files
            else:  # open the file again, which converts it now
                self._export_next = data["path"] if export else None
                self._waiting_files = [data["path"]] + waiting + self._waiting_files
            self._next_package()

        if not self.run_steps(backend.build_tool_steps(data["convert"]), _("Installing {label}…"), finished):
            self._waiting_files = waiting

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
