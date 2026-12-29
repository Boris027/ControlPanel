# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Looks for updates or installs them for the background service, then exits – so its memory is only used meanwhile.

Usage: worker.py check | refresh | update | auto | boxes
  check    look for updates; never asks for a password (the schedule)
  refresh  the same, but downloads new package lists first, as the user asked for it
  update   look for updates and install all of them
  auto     the same, but only what needs no password (the schedule)
  boxes    update the Distrobox containers (the schedule)
Prints one JSON object per line: {"event": "step", "label"} … and at the end {"event": "done", …}. The result is also
stored in the file that the window reads (state.py).
"""
import json
import sys
import time
from types import SimpleNamespace

import backend
import boxes
import i18n
import state


def say(event, **fields):
    print(json.dumps(dict(fields, event=event)), flush=True)


def check(fresh):
    """Scan and look for updates. Returns the stored data, or None if this system can't be updated."""
    backend.scan()
    if not backend.can_update_os():
        return None
    refused = {}
    if fresh:
        for step in backend.build_refresh_steps():
            result = backend.run_step(step)
            if not result.ok:
                refused[step.label] = result.output
    old = state.load()
    data = backend.check_updates(fresh)
    # A manager that couldn't be asked keeps what was known about it.
    updates = [state.record(u) for u in data["updates"]] + [u for u in old["updates"] if u["source"] in data["errors"]]
    state.save(time=time.time(), updates=updates, errors=data["errors"], restart=old["restart"] or data["restart"],
               system=backend.SYSTEM.get("pretty", ""))
    return dict(state.load(), refused=refused)


def install(data, silent=False):
    """Install all updates in `data`, or only those that need no password.
    Firmware is left for the window, which explains first what to mind. Returns (number installed, error texts, restart needed)."""
    updates = [SimpleNamespace(**u) for u in data["updates"]]
    items = backend.complete_selection(updates, updates)
    items = [i for i in items if not backend.registry.BY_ID[i.source].by_hand]
    steps = [s for s in backend.build_update_steps(items, updates) if not silent or backend.is_silent(s)]
    results = []
    for number, step in enumerate(steps, 1):
        say("step", label=step.label, number=number, total=len(steps))
        results.append(backend.run_step(step))
    done = {i.key for r in results for i in r.done}
    restart = data["restart"] or any(backend.needs_restart(r) for r in results)
    state.save(updates=[u for u in data["updates"] if u["key"] not in done], restart=restart, installed=time.time())
    return len(done), [f"{r.step.label}: {r.output[-1500:]}" for r in results if not r.ok], restart


def update_boxes():
    done, failed = boxes.update_all(lambda name: say("step", label=name))
    state.save(boxes=time.time())
    return done, failed


def offline():
    """No network? Then scheduled work can wait. (2: the name wasn't found; a system without getent counts as online.)"""
    return backend.run_on_host(["getent", "hosts", "quay.io"], timeout=60).returncode == 2


def main(mode):
    if mode not in ("check", "refresh", "update", "auto", "boxes"):
        sys.exit(__doc__)
    lock = None
    settings = i18n.load_settings()
    try:
        if mode in ("update", "auto", "boxes"):
            lock = state.install_lock()
            if lock is None:
                return say("done", busy=True)
        if mode in ("auto", "boxes") and offline():
            return say("done", busy=True)
        if mode == "boxes":
            done, failed = update_boxes()
            return say("done", boxes=done, failed=failed)
        data = check(fresh=mode in ("refresh", "update"))
        if data is None:
            return say("done", unsupported=True)
        count = sum(1 for u in data["updates"] if not u["protected"])
        if mode not in ("update", "auto"):
            return say("done", count=count, errors=data["errors"])
        installed, failed, restart = install(data, silent=mode == "auto") if count else (0, [], data["restart"])
        done = 0
        if mode == "auto":
            state.save(auto=time.time())
        elif settings.get("boxes"):
            done, problems = update_boxes()
            failed = failed + problems
        left = sum(1 for u in state.load()["updates"] if not u["protected"])
        say("done", installed=installed, failed=failed, restart=restart, errors=data["errors"], count=left, boxes=done,
            by_hand=sum(1 for u in state.load()["updates"] if backend.registry.BY_ID[u["source"]].by_hand))
    except Exception as exc:  # noqa: BLE001 - shown by the service
        if mode in ("auto", "boxes"):
            state.save(**{mode: time.time()})  # tell the user once, not every half hour
        say("done", error=str(exc) or type(exc).__name__)
    finally:
        if lock:
            lock.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
