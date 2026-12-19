# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""What the window and the background service share: the last update check, the schedule, and an installation lock.

Both are separate processes (in the Flatpak even separate sandboxes), so they share small files. Each watches the files
for changes. No GTK in here.
"""
import fcntl
import json
import os
import time

from gi.repository import GLib

import i18n
from i18n import N_

INTERVALS = (("daily", N_("Once a day"), 86400), ("weekly", N_("Once a week"), 7 * 86400),
             ("monthly", N_("Once a month"), 30 * 86400), ("manual", N_("Only when I ask"), None))
RETRY = 3600  # after a check in which nothing could be reached
TIMES = ("time", "installed", "auto", "boxes")
RECORD = ("key", "source", "pkg", "name", "summary", "version", "size", "kind", "protected", "extra")


def folder():
    path = os.path.join(GLib.get_user_cache_dir(), "controlpanel")
    os.makedirs(path, exist_ok=True)
    return path


def path():
    return os.path.join(folder(), "updates.json")


# ------------------------------------------------------------- last check
def load():
    """{"time", "updates": records, "errors": {manager: text}, "restart", "system", "installed"} of the last check, and
    when updates were last installed automatically: "auto" (programs) and "boxes" (Distrobox)."""
    data = {}
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        pass
    if not isinstance(data, dict):
        data = {}
    out = {"time": 0, "updates": [], "errors": {}, "restart": False, "system": "", "installed": 0, "auto": 0, "boxes": 0}
    out.update({k: data[k] for k in out if isinstance(data.get(k), (int, float) if k in TIMES else type(out[k]))})
    if out["restart"] and out["time"] < boot_time():
        out["restart"] = False  # it was restarted since
    for k in TIMES:
        if out[k] > time.time() + 300:
            out[k] = 0  # the clock was wrong
    return out


def save(**changes):
    """Change some fields of the stored check."""
    data = load()
    data.update(changes)
    write(path(), json.dumps(data))


def write(target, text):
    """Replace a file at once, so that the other process never reads half of it."""
    temp = f"{target}.{os.getpid()}"
    with open(temp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(temp, target)


def record(p):
    """An update as stored in the file. `p`: an object or a record from check_updates()."""
    return {k: p[k] if isinstance(p, dict) else getattr(p, k) for k in RECORD}


def boot_time():
    try:
        with open("/proc/stat", encoding="ascii") as f:
            return next(int(line.split()[1]) for line in f if line.startswith("btime"))
    except (OSError, StopIteration, ValueError):
        return 0


# --------------------------------------------------------------- schedule
def interval(settings=None):
    value = (i18n.load_settings() if settings is None else settings).get("update_interval")
    return value if value in [i[0] for i in INTERVALS] else "daily"


def next_check(last, chosen, failed=False):
    """When to look for updates again by itself (seconds since 1970), or None for never."""
    seconds = next(s for i, _title, s in INTERVALS if i == chosen)
    return None if seconds is None else last + (RETRY if failed else seconds)


def is_due(data, chosen):
    failed = bool(data["errors"]) and not data["updates"]
    when = next_check(data["time"], chosen, failed)
    return when is not None and time.time() >= when


def auto_interval(settings, what):
    """How often something is updated without being asked: "auto" (programs) or "boxes". None: not at all."""
    chosen = interval(settings) if settings.get("updates") else "manual"
    if what == "auto":
        return chosen if settings.get("auto_update") and chosen != "manual" else None
    return (chosen if chosen != "manual" else "weekly") if settings.get("boxes") and settings.get("box_updates") else None


def is_auto_due(data, settings, what):
    chosen = auto_interval(settings, what)
    return chosen is not None and time.time() >= next_check(data[what], chosen)


# ------------------------------------------------------------------- lock
def install_lock():
    """Held while something is installed or removed. None if the other process holds it. Release it with close()."""
    f = open(os.path.join(folder(), "lock"), "w", encoding="ascii")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None
