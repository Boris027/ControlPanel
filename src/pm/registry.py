# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""The list of supported package managers. To add one: write a Manager subclass, import it here, append it."""
import sys

from .appimage import AppImage
from .arch import Aur, Pacman
from .brew import Brew
from .debian import Apt
from .devtools import Cargo, Npm, Pipx, Uv
from .distrobox import Distrobox
from .firmware import Firmware
from .flatpak import Flatpak
from .nix import Guix, Nix
from .others import Apk, Eopkg, Portage, Slackware, Xbps
from .rpmdb import Dnf, RpmOstree, Zypper
from .snap import Snap

# Order = order in the sidebar: distribution packages first, then universal formats, then per-user tools.
MANAGERS = [Dnf(), Zypper(), RpmOstree(), Apt(), Pacman(), Aur(), Apk(), Xbps(), Portage(), Eopkg(), Slackware(),
            Flatpak(), Snap(), AppImage(), Nix(), Guix(), Brew(), Pipx(), Uv(), Cargo(), Npm(), Distrobox(), Firmware()]
BY_ID = {m.id: m for m in MANAGERS}


def detect(system):
    """Managers actually usable on this machine (each detected independently)."""
    found = []
    for m in MANAGERS:
        try:
            if m.detect(system):
                found.append(m)
        except Exception as exc:  # a broken probe must not hide the others
            print(f"detect {m.id} failed: {exc}", file=sys.stderr)
    return found
