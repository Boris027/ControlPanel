# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The optional "Drivers" section (under the heading "Hardware"): the graphics cards, their drivers, and what can safely be changed about them (see drivers.py)."""
import re

from gi.repository import Adw, GLib, Gtk

import backend
import exchange
from i18n import N_, _, load_settings, save_settings

CATEGORY = "drivers"
# Updates of the system's packages that belong to a graphics driver: NVIDIA's for NVIDIA cards, Mesa's for all of them.
NVIDIA_UPDATES = re.compile(r"(akmod-nvidia\S*|kmod-nvidia\S*|dkms-nvidia|xorg-x11-drv-nvidia\S*|nvidia-\S+|libnvidia-\S+|"
                            r"linux-modules-nvidia-\S+|linux-objects-nvidia-\S+|linux-signatures-nvidia-\S+|nvidia|nvidia-open|"
                            r"lib32-nvidia-utils|opencl-nvidia|lib32-opencl-nvidia)\Z")
MESA_UPDATES = re.compile(r"(mesa|mesa-\S+|lib32-mesa\S*|libgl1-mesa-dri|libglx-mesa0|libegl-mesa0|Mesa\S*|vulkan-radeon|"
                          r"vulkan-intel|lib32-vulkan-\S+|libvulkan_\S+|mesa-vulkan-\S+)\Z")
VERBS = {"install": N_("Install…"), "vulkan": N_("Install…"), "firmware": N_("Install…"), "remove": N_("Uninstall…"),
         "switch-open": N_("Switch…"), "switch-proprietary": N_("Switch…"), "switch-version": N_("Switch…"),
         "rebuild": N_("Build…"), "enroll": N_("Enroll…"), "nobara": N_("Open")}
ANSWERS = {"install": N_("Install"), "vulkan": N_("Install"), "firmware": N_("Install"), "remove": N_("Uninstall"),
           "switch-open": N_("Switch"), "switch-proprietary": N_("Switch"), "switch-version": N_("Switch"), "rebuild": N_("Build")}
STATE_ICONS = {"ok": "cp-select-symbolic", "restart": "view-refresh-symbolic", "problem": "dialog-warning-symbolic",
               "off": "dialog-information-symbolic"}
METHODS = {"nobara": "Nobara", "fedora": N_("DNF, with RPM Fusion"), "ubuntu": N_("APT, with Ubuntu’s driver tool"), "debian": "APT",
           "arch": "pacman", "suse": "zypper", "void": "XBPS", "image": N_("The system image"), "other": N_("Not supported")}


def is_drivers(category):
    return category == CATEGORY


def say(text, fmt):
    """Translate a text from drivers.py and fill in its {placeholders}."""
    if not text:
        return ""
    try:
        return _(text).format(**fmt)
    except (KeyError, IndexError, ValueError):
        return text.format(**fmt)


def explain(output):
    """What the user can do about the output of a command that failed."""
    if "Request dismissed" in output or "Not authorized" in output:
        return _("The password wasn’t entered, so nothing was changed.")
    return _("The details say what went wrong.")


def driver_updates(updates, vendor):
    """The known updates that belong to the driver of a card from this vendor."""
    wanted = (NVIDIA_UPDATES, MESA_UPDATES) if vendor == "nvidia" else (MESA_UPDATES,)
    return [u for u in updates if u.source not in ("flatpak", "snap") and any(w.match(u.pkg) for w in wanted)]


class DriversMixin:
    """Part of ControlPanelWindow."""

    def _init_drivers(self):
        self.drivers_enabled = bool(load_settings().get("drivers", False))
        self.drivers_info = None   # what backend.scan_drivers() returned
        self._drivers_error = ""
        self._drivers_loading = False

    def _driver_categories(self):
        return [(CATEGORY, _("Drivers"), "cp-gpu-symbolic", lambda p: False)] if self.drivers_enabled else []

    def _drivers_preferences(self):
        group = Adw.PreferencesGroup(title=_("Hardware"))
        row = Adw.SwitchRow(title=_("Show the Drivers section"), active=self.drivers_enabled, subtitle=_(
            "See your graphics cards and their drivers, and install, update, switch or uninstall them."))
        row.connect("notify::active", lambda r, _p: self.set_drivers_enabled(r.get_active()))
        group.add(row)
        return group

    def set_drivers_enabled(self, on):
        if on == self.drivers_enabled:
            return
        self.drivers_enabled = on
        save_settings(dict(load_settings(), drivers=on))
        if not on and is_drivers(self.category):
            self.category = "apps"
        self._refresh_categories()

    def _build_drivers_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=8, margin_bottom=24, margin_start=12,
                       margin_end=12)
        title = Gtk.Label(label=_("Drivers"), xalign=0, wrap=True)
        title.add_css_class("hero-title")
        page.append(title)
        blurb = Gtk.Label(label=_("Your graphics cards and their drivers. Drivers are only changed with the packages of your "
                                  "distribution, after you have seen what will change."), xalign=0, wrap=True)
        blurb.add_css_class("hero-sub")
        page.append(blurb)
        self.drivers_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.drivers_empty = Adw.StatusPage(vexpand=True)
        self.drivers_stack = Gtk.Stack(vexpand=True, vhomogeneous=False)
        self.drivers_stack.add_named(Adw.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER), "loading")
        self.drivers_stack.add_named(self.drivers_box, "list")
        self.drivers_stack.add_named(self.drivers_empty, "empty")
        page.append(self.drivers_stack)
        self.stack.add_named(Gtk.ScrolledWindow(child=Adw.Clamp(child=page, maximum_size=940, tightening_threshold=700),
                                                hscrollbar_policy=Gtk.PolicyType.NEVER), CATEGORY)

    def _update_drivers_view(self):
        """The Drivers half of _update_view()."""
        if self.system is None:
            return  # keep showing the spinner (or the error)
        self.stack.set_visible_child_name(CATEGORY)
        if self.drivers_info is None and not self._drivers_error:
            self.load_drivers()
        else:
            self._fill_drivers()

    def load_drivers(self):
        if self._drivers_loading:
            return
        self._drivers_loading = True
        if self.drivers_info is None:
            self.drivers_stack.set_visible_child_name("loading")
        exchange.in_background(backend.scan_drivers, self._drivers_loaded)

    def _drivers_loaded(self, info, err):
        self._drivers_loading = False
        self.drivers_info, self._drivers_error = info, err or ""
        self._fill_drivers()

    # ------------------------------------------------------------- the page
    def _fill_drivers(self):
        info = self.drivers_info
        if self._drivers_error or not info:
            if self._drivers_loading or not self._drivers_error:
                return
            self.drivers_empty.set_icon_name("dialog-error-symbolic")
            self.drivers_empty.set_title(_("Couldn’t check the drivers"))
            self.drivers_empty.set_description(GLib.markup_escape_text(self._drivers_error[-600:]))
            button = Gtk.Button(label=_("Try Again"), halign=Gtk.Align.CENTER)
            button.add_css_class("pill")
            button.connect("clicked", lambda *_a: self.load_drivers())
            self.drivers_empty.set_child(button)
            self.drivers_stack.set_visible_child_name("empty")
            return
        while (child := self.drivers_box.get_first_child()) is not None:
            self.drivers_box.remove(child)
        if info["notes"]:
            group = Adw.PreferencesGroup()
            for n in info["notes"]:
                row = Adw.ActionRow(title=say(n["text"], n["fmt"]), use_markup=False, title_lines=0)
                row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic" if n["kind"] == "warning" else "dialog-information-symbolic"))
                group.add(row)
            self.drivers_box.append(group)
        if not info["cards"]:
            self.drivers_box.append(Adw.StatusPage(icon_name="cp-gpu-symbolic", title=_("No graphics card was found")))
        for card in info["cards"]:
            self.drivers_box.append(self._card_group(card, [a for a in info["actions"] if a["gpu"] == card["slot"]]))
        general = [a for a in info["actions"] if not a["gpu"]]
        self.drivers_box.append(self._system_group(info["facts"], general))
        self.drivers_stack.set_visible_child_name("list")

    def _info_row(self, title, value, icon=None):
        row = Adw.ActionRow(title=title, subtitle=value or "—", use_markup=False, subtitle_selectable=True)
        row.add_css_class("property")
        if icon:
            row.add_suffix(Gtk.Image(icon_name=icon))
        return row

    def _card_group(self, card, actions):
        group = Adw.PreferencesGroup(title=GLib.markup_escape_text(card["name"]),
                                     description=GLib.markup_escape_text(card["vendor_name"] or card["slot"]))
        st, sm = card["status"], card["summary"]
        driver = " ".join(t for t in (sm["name"], sm["version"]) if t) or _("None")
        if sm["detail"]:
            driver += " · " + say(sm["detail"], sm["fmt"])
        group.add(self._info_row(_("Driver"), driver))
        group.add(self._info_row(_("State"), say(st["text"], st["fmt"]), STATE_ICONS.get(st["state"])))
        if sm["origin"]:
            group.add(self._info_row(_("Comes from"), say(sm["origin"], sm["fmt"])))
        if card["vendor"] in ("nvidia", "amd", "intel"):
            group.add(self._info_row("Vulkan", _("Installed") if card["vulkan"] else _("Not installed")))
        if card["boot_vga"]:
            group.add(self._info_row(_("Screen"), _("Shows the picture when the computer starts")))
        updates = driver_updates(self.updates, card["vendor"]) if card["driver"] else []
        if updates:
            row = Adw.ActionRow(title=_("Updates"), subtitle=", ".join(dict.fromkeys(u.name for u in updates)), use_markup=False,
                                subtitle_lines=2)
            button = Gtk.Button(label=_("Update…"), valign=Gtk.Align.CENTER)
            button.add_css_class("suggested-action")
            button.connect("clicked", lambda *_a, u=updates: not self.updating and self.confirm_update(u))
            row.add_suffix(button)
            group.add(row)
        for act in actions:
            group.add(self._action_row(act))
        return group

    def _system_group(self, facts, actions):
        group = Adw.PreferencesGroup(title=_("System"))
        group.add(self._info_row(_("Distribution"), facts["distro"]))
        group.add(self._info_row(_("Kernel"), facts["kernel"]))
        sb = facts["secure_boot"]
        group.add(self._info_row("Secure Boot", _("On") if sb else _("Off") if sb is False else _("Unknown")))
        if facts["mesa"]:
            group.add(self._info_row("Mesa", facts["mesa"]))
        group.add(self._info_row(_("Drivers are installed with"), _(METHODS[facts["method"]]) if facts["method"] in
                                 ("fedora", "ubuntu", "image", "other") else METHODS.get(facts["method"], "")))
        for act in actions:
            group.add(self._action_row(act))
        return group

    def _action_row(self, act):
        row = Adw.ActionRow(title=say(act["title"], act["fmt"]), subtitle=say(act["explain"], act["fmt"]), use_markup=False,
                            subtitle_lines=0)
        button = Gtk.Button(label=_(VERBS.get(act["id"], N_("Change…"))), valign=Gtk.Align.CENTER)
        if act["kind"] == "remove":
            button.add_css_class("destructive-action")
        button.connect("clicked", lambda b, a=act: self.start_driver_action(a, b))
        row.add_suffix(button)
        return row

    # ------------------------------------------------------------ changing
    def start_driver_action(self, act, button):
        if self.updating:
            self.warn_updating()
            return
        if act["kind"] == "launch":
            button.set_sensitive(False)
            exchange.in_background(backend.open_driver_manager, lambda _r, err: (button.set_sensitive(True), err and exchange.show_problems(
                self, _("Couldn’t open Nobara Driver Manager"), "", err)))
            return
        if act["kind"] == "terminal":
            self._confirm_enroll(act)
            return
        if not act["preview"]:
            self._confirm_driver(act, None)
            return
        dlg, _label = exchange.busy_dialog(self, _("Checking what would change…"))

        def done(res, err):
            dlg.force_close()
            if err or not res["ok"]:
                exchange.show_problems(self, _("This can’t be done now"), _(
                    "Your package manager can’t make this change at the moment. Nothing was changed."), err or res["output"])
            elif res["blocked"]:
                exchange.show_problems(self, _("This would remove parts of your system"), _(
                    "Your package manager would also remove {names}, which your system needs. Nothing was changed.").format(
                    names=", ".join(res["blocked"])), res["output"])
            else:
                self._confirm_driver(act, res)

        exchange.in_background(lambda: backend.preview_driver(act), done)

    def _confirm_driver(self, act, preview):
        title = say(act["title"], act["fmt"])
        dlg = Adw.AlertDialog(heading=_("{action}?").format(action=title))
        steps = []
        if act["restart"]:
            steps.append(_("The computer has to be restarted afterwards."))
        if act["root"]:
            steps.append(_("You’ll be asked for your password."))
        steps.append(_("Don’t turn off the computer until it is finished."))
        dlg.set_body("\n\n".join([say(act["explain"], act["fmt"])] + [_(w) for w in act["warnings"]] + ["\n".join(steps)]))
        lines = []
        installs = [f"{n} {v}".strip() for n, v in preview["install"]] if preview else act["packages"]
        removes = [f"{n} {v}".strip() for n, v in preview["remove"]] if preview else act["removes"]
        if installs:
            lines += [_("Installed:")] + [f"•  {n}" for n in installs]
        if removes:
            lines += ([""] if lines else []) + [_("Removed:")] + [f"•  {n}" for n in removes]
        if lines:
            text = Gtk.Label(label="\n".join(lines), xalign=0, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12, wrap=True)
            scroll = Gtk.ScrolledWindow(child=text, max_content_height=200, propagate_natural_height=True)
            scroll.add_css_class("card")
            dlg.set_extra_child(scroll)
        verb = _(ANSWERS.get(act["id"], N_("Change")))
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("go", verb)
        dlg.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE if act["kind"] == "remove" or act["warnings"]
                                    else Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        doing = title.replace("{", "{{").replace("}", "}}") + "…"
        dlg.connect("response", lambda _d, r: r == "go" and not self.updating and self.run_steps(
            [backend.build_driver_step(act, title)], doing, lambda res, err: self._driver_done(act, title, res, err)))
        dlg.present(self)

    def _driver_done(self, act, title, results, err):
        failed = [r for r in results if not r.ok]
        if failed or err:
            output = err or failed[0].output
            exchange.show_problems(self, _("“{name}” didn’t work").format(name=title), explain(output), output)
        elif act["restart"]:
            self.restart_needed = True
            self.restart_banner.set_revealed(True)
            exchange.show_problems(self, _("Restart your computer"), _(
                "The change is made. Your computer uses it after a restart."))
        else:
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Finished without problems")))
        self.load_drivers()
        self.load()

    def _confirm_enroll(self, act):
        dlg = Adw.AlertDialog(heading=_("{action}?").format(action=say(act["title"], act["fmt"])), body=say(act["explain"], act["fmt"]))
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("go", _("Open Terminal"))
        dlg.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_close_response("cancel")

        def opened(res, err):
            if err or not res.get("terminal"):
                exchange.show_problems(self, _("No terminal could be opened"), _("Type this in a terminal:") + "\n" + " ".join(act["args"]),
                                       err or res.get("problem", ""))
            else:
                self.restart_needed = True
                self.restart_banner.set_revealed(True)

        dlg.connect("response", lambda _d, r: r == "go" and exchange.in_background(lambda: backend.driver_terminal(act), opened))
        dlg.present(self)
