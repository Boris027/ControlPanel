#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: which installed packages have a newer version? Prints one JSON document; changes nothing.

Runs like scanner.py. backend.py prepends PAYLOAD_JSON = '{"managers": […], "system": {…}, "fresh": true|false}'.
"fresh" means the user asked: look for news now, even if the package lists were downloaded a while ago.
"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

from pm import registry


def restart_pending():
    """Debian's note, or an update that was prepared (by any tool) and is installed during the next restart."""
    return os.path.exists("/run/reboot-required") or os.path.islink("/system-update")


def check(managers, system, fresh):
    errors = {}

    def one(m):
        try:
            return m.check_updates(system, fresh), m.restart_pending()
        except Exception as exc:  # a failing manager must not hide the others, nor look like "no updates"
            errors[m.id] = str(exc) or type(exc).__name__
            return [], False

    with ThreadPoolExecutor(max_workers=max(1, len(managers))) as pool:
        results = list(pool.map(one, managers))
    return {"updates": [u for updates, _r in results for u in updates], "errors": errors,
            "restart": restart_pending() or any(r for _u, r in results)}


if __name__ == "__main__":
    payload = json.loads(PAYLOAD_JSON)  # noqa: F821
    json.dump(check([registry.BY_ID[i] for i in payload["managers"]], payload["system"], payload["fresh"]), sys.stdout)
