# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Export programs to a .cpbackup file and import them on this (or another) machine."""
import threading

from gi.repository import Adw, Gio, GLib, Gtk

import backend
from i18n import _, ngettext
from pm import registry

EXT = ".cpbackup"


def _file_filters():
    store = Gio.ListStore.new(Gtk.FileFilter)
    for name, pattern in ((_("Control Panel exports"), "*" + EXT), (_("All files"), "*")):
        flt = Gtk.FileFilter()
        flt.set_name(name)
        flt.add_pattern(pattern)
        store.append(flt)
    return store


def in_background(work, then):
    """Run work() in a thread, then then(result, error_text) in the UI."""
    def worker():
        try:
            res, err = work(), None
        except Exception as exc:  # noqa: BLE001 - shown to the user
            res, err = None, str(exc) or type(exc).__name__
        GLib.idle_add(lambda: then(res, err) and False)

    threading.Thread(target=worker, daemon=True).start()


def busy_dialog(win, text):
    dlg = Adw.Dialog(can_close=False, content_width=360)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=32, margin_bottom=32,
                  margin_start=24, margin_end=24)
    box.append(Adw.Spinner(width_request=40, height_request=40))
    label = Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER)
    label.add_css_class("title-4")
    box.append(label)
    dlg.set_child(box)
    dlg.present(win)
    return dlg, label


def show_problems(win, heading, body="", log=""):
    """Error dialog; the (possibly long) command output goes into a scrollable box."""
    err = Adw.AlertDialog(heading=heading, body=body)
    if log:
        view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
        view.get_buffer().set_text(log[-8000:])
        sc = Gtk.ScrolledWindow(child=view, min_content_height=120, max_content_height=220)
        sc.add_css_class("card")
        err.set_extra_child(sc)
    err.add_response("ok", _("Close"))
    err.present(win)


def _picker(win, title, intro, rows, button_label):
    """Dialog with a checklist. rows: [(title, subtitle, checked, enabled)]. Returns (dialog, checks, body, button)."""
    dlg = Adw.Dialog(title=title, content_width=540, content_height=660)
    tv = Adw.ToolbarView()
    header = Adw.HeaderBar()
    all_btn = Gtk.Button(label=_("Select All"))
    none_btn = Gtk.Button(label=_("Clear"))
    header.pack_start(all_btn)
    header.pack_start(none_btn)
    tv.add_top_bar(header)

    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                   margin_start=16, margin_end=16)
    page.append(Gtk.Label(label=intro, wrap=True, xalign=0))
    lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    lst.add_css_class("boxed-list")
    checks = []
    for rtitle, sub, checked, enabled in rows:
        row = Adw.ActionRow(title=GLib.markup_escape_text(rtitle), subtitle=GLib.markup_escape_text(sub),
                            sensitive=enabled)
        chk = Gtk.CheckButton(active=checked and enabled, valign=Gtk.Align.CENTER)
        row.add_prefix(chk)
        row.set_activatable_widget(chk)
        lst.append(row)
        checks.append(chk)
    scroll = Gtk.ScrolledWindow(child=lst, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    page.append(scroll)
    extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    page.append(extra)
    tv.set_content(page)

    button = Gtk.Button(label=button_label, halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=14)
    button.add_css_class("suggested-action")
    button.add_css_class("pill")
    tv.add_bottom_bar(button)
    dlg.set_child(tv)

    def set_all(state):
        for c in checks:
            if c.is_sensitive():
                c.set_active(state)
    all_btn.connect("clicked", lambda *_: set_all(True))
    none_btn.connect("clicked", lambda *_: set_all(False))
    return dlg, checks, extra, button


# ------------------------------------------------------------------- export
def open_export(win):
    selected = [p for p in win.programs if p.selected]
    pool = selected or [p for p in win.programs if p.kind == "app"]
    cands = sorted((p for p in pool if backend.exportable(p)),
                   key=lambda p: (registry.BY_ID[p.source].label, p.sort_name))
    if not cands:
        win.toasts.add_toast(Adw.Toast(use_markup=False, title=_("There are no programs to export here")))
        return
    rows = [(p.name, f"{registry.BY_ID[p.source].label} · {p.version or '—'}", True, True) for p in cands]
    intro = _("Choose the programs to save. The file lists them so they can be installed again with Import; "
              "AppImage files are stored inside it.")
    dlg, checks, extra, button = _picker(win, _("Export programs"), intro, rows, _("Export…"))
    data_row = Adw.SwitchRow(title=_("Include app data and settings"),
                             subtitle=_("Saves each program’s settings and data from your home folder. "
                                        "Makes the file bigger."))
    grp = Adw.PreferencesGroup()
    grp.add(data_row)
    extra.append(grp)

    def on_export(*_a):
        chosen = [p for p, c in zip(cands, checks) if c.get_active()]
        if not chosen:
            return
        fd = Gtk.FileDialog(title=_("Export programs"), filters=_file_filters())

        fd.set_initial_name(f"programs-{GLib.DateTime.new_now_local().format('%Y-%m-%d')}{EXT}")

        def done(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return  # cancelled
            if not path:
                show_problems(win, _("Couldn’t export"), _("Choose a folder on this computer."))
                return
            dlg.close()
            _run_export(win, chosen, data_row.get_active(), path)
        fd.save(win, None, done)

    button.connect("clicked", on_export)
    dlg.present(win)


def _run_export(win, items, with_data, path):
    busy, _lbl = busy_dialog(win, _("Exporting…"))

    def finish(res, err):
        busy.force_close()
        if err:
            show_problems(win, _("Couldn’t export"), err)
            return
        win.toasts.add_toast(Adw.Toast(use_markup=False, title=_("Exported {n} programs · {size}").format(
            n=res["entries"], size=GLib.format_size(res["size"]))))
        if res["skipped"]:
            win.toasts.add_toast(Adw.Toast(use_markup=False, title=_("{n} files couldn’t be read and were left out").format(
                n=res["skipped"])))

    in_background(lambda: backend.export_bundle(items, with_data, path), finish)


# ------------------------------------------------------------------- import
def open_import(win):
    fd = Gtk.FileDialog(title=_("Import programs"), filters=_file_filters())

    def done(d, res):
        try:
            path = d.open_finish(res).get_path()
        except GLib.Error:
            return  # cancelled
        if not path:
            show_problems(win, _("Couldn’t read this file"), _("Choose a file on this computer."))
            return
        busy, _lbl = busy_dialog(win, _("Reading…"))

        def show(man, err):
            busy.force_close()
            if err:
                show_problems(win, _("Couldn’t read this file"), err)
            else:
                _import_dialog(win, path, man)

        in_background(lambda: backend.inspect_bundle(path), show)
    fd.open(win, None, done)


def _import_row(e):
    """(title, subtitle, checked, enabled) of one program in the import list."""
    m = registry.BY_ID.get(e.source)
    label = m.label if m else e.source
    status = {"installed": _("Already installed"), "file": _("AppImage file included"),
              "install": _("Will be installed"), "manual": _("Can’t be installed automatically"),
              "unavailable": _("{name} isn’t available on this system").format(name=label)}[e.status]
    parts = [label, status]
    if e.data:
        parts.append(_("{size} of data").format(size=GLib.format_size(e.data_size)))
    new = e.status in ("install", "file")
    # A program that isn't (re)installed can still get its data back.
    return e.name, " · ".join(parts), new, new or bool(e.data)


def _import_dialog(win, path, manifest):
    entries = manifest["entries"]
    backend.set_import_status(entries, win.programs)
    system = manifest["system"].get("pretty") or "Linux"
    when = GLib.DateTime.new_from_unix_local(manifest["created"])
    intro = _("Saved on {date} from {system}. Pick what to bring over; programs already installed are skipped.").format(
        date=when.format("%x") if when else "—", system=system)
    dlg, checks, extra, button = _picker(win, _("Import programs"), intro, [_import_row(e) for e in entries],
                                         _("Import"))
    data_row = None
    if any(e.data for e in entries):
        data_row = Adw.SwitchRow(title=_("Restore app data and settings"), active=True,
                                 subtitle=_("{size} saved. Files with the same name in your home folder are replaced.")
                                 .format(size=GLib.format_size(sum(e.data_size for e in entries))))
        grp = Adw.PreferencesGroup()
        grp.add(data_row)
        extra.append(grp)
    note = Gtk.Label(wrap=True, xalign=0, visible=False,
                     label=_("You’ll be asked for your password to install system packages."))
    note.add_css_class("dim-label")
    extra.append(note)

    def chosen():
        return [e for e, c in zip(entries, checks) if c.get_active()]

    def refresh(*_a):
        picked = chosen()
        button.set_sensitive(bool(picked))
        note.set_visible(any(s.argv[0] == "pkexec" for s in backend.build_install_steps(picked)))

    def on_import(*_a):
        picked = chosen()
        dlg.close()
        _run_import(win, path, picked, bool(data_row and data_row.get_active()))

    for c in checks:
        c.connect("toggled", refresh)
    refresh()
    button.connect("clicked", on_import)
    dlg.present(win)


def _run_import(win, path, picked, with_data):
    steps = backend.build_install_steps(picked)
    lock = win.begin_work()
    if lock is None:
        return
    busy, label = busy_dialog(win, _("Starting…"))

    def work():
        results = []
        for s in steps:
            GLib.idle_add(label.set_label, _("Installing {label}…").format(label=short(s.label)))
            results.append(backend.run_step(s))
        # Data of a program whose installation just failed stays in the file: importing again can restore it.
        missing = {e.index for r in results for e in r.step.items} - {e.index for r in results for e in r.done}
        data = [e.index for e in picked if with_data and e.data and e.index not in missing]
        files = [e.index for e in picked if e.status == "file"]
        restored, err = None, None
        if data or files:
            GLib.idle_add(label.set_label, _("Restoring files…"))
            try:
                restored = backend.restore_bundle(path, data, files)
            except Exception as exc:  # noqa: BLE001
                err = str(exc)
        return results, restored, err, len(files)

    def finish(res, err):
        win.end_work(lock)
        busy.force_close()
        if err:
            show_problems(win, _("Some things couldn’t be imported"), err)
            win.load()
            return
        results, restored, restore_err, n_files = res
        installed = sum(len(r.done) for r in results) + (n_files if restored else 0)
        parts = []
        if installed:
            parts.append(ngettext("Installed {n} program", "Installed {n} programs", installed).format(n=installed))
        if restored and restored["restored"] > n_files:
            parts.append(_("data restored"))
        if restored and restored["skipped"]:
            parts.append(_("{n} files skipped").format(n=restored["skipped"]))
        if parts:
            win.toasts.add_toast(Adw.Toast(use_markup=False, title=" · ".join(parts)))
        failed, log = [], []
        for r in results:
            if not r.ok:
                failed += [e.name for e in r.step.items if e not in r.done]
                log.append(r.output or _("The command failed without output "
                                         "(the password prompt may have been cancelled)."))
        if restore_err:
            log.append(_("Restoring files failed:") + "\n" + restore_err)
        if log:
            show_problems(win, _("Some things couldn’t be imported"), "\n".join(f"• {n}" for n in failed[:15])
                          + ("\n…" if len(failed) > 15 else ""), "\n\n".join(log))
        win.load()

    in_background(work, finish)


def short(text):
    return text if len(text) < 120 else text[:117] + "…"
