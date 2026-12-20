# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The "Repair updates" section: the tools that Nobara's updater has for updates that failed. Only shown on Nobara."""
from gi.repository import Adw, GLib, Gtk

import backend
import exchange
from i18n import N_, _

CATEGORY = "repair"
ACTIONS = (
    ("retry-update", N_("Retry the update"), N_("Retry"),
     N_("Try this first after an update failed. It checks your system, rebuilds the files needed to start it, and prepares a fresh "
        "update.")),
    ("repair", N_("Repair the system"), N_("Repair"),
     N_("If that isn’t enough. It compares all your packages with those of Nobara and updates, replaces or adds what doesn’t fit. This "
        "can take a while and download a lot.")),
)


def is_repair(category):
    return category == CATEGORY


def explain(output):
    """What the user can do about the output of a command that failed."""
    if "Request dismissed" in output or "Not authorized" in output:
        return _("The password wasn’t entered, so nothing was changed.")
    if "no failed installation awaiting repair" in output:
        return _("There is nothing to retry: no failed update is waiting. If you still have problems, use “Repair the system”.")
    if "retry-recovery" in output:
        return _("Your previous system has to be restored first. Run this in a terminal and restart when it asks you to:") + \
            "\nsudo nobara-sync retry-recovery"
    if "Another Nobara update operation" in output:
        return _("Another update is running. Wait until it is finished, then try again.")
    return _("The report of the last failed update may say more.")


class RepairMixin:
    """Part of ControlPanelWindow."""

    @staticmethod
    def _repair_categories():
        return [(CATEGORY, _("Repair updates"), "applications-engineering-symbolic", lambda p: False)] if backend.can_repair() else []

    def _build_repair_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=8, margin_bottom=24, margin_start=12,
                       margin_end=12)
        title = Gtk.Label(label=_("Repair updates"), xalign=0, wrap=True)
        title.add_css_class("hero-title")
        page.append(title)
        blurb = Gtk.Label(label=_("If an update of Nobara failed or left problems behind, these tools of its updater can fix them."),
                          xalign=0, wrap=True)
        blurb.add_css_class("hero-sub")
        page.append(blurb)
        group = Adw.PreferencesGroup()
        for action, name, verb, text in ACTIONS:
            row = Adw.ActionRow(title=_(name), subtitle=f"{GLib.markup_escape_text(_(text))}\n<tt>nobara-sync {action}</tt>")
            button = Gtk.Button(label=_(verb) + "…", valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _b, a=action: self.confirm_repair(a))
            row.add_suffix(button)
            group.add(row)
        page.append(group)
        more = Adw.PreferencesGroup()
        row = Adw.ActionRow(title=_("Report of the last failed update"),
                            subtitle=_("What went wrong and what Nobara advises to do.") + "\n<tt>nobara-sync recovery-report</tt>")
        button = Gtk.Button(label=_("Show"), valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda b: self._show_report(b))
        row.add_suffix(button)
        more.add(row)
        page.append(more)
        self.stack.add_named(Gtk.ScrolledWindow(child=Adw.Clamp(child=page, maximum_size=940, tightening_threshold=700),
                                                hscrollbar_policy=Gtk.PolicyType.NEVER), CATEGORY)

    def confirm_repair(self, action):
        _id, name, verb, text = next(a for a in ACTIONS if a[0] == action)
        dlg = Adw.AlertDialog(heading=_("{action}?").format(action=_(name)), body="\n".join([
            _(text), _("You’ll be asked for your password."), _("Don’t turn off the computer until it is finished.")]))
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("go", _(verb))
        dlg.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "go" and not self.updating and self.run_steps(
            [backend.build_repair_step(action)], _("Running {label}…"), lambda res, err: self._repaired(name, res, err)))
        dlg.present(self)

    def _repaired(self, name, results, err):
        failed = [r for r in results if not r.ok]
        if failed or err:
            output = err or failed[0].output
            exchange.show_problems(self, _("“{name}” didn’t work").format(name=_(name)), explain(output), output)
        elif any(backend.repair_needs_restart(r) for r in results):
            self.restart_needed = True
            self.restart_banner.set_revealed(True)
            exchange.show_problems(self, _("Restart your computer to finish updating."), _(
                "Everything is prepared. The packages are installed during the restart."))
        else:
            self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Finished without problems")))
        self.load()

    def _show_report(self, button):
        button.set_sensitive(False)

        def done(text, err):
            button.set_sensitive(True)
            if err:
                exchange.show_problems(self, _("Couldn’t read the report"), "", err)
                return
            dlg = Adw.Dialog(title=_("Report of the last failed update"), content_width=720, content_height=620)
            view = Adw.ToolbarView()
            header = Adw.HeaderBar()
            copy = Gtk.Button(label=_("Copy"))
            copy.connect("clicked", lambda *_a: (self.get_clipboard().set(text), self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Copied")))))
            header.pack_start(copy)
            view.add_top_bar(header)
            body = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=12, bottom_margin=12,
                                left_margin=12, right_margin=12)
            body.get_buffer().set_text(text)
            view.set_content(Gtk.ScrolledWindow(child=body, vexpand=True))
            dlg.set_child(view)
            dlg.present(self)

        exchange.in_background(backend.update_report, done)
