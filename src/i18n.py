# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tiny gettext-style translation layer.

Translations live in plain `.po` files (see ../po). They are parsed at start-up, so there is no
compile step and the language can be switched while the app is running.
"""
import json
import os

from gi.repository import GLib

_HERE = os.path.dirname(os.path.abspath(__file__))

# (code, name written in that language) – the picker shows each language in its own tongue.
LANGUAGES = [
    ("en", "English"),
    ("es", "Español"),
    ("fr", "Français"),
    ("de", "Deutsch"),
    ("it", "Italiano"),
    ("pt_BR", "Português (Brasil)"),
    ("ru", "Русский"),
]

_catalog = {}


def _po_dir():
    for cand in (os.path.join(_HERE, "po"), os.path.join(_HERE, "..", "po")):
        if os.path.isdir(cand):
            return cand
    return None


def _unquote(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        s = s[1:-1]
    return (s.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"').replace("\\\\", "\\"))


def parse_po(path):
    """Return {msgid: msgstr} for every translated, non-fuzzy entry."""
    result, msgid, msgstr, field, fuzzy = {}, None, None, None, False

    def flush():
        if msgid and msgstr and not fuzzy:
            result[msgid] = msgstr

    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if line.startswith("#,") and "fuzzy" in line:
                fuzzy = True
            elif line.startswith("msgid "):
                flush()
                msgid, msgstr, field = _unquote(line[6:]), "", "id"
            elif line.startswith("msgstr "):
                msgstr, field = _unquote(line[7:]), "str"
            elif line.startswith('"'):
                if field == "id":
                    msgid += _unquote(line)
                elif field == "str":
                    msgstr += _unquote(line)
            elif not line:
                flush()
                msgid, msgstr, field, fuzzy = None, None, None, False
        flush()
    return result


def system_language():
    """Best supported language for the desktop's locale, else English."""
    supported = {c for c, _n in LANGUAGES}
    for name in GLib.get_language_names():
        base = name.split(".")[0].split("@")[0]
        if base in supported:
            return base
        if base.split("_")[0] in supported:
            return base.split("_")[0]
    return "en"


def set_language(code):
    """Load a language. `code` is a LANGUAGES code or 'system'."""
    global _catalog
    resolved = system_language() if code in (None, "", "system") else code
    _catalog = {}
    d = _po_dir()
    if d and resolved != "en":
        path = os.path.join(d, f"{resolved}.po")
        if os.path.exists(path):
            try:
                _catalog = parse_po(path)
            except OSError:
                _catalog = {}


def _(msgid):
    return _catalog.get(msgid, msgid)


def N_(msgid):
    """Mark a string for extraction without translating it yet."""
    return msgid


def ngettext(one, other, n):
    return _(one if n == 1 else other)


# ------------------------------------------------------------------ settings
# What is switched on until the user changes it. Every part of the app reads the settings with load_settings().
DEFAULTS = {"updates": True, "install": True, "space": True}


def settings_path():
    return os.path.join(GLib.get_user_config_dir(), "controlpanel", "settings.json")


def load_settings():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    return dict(DEFAULTS, **data) if isinstance(data, dict) else dict(DEFAULTS)


def save_settings(data):
    path = settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(path + ".new", path)  # at once: the background service reads it too
