#!/usr/bin/env python3
"""Host-side: find out what a package file (.rpm, .deb, .flatpak, .AppImage…) is and what installing it would change.

backend.py prepends PAYLOAD_JSON, {"path"}. Prints {"path": real path, "format", "manager", "system", "managers",
"info": base.file_info()}. `manager` is None if nothing on this system can install it. Nothing is changed, and nothing from
the file is run.
"""
import json
import os
import sys

from pm import formats, registry
from pm.base import distro_info, file_info, real_path


def describe(path, system, managers):
    """(format or None, manager or None, info)"""
    name = os.path.basename(path)
    try:
        with open(path, "rb") as f:
            start = f.read(64)
    except OSError as exc:
        return None, None, file_info(name, error="unreadable", detail=str(exc))
    fmt, error = formats.recognise(path, start)
    ids = [m.id for m in managers]
    if fmt and fmt.id == "slackware" and "slackware" not in ids:
        fmt, error = None, "unknown"  # looks like any other archive
    if error:
        return fmt, None, file_info(name, title=formats.program_name(path), error=error)
    # AppImages need no package manager, so it is only "detected" once there is one.
    manager = next((registry.BY_ID[i] for i in fmt.managers if i in ids or i == "appimage"), None)
    if manager is None:
        return fmt, None, file_info(formats.program_name(path), error="foreign" if fmt.home else "no_tool")
    try:
        return fmt, manager, manager.inspect_file(path, fmt.id, system)
    except Exception as exc:  # noqa: BLE001 - shown to the user
        return fmt, manager, file_info(name, error="failed", detail=f"{type(exc).__name__}: {exc}")


def main():
    system = distro_info()
    managers = registry.detect(system)
    path = os.path.abspath(real_path(json.loads(PAYLOAD_JSON)["path"]))  # noqa: F821
    fmt, manager, info = describe(path, system, managers)
    json.dump({"path": path, "format": fmt and fmt.id, "manager": manager and manager.id, "system": system,
               "managers": [m.id for m in managers], "info": info}, sys.stdout)


if __name__ == "__main__":
    main()
