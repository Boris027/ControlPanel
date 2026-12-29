#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side scanner.

Runs on the *host* system (through `flatpak-spawn --host` when the app is sandboxed), with the `pm`
package preloaded by backend.py. It identifies the distribution, detects which package managers are
installed (each one independently, user-level ones included), inventories their programs and prints one
JSON document on stdout. Icons are embedded as base64 so the sandboxed UI needs no filesystem access.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from pm import registry
from pm.base import distro_info


def main(request):
    system = distro_info()
    managers = registry.detect(system)
    dnf = registry.BY_ID["rpm"]
    dnf.known = request.get("unneeded")
    errors = {}

    def inventory(m):
        """Programs of one manager followed by its unused dependencies. A failure never hides the others."""
        try:
            items = m.scan(system)
        except Exception as exc:
            errors[m.id] = f"{type(exc).__name__}: {exc}"
            return []
        try:
            # What has a launcher may be used even if no other program needs it: that isn't for us to call unused.
            programs = {"unused:" + i["key"] for i in items if i["kind"] == "app"}
            return items + [u for u in m.scan_unused(items, system) if u["key"] not in programs]
        except Exception as exc:
            errors[m.id] = f"{type(exc).__name__}: {exc}"
            return items

    # The threads mostly wait for external commands, so every manager gets one: a scan takes as long as the slowest.
    with ThreadPoolExecutor(max_workers=max(1, len(managers))) as pool:
        items = [i for batch in pool.map(inventory, managers) for i in batch]
    json.dump({"system": system, "managers": [m.id for m in managers], "items": items, "errors": errors, "unneeded": dnf.known},
              sys.stdout)


if __name__ == "__main__":
    main(json.loads(globals().get("PAYLOAD_JSON") or "{}"))
