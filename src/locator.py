#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side helper: find where programs live and which user data they left behind.

backend.py prepends PAYLOAD_JSON, a JSON list of {key, source, pkg, name, kind, extra}. Prints
{key: {"install": [{"path", "size", "isdir"}], "data": [...], "run": [terminal commands]}}.
Data matching is deliberately conservative (exact, case-insensitive folder names only), and only folders that
pass is_safe_data_path() are reported. The check has to happen here: the sandboxed UI can't see symlinks.
"""
import json
import os
import sys

from pm import registry
from pm.base import is_safe_data_path, size_of


def entry(path):
    return {"path": path, "size": size_of(path), "isdir": os.path.isdir(path)}


def locate(it):
    m = registry.BY_ID.get(it["source"])
    if m is None:
        return {"install": [], "data": [], "run": []}
    try:
        install = m.install_paths(it)
    except Exception as exc:  # still offer the data folders
        print(f"locator: {it['key']}: {exc}", file=sys.stderr)
        install = []
    try:
        commands = m.run_commands(it)
    except Exception as exc:
        print(f"locator: {it['key']}: {exc}", file=sys.stderr)
        commands = []
    try:
        data = m.data_paths(it)
    except Exception as exc:
        print(f"locator: {it['key']}: {exc}", file=sys.stderr)
        data = []
    return {"install": [entry(p) for p in install if os.path.exists(p)],
            "data": [entry(p) for p in data if os.path.exists(p) and is_safe_data_path(p)],
            "run": commands}


if __name__ == "__main__":
    json.dump({i["key"]: locate(i) for i in json.loads(PAYLOAD_JSON)}, sys.stdout)  # noqa: F821
