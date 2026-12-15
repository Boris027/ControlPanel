"""The package files that can be opened: how to recognise them, and which package managers can install them."""
import os
import re
from collections import namedtuple

from .base import N_

# `managers`: who can install it, best first. `mime`: its types, the first one is registered by us where the desktop has none.
Format = namedtuple("Format", "id label endings magic managers home mime")

_ARCHIVE = (b"\x28\xb5\x2f\xfd", b"\xfd7zXZ", b"\x1f\x8b", b"BZh")  # zstd, xz, gzip, bzip2

FORMATS = [
    Format("rpm", "RPM", (".rpm",), (b"\xed\xab\xee\xdb",), ("rpm", "zypper", "rpm-ostree"),
           "Fedora, Nobara, RHEL, openSUSE", ("application/x-rpm", "application/x-redhat-package-manager")),
    Format("deb", "DEB", (".deb",), (b"!<arch>\ndebian",), ("apt",), "Debian, Ubuntu, Linux Mint",
           ("application/vnd.debian.binary-package", "application/x-deb")),
    Format("flatpak", "Flatpak", (".flatpak",), (b"flatpak",), ("flatpak",), "", ("application/vnd.flatpak",)),
    Format("flatpakref", "Flatpak", (".flatpakref",), (b"[Flatpak Ref]",), ("flatpak",), "", ("application/vnd.flatpak.ref",)),
    Format("flatpakrepo", N_("Flatpak source"), (".flatpakrepo",), (b"[Flatpak Repo]",), ("flatpak",), "",
           ("application/vnd.flatpak.repo",)),
    Format("appimage", "AppImage", (".appimage",), (b"\x7fELF",), ("appimage",), "",
           ("application/vnd.appimage", "application/x-iso9660-appimage")),
    Format("snap", "Snap", (".snap",), (b"hsqs",), ("snap",), "", ("application/vnd.snap",)),
    Format("pacman", "Pacman", (".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz", ".pkg.tar.bz2"), _ARCHIVE, ("pacman",),
           "Arch Linux, Manjaro, CachyOS", ("application/x-alpm-package",)),
    Format("apk", "APK", (".apk",), (b"\x1f\x8b", b"ADB"), ("apk",), "Alpine Linux, postmarketOS",
           ("application/vnd.android.package-archive",)),
    Format("xbps", "XBPS", (".xbps",), _ARCHIVE, ("xbps",), "Void Linux", ("application/x-xbps-package",)),
    Format("eopkg", "eopkg", (".eopkg",), (b"PK\x03\x04",), ("eopkg",), "Solus", ("application/x-eopkg-package",)),
    Format("slackware", "Slackware", (".txz", ".tgz", ".tlz", ".tbz"), _ARCHIVE + (b"\x5d\x00\x00",), ("slackware",), "Slackware", ()),
]
BY_ID = {f.id: f for f in FORMATS}
ENDINGS = [e for f in FORMATS for e in f.endings]


def mime_types(available):
    """The types to open with this app. Android also uses .apk, and archives of Slackware look like any other."""
    return [t for f in FORMATS if f.id != "apk" or "apk" in available for t in f.mime]


def by_name(path):
    low = path.lower()
    return next((f for f in FORMATS if low.endswith(f.endings)), None)


def recognise(path, start):
    """(format or None, error) of a file. `start`: its first bytes. The content has to fit the name: a download that went
    wrong is often a web page with the name of a package."""
    fmt = by_name(path)
    if fmt is None:  # only contents that can't be anything else
        fmt = next((f for f in FORMATS if f.id in ("rpm", "deb", "flatpak", "flatpakref", "flatpakrepo", "appimage")
                    and start.startswith(f.magic) and (f.id != "appimage" or start[8:10] == b"AI")), None)
        if fmt is None:
            return None, "unknown"
        # Package managers go by the name of a file.
        return fmt, "" if fmt.id in ("appimage", "flatpak", "flatpakref", "flatpakrepo") else "name"
    if fmt.id == "apk" and start.startswith(b"PK"):
        return fmt, "android"
    return (fmt, "") if start.lstrip(b"\xef\xbb\xbf\r\n").startswith(fmt.magic) else (fmt, "damaged")


def program_name(path):
    """"hello" from "hello-2.1-3.x86_64.rpm": only used to search for a file that this system can't install."""
    name = os.path.basename(path)
    ending = next((e for e in ENDINGS if name.lower().endswith(e)), "")
    name = name[:len(name) - len(ending)] if ending else name
    return re.split(r"[-_ ]v?\d|_|-(?:x86|amd64|linux|setup|latest)", name, flags=re.I)[0] or name
