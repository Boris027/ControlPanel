# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The "System Information" window: this computer at a glance, its hardware and its drivers."""
import locale
import threading

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

import backend
import live
from exchange import in_background
from i18n import N_, _, ngettext

REFRESH_SECONDS = 2

DEVICE_KINDS = {  # kind: (icon, label); also the order of the driver list
    "graphics": ("cp-gpu-symbolic", N_("Graphics")),
    "network": ("network-wired-symbolic", N_("Network")),
    "wifi": ("network-wireless-symbolic", N_("Wi-Fi")),
    "bluetooth": ("cp-bluetooth-symbolic", N_("Bluetooth")),
    "audio": ("audio-speakers-symbolic", N_("Audio")),
    "storage": ("drive-harddisk-symbolic", N_("Storage")),
    "usb": ("media-removable-symbolic", N_("USB")),
}
COMPUTER_KINDS = {"desktop": N_("Desktop computer"), "laptop": N_("Laptop"), "tablet": N_("Tablet"),
                  "server": N_("Server"), "vm": N_("Virtual machine")}
DISK_KINDS = {"nvme": N_("NVMe SSD"), "ssd": N_("SSD"), "hdd": N_("Hard disk"), "usb": N_("USB drive"),
              "card": N_("Memory card")}
BATTERY_STATUS = {"Charging": N_("Charging"), "Discharging": N_("On battery"), "Full": N_("Full"),
                  "Not charging": N_("Plugged in, not charging")}


# --------------------------------------------------------------- formatting
def size(n):
    """Disk sizes, in the units disks are sold in."""
    return GLib.format_size(int(n))


def number(value, decimals=1):
    """With the decimal sign of the user's locale, like GLib.format_size()."""
    return locale.format_string(f"%.{decimals}f", value)


def ram(n):
    """Memory sizes: 1024-based, but written the way everybody does (32 GB, not 32 GiB)."""
    gib = n / 1024**3
    return f"{gib:.0f} GB" if abs(gib - round(gib)) < 0.05 else f"{number(gib)} GB"


def join(*parts, sep=" · "):
    return sep.join(str(p) for p in parts if p)


def degrees(t):
    return f"{t:.0f} °C" if t else ""


def duration(seconds):
    minutes = seconds // 60
    days, hours, minutes = minutes // 1440, minutes // 60 % 24, minutes % 60
    if days:
        return _("{d} d {h} h").format(d=days, h=hours)
    return _("{h} h {m} min").format(h=hours, m=minutes) if hours else _("{m} min").format(m=minutes)


def date(timestamp):
    return GLib.DateTime.new_from_unix_local(timestamp).format("%x") if timestamp else ""


def memory_summary(modules):
    """"2 × 16 GB DDR4 3600 MT/s", or "" if the modules are unknown."""
    if not modules:
        return ""
    sizes = {m["size"] for m in modules}
    count = f"{len(modules)} × {ram(sizes.pop())}" if len(sizes) == 1 else " + ".join(ram(m["size"]) for m in modules)
    speed = min(m["speed"] for m in modules)
    return join(count, modules[0]["type"], f"{speed} MT/s" if speed else "", sep=" ")


def driver_text(d):
    """(text, css class) describing the driver of a device."""
    if not d["driver"]:
        return _("No driver in use"), "warning" if d["kind"] in ("graphics", "network", "wifi") else "dim-label"
    return join(d["driver"], _("included in the kernel") if d["in_kernel"] else d["driver_version"],
                _("proprietary") if d["proprietary"] else ""), "dim-label"


# ------------------------------------------------------------------ the data
# Each section is (icon, colour, caption, title, [(label, value)], [(label, value text, fraction)]).
# It is plain data, used for the cards and for the text report alike.
def sections(info, monitors):
    def section(*args):
        icon, colour, caption, title, rows = args[:5]
        out.append((icon, colour, caption, title, [(k, str(v)) for k, v in rows if v], list(args[5:]) and args[5]))
    out = []
    o, c, cpu, mem = (info.get(k) or {} for k in ("os", "computer", "cpu", "memory"))
    if o:
        secure = {True: _("On"), False: _("Off")}.get(o["secure_boot"])
        session = {"wayland": "Wayland", "x11": "X11"}.get(o["session"], "")
        section("computer-symbolic", "blue", _("Operating system"), o["name"], [
            (_("Desktop"), join(o["desktop"], session)), (_("Kernel"), f"Linux {o['kernel']}"),
            (_("Architecture"), o["arch"]), (_("Computer name"), o["hostname"]), (_("Installed"), date(o["installed"])),
            (_("Firmware"), o["boot"]), (_("Secure Boot"), secure)])
    if cpu:
        section("cp-cpu-symbolic", "orange", _("Processor"), cpu["name"] or _("Unknown"), [
            (_("Cores"), cpu["cores"] or cpu["threads"]), (_("Threads"), cpu["threads"]),
            (_("Maximum speed"), f"{number(cpu['max_mhz'] / 1000, 2)} GHz" if cpu["max_mhz"] else ""),
            (_("L3 cache"), f"{cpu['l3'] // 1024**2} MB" if cpu["l3"] else ""),
            (_("Virtualization"), _("Supported") if cpu["virtualization"] else "")])
    for g in info.get("gpus") or []:
        section("cp-gpu-symbolic", "green", _("Graphics"), join(g["vendor"], g["name"], sep=" "), [
            (_("Video memory"), ram(g["vram"]) if g["vram"] else ""), (_("Driver"), driver_text(g)[0]),
            ("Mesa", g["mesa"])])
    if mem:
        modules = mem["modules"]
        installed = sum(m["size"] for m in modules)
        section("cp-memory-symbolic", "purple", _("Memory"), memory_summary(modules) or ram(mem["total"]), [
            (_("Installed memory"), ram(installed) if installed else ""), (_("Usable"), ram(mem["total"])),
            (_("Slots in use"), _("{used} of {total}").format(used=len(modules), total=mem["slots"])
             if modules and mem["slots"] else "")]
            + [(m["slot"] or _("Module"), join(ram(m["size"]), m["vendor"], m["part"])) for m in modules])
    if c.get("board") or c.get("bios_version"):
        section("cp-board-symbolic", "teal", _("Motherboard"), join(c["board_vendor"], c["board"], sep=" "), [
            (_("Revision"), c["board_version"]), (_("Firmware version"), c["bios_version"]),
            (_("Firmware date"), c["bios_date"]), (_("Firmware maker"), c["bios_vendor"])])
    if monitors:
        section("cp-display-symbolic", "pink", _("Displays"),
                ngettext("{n} display", "{n} displays", len(monitors)).format(n=len(monitors)), monitors)
    if info.get("disks"):
        bars = [(f["mount"], _("{free} free of {total}").format(free=size(f["free"]), total=size(f["total"])),
                 f["used"] / max(1, f["used"] + f["free"])) for f in info.get("filesystems") or []
                if f["total"] >= 3 * 10**9]  # not the small boot partitions
        section("drive-harddisk-symbolic", "red", _("Storage"), size(sum(d["size"] for d in info["disks"])), [
            (d["model"] or d["device"], join(size(d["size"]), _(DISK_KINDS[d["kind"]]))) for d in info["disks"]], bars)
    if info.get("network"):
        def state(n):
            speed = f"{number(n['speed'] / 1000, 1 if n['speed'] % 1000 else 0)} Gbit/s" if n["speed"] >= 1000 else f"{n['speed']} Mbit/s" if n["speed"] else ""
            return join(n["name"], join(_("Connected"), speed, sep=", ") if n["up"] else _("Not connected"))
        section("network-workgroup-symbolic", "blue", _("Network"),
                ngettext("{n} adapter", "{n} adapters", len(info["network"])).format(n=len(info["network"])),
                [(join(_("Wi-Fi") if n["wifi"] else _("Wired"), f"({n['interface']})", sep=" "), state(n))
                 for n in info["network"]])
    for b in info.get("batteries") or []:
        section("cp-battery-symbolic", "green", _("Battery"), f"{b['percent']} %", [
            (_("Status"), _(BATTERY_STATUS.get(b["status"], b["status"]))), (_("Model"), b["name"]),
            (_("Health"), f"{b['health']} %" if b["health"] else ""), (_("Charge cycles"), b["cycles"])])
    return out


def report(info, monitors):
    """Plain text for a forum post or bug report. Leaves out the names that the user chose: of the computer and of their folders."""
    lines = []
    for _icon, _colour, caption, title, rows, bars in sections(info, monitors):
        lines += ["", f"{caption}: {title}"]
        lines += [f"  {k}: {v}" for k, v in rows if k != _("Computer name")]
        lines += [f"  {public_folder(k)}: {v}" for k, v, _fraction in bars or []]
    lines += ["", _("Drivers") + ":"]
    lines += [f"  {_(DEVICE_KINDS[d['kind']][1])}: {join(d['vendor'], d['name'], sep=' ')} – {driver_text(d)[0]}"
              for d in sorted_devices(info)]
    return "\n".join(lines).strip()


def public_folder(path):
    """Where a file system is mounted, without names that may say who the user is: /run/media/anna/Photos → /run/media/…"""
    for top in ("/run/media", "/media", "/mnt", "/home", "/var/home"):
        if path.startswith(top + "/"):
            return top + "/…"
    return path


def sorted_devices(info):
    return sorted(info["devices"], key=lambda d: (list(DEVICE_KINDS).index(d["kind"]), d["slot"]))


def connected_monitors():
    """[(name, "2560 × 1440 · 144 Hz · 27″")]"""
    out = []
    monitors = Gdk.Display.get_default().get_monitors()
    for i in range(monitors.get_n_items()):
        m = monitors.get_item(i)
        g = m.get_geometry()
        scale = m.get_scale() if hasattr(m, "get_scale") else m.get_scale_factor()
        inches = (m.get_width_mm()**2 + m.get_height_mm()**2) ** 0.5 / 25.4
        out.append((join(m.get_manufacturer(), m.get_model(), sep=" ") or m.get_connector() or _("Display"),
                    join(f"{round(g.width * scale)} × {round(g.height * scale)}",
                         f"{m.get_refresh_rate() / 1000:.0f} Hz" if m.get_refresh_rate() else "",
                         f"{inches:.0f}″" if inches > 5 else "",
                         f"{scale * 100:.0f} %" if scale != 1 else "")))
    return out


# ------------------------------------------------------------------- widgets
def label(text, *classes, **props):
    lbl = Gtk.Label(label=text, xalign=0, **props)
    for c in classes:
        lbl.add_css_class(c)
    return lbl


def tile(icon, colour):
    """An icon on a rounded, coloured square."""
    img = Gtk.Image(icon_name=icon, pixel_size=20, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    img.add_css_class("info-tile")
    img.add_css_class(f"tile-{colour}")
    return img


def bar(fraction):
    b = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True)
    b.add_css_class("info-bar")
    set_bar(b, fraction)
    return b


def set_bar(b, fraction):
    b.set_fraction(max(0.0, min(1.0, fraction)))
    (b.add_css_class if fraction >= 0.9 else b.remove_css_class)("full")


def card(section):
    icon, colour, caption, title, rows, bars = section
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    box.add_css_class("info-card")
    head = Gtk.Box(spacing=12)
    head.append(tile(icon, colour))
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
    text.append(label(caption, "info-caption"))
    text.append(label(title, "info-title", wrap=True, selectable=True, wrap_mode=Pango.WrapMode.WORD_CHAR))
    head.append(text)
    box.append(head)
    if rows:
        grid = Gtk.Grid(column_spacing=18, row_spacing=7)
        for i, (key, value) in enumerate(rows):
            grid.attach(label(key, "info-key", wrap=True, valign=Gtk.Align.START, max_width_chars=22,
                              wrap_mode=Pango.WrapMode.WORD_CHAR), 0, i, 1, 1)
            grid.attach(label(value, "info-value", wrap=True, selectable=True, hexpand=True,
                              wrap_mode=Pango.WrapMode.WORD_CHAR), 1, i, 1, 1)
        box.append(grid)
    for name, value, fraction in bars or []:
        line = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        top = Gtk.Box(spacing=12)
        top.append(label(name, "info-value", ellipsize=Pango.EllipsizeMode.MIDDLE, hexpand=True))
        top.append(label(value, "info-key"))
        line.append(top)
        line.append(bar(fraction))
        box.append(line)
    return box


class Meter(Gtk.Box):
    """One live reading: caption, big number, bar and a line of detail."""

    def __init__(self, icon, colour, caption):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("info-card")
        self.add_css_class("meter")
        head = Gtk.Box(spacing=8)
        img = Gtk.Image(icon_name=icon)
        img.add_css_class(f"text-{colour}")
        head.append(img)
        head.append(label(caption, "info-caption", ellipsize=Pango.EllipsizeMode.END))
        self.value = label("—", "meter-value")
        self.bar = bar(0)
        self.bar.add_css_class(f"bar-{colour}")
        self.detail = label(" ", "info-key", ellipsize=Pango.EllipsizeMode.END)
        for w in (head, self.value, self.bar, self.detail):
            self.append(w)

    def show(self, percent, detail):
        if percent is not None:
            self.value.set_label(f"{percent:.0f} %")
            set_bar(self.bar, percent / 100)
        self.detail.set_label(detail or " ")


class SystemWindow(Adw.Window):
    def __init__(self, parent):
        super().__init__(title=_("System Information"), transient_for=parent, destroy_with_parent=True,
                         default_width=980, default_height=780, width_request=400, height_request=420)
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Refresh"))
        self.refresh_btn.connect("clicked", lambda *_a: self.load())
        self.copy_btn = Gtk.Button(sensitive=False, tooltip_text=_("Copy as text, for example to ask for help. "
                                                                   "The names of your computer and your folders are left out."),
                                   child=Adw.ButtonContent(icon_name="edit-copy-symbolic", label=_("Copy System Report"),
                                                           can_shrink=True))
        self.copy_btn.connect("clicked", lambda *_a: self.copy())
        header.pack_start(self.refresh_btn)
        header.pack_end(self.copy_btn)
        view.add_top_bar(header)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        loading = Adw.StatusPage(title=_("Looking at your computer…"))
        loading.set_child(Adw.Spinner(width_request=48, height_request=48))
        self.error = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("Couldn’t read the system information"))
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(loading, "loading")
        self.stack.add_named(self.error, "error")
        self.stack.add_named(self.scroll, "content")
        view.set_content(self.stack)
        self.toasts.set_child(view)

        # The two columns of cards become one when the window is narrow.
        self.columns = Gtk.Grid(column_spacing=14, row_spacing=14, column_homogeneous=True)
        self.sides = []
        self.narrow = False
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 720sp"))
        narrow.connect("apply", lambda *_a: self._set_narrow(True))
        narrow.connect("unapply", lambda *_a: self._set_narrow(False))
        self.add_breakpoint(narrow)

        keys = Gtk.ShortcutController()
        for trigger, action in (("Escape|<Primary>w", self.close), ("F5|<Primary>r", self.load)):
            keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(trigger),
                                               Gtk.CallbackAction.new(lambda *_a, run=action: run() or True)))
        self.add_controller(keys)

        self.info = None
        self.live = None
        self.meters = {}
        self.nvidia = set()
        self.nvidia_busy = False
        self.closed = False
        self.timer = GLib.timeout_add_seconds(REFRESH_SECONDS, self._tick)
        self.connect("close-request", self._on_close)
        self.load()

    def _on_close(self, *_a):
        self.closed = True
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        return False

    def _set_narrow(self, on):
        self.narrow = on
        for side in self.sides:
            self.columns.remove(side)
        self._place_sides()

    def _place_sides(self):
        for i, side in enumerate(self.sides):
            self.columns.attach(side, 0 if self.narrow else i, i if self.narrow else 0, 1, 1)

    # ------------------------------------------------------------- loading
    def load(self):
        if not self.refresh_btn.get_sensitive():
            return  # already loading
        self.refresh_btn.set_sensitive(False)
        if self.info is None:
            self.stack.set_visible_child_name("loading")
        session = live.current_session()
        in_background(lambda: backend.system_info(session), self._loaded)

    def _loaded(self, info, err):
        if self.closed:
            return
        self.refresh_btn.set_sensitive(True)
        if err:
            self.error.set_description(GLib.markup_escape_text(err[-600:]))
            self.stack.set_visible_child_name("error")
            return
        self.info = info
        gpus = info["gpus"] or []
        self.nvidia = {g["slot"] for g in gpus if g["driver"] == "nvidia"}
        self.live = live.Live([g["slot"] for g in gpus])
        self._build()
        self.copy_btn.set_sensitive(True)
        self.stack.set_visible_child_name("content")
        self._tick()

    def _build(self):
        info = self.info
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=8, margin_bottom=28,
                       margin_start=16, margin_end=16)
        page.append(self._hero())

        self.meters = {"cpu": Meter("cp-cpu-symbolic", "orange", _("Processor")),
                       "memory": Meter("cp-memory-symbolic", "purple", _("Memory"))}
        for g in info["gpus"] or []:
            reading = self.live.gpu(g["slot"])
            if g["slot"] in self.nvidia or reading["load"] is not None or reading["vram_used"] is not None:
                self.meters[g["slot"]] = Meter("cp-gpu-symbolic", "green", g["name"])
        disk = next((f for f in info["filesystems"] or [] if f["mount"] == "/"), None) \
            or next(iter(info["filesystems"] or []), None)
        if disk:
            m = self.meters["disk"] = Meter("drive-harddisk-symbolic", "red",
                                            _("System disk") if disk["mount"] == "/" else disk["mount"])
            m.show(100 * disk["used"] / max(1, disk["used"] + disk["free"]),
                   _("{free} free of {total}").format(free=size(disk["free"]), total=size(disk["total"])))
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=14, row_spacing=14,
                           min_children_per_line=2, max_children_per_line=max(2, min(4, len(self.meters))))
        flow.add_css_class("info-flow")
        for m in self.meters.values():
            flow.append(Gtk.FlowBoxChild(child=m, focusable=False))
        page.append(flow)

        # Always put the next card into the shorter column, measured in lines of text.
        old = self.columns.get_parent()
        if old:
            old.remove(self.columns)
        for side in self.sides:
            self.columns.remove(side)
        sides = self.sides = [Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14) for _i in range(2)]
        heights = [0, 0]
        for s in sections(info, connected_monitors()):
            i = 0 if heights[0] <= heights[1] else 1
            sides[i].append(card(s))
            heights[i] += 3 + sum(1 + len(v) // 34 for _k, v in s[4]) + 2 * len(s[5] or [])
        self._place_sides()
        page.append(self.columns)
        if info["devices"]:
            page.append(self._drivers())

        position = self.scroll.get_vadjustment().get_value()
        self.scroll.set_child(Adw.Clamp(child=page, maximum_size=1060, tightening_threshold=800))
        if position:  # refreshing shouldn't jump back to the top
            GLib.idle_add(lambda: self.scroll.get_vadjustment().set_value(position) and False)

    def _hero(self):
        from window import make_texture
        o, c = self.info["os"] or {}, self.info["computer"] or {}
        hero = Gtk.Box(spacing=20)
        hero.add_css_class("info-hero")
        logo = Gtk.Image(pixel_size=72, valign=Gtk.Align.CENTER)
        texture = make_texture(o["icon"]) if o.get("icon") else None
        if texture:
            logo.set_from_paintable(texture)
        else:
            logo.set_from_icon_name("computer-symbolic")
        hero.append(logo)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER, hexpand=True)
        text.append(label(o.get("name") or "Linux", "hero-title", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR))
        text.append(label(join(join(c.get("vendor"), c.get("model"), sep=" "),
                               _(COMPUTER_KINDS[c["kind"]]) if c else ""), "info-model", wrap=True,
                          wrap_mode=Pango.WrapMode.WORD_CHAR))
        self.uptime = label("", "hero-sub")
        text.append(self.uptime)
        hero.append(text)
        return hero

    def _drivers(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=10)
        box.append(label(_("Drivers"), "title-2"))
        lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        lst.add_css_class("boxed-list")
        for d in sorted_devices(self.info):
            icon, kind = DEVICE_KINDS[d["kind"]]
            row = Adw.ActionRow(title=GLib.markup_escape_text(join(d["vendor"], d["name"], sep=" ")), subtitle=_(kind))
            row.add_prefix(Gtk.Image(icon_name=icon))
            text, cls = driver_text(d)
            row.add_suffix(label(text, cls, wrap=True, max_width_chars=40, justify=Gtk.Justification.RIGHT,
                                 natural_wrap_mode=Gtk.NaturalWrapMode.NONE))
            lst.append(row)
        box.append(lst)
        return box

    # -------------------------------------------------------- live readings
    def _tick(self):
        if self.live is None or not self.get_mapped() or (hasattr(self, "is_suspended") and self.is_suspended()):
            return GLib.SOURCE_CONTINUE  # nobody is looking
        self.uptime.set_label(_("Running for {time}").format(time=duration(self.live.uptime())))
        self.meters["cpu"].show(self.live.cpu(), degrees(self.live.cpu_temperature()))
        mem = self.live.memory()
        self.meters["memory"].show(100 * mem["used"] / max(1, mem["total"]),
                                   _("{used} of {total} in use").format(used=ram(mem["used"]), total=ram(mem["total"])))
        for slot in self.live.gpus:
            if slot in self.meters and slot not in self.nvidia:
                self._show_gpu(slot, self.live.gpu(slot))
        if not self.nvidia_busy and any(self.live.awake(s) for s in self.nvidia):
            self.nvidia_busy = True  # one question at a time, however slow the answer is
            threading.Thread(target=self._ask_nvidia, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def _ask_nvidia(self):
        try:
            readings = backend.nvidia_readings()
        except Exception:  # noqa: BLE001 - no reading this time
            readings = {}
        GLib.idle_add(self._nvidia_done, readings)

    def _nvidia_done(self, readings):
        self.nvidia_busy = False
        if not self.closed:
            for slot, reading in readings.items():
                if slot in self.meters:
                    self._show_gpu(slot, reading)
        return GLib.SOURCE_REMOVE

    def _show_gpu(self, slot, reading):
        vram = next((g["vram"] for g in self.info["gpus"] if g["slot"] == slot), 0)
        used = reading["vram_used"]
        self.meters[slot].show(reading["load"], join(
            degrees(reading["temperature"]), f"{ram(used)} / {ram(vram)}" if used is not None and vram else ""))

    def copy(self):
        self.get_clipboard().set(report(self.info, connected_monitors()))
        self.toasts.add_toast(Adw.Toast(use_markup=False, title=_("System report copied. Paste it where you ask for help.")))


def open_window(parent):
    """Show the window; there is at most one per main window."""
    win = getattr(parent, "system_window", None)
    if win is None or win.closed:
        win = parent.system_window = SystemWindow(parent)
    win.present()
