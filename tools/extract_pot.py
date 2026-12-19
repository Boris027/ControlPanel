#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Regenerate po/controlpanel.pot from the source, and sync every po/*.po with it.

Usage: python3 tools/extract_pot.py
New strings are appended to each .po file with an empty msgstr (= untranslated);
strings that no longer exist in the code are dropped.
"""
import ast
import glob
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PO = os.path.join(ROOT, "po")


def extract():
    found = {}
    for path in sorted(glob.glob(os.path.join(ROOT, "src", "*.py")) + glob.glob(os.path.join(ROOT, "src", "*", "*.py"))):
        tree = ast.parse(open(path, encoding="utf-8").read())
        rel = os.path.relpath(path, ROOT)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in ("_", "N_") and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                found.setdefault(node.args[0].value, f"{rel}:{node.lineno}")
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ngettext"):
                for a in node.args[:2]:
                    if isinstance(a, ast.Constant) and isinstance(a.value, str):
                        found.setdefault(a.value, f"{rel}:{node.lineno}")
    return found


def quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def unquote(s):
    s = s.strip()[1:-1]
    return s.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")


def read_po(path):
    entries, mid, mstr, field = {}, None, "", None
    for raw in open(path, encoding="utf-8"):
        line = raw.strip()
        if line.startswith("msgid "):
            if mid:
                entries[mid] = mstr
            mid, mstr, field = unquote(line[6:]), "", "id"
        elif line.startswith("msgstr "):
            mstr, field = unquote(line[7:]), "str"
        elif line.startswith('"'):
            if field == "id":
                mid += unquote(line)
            elif field == "str":
                mstr += unquote(line)
    if mid:
        entries[mid] = mstr
    entries.pop("", None)
    return entries


def write_po(path, found, translations, header):
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n")
        for msgid, where in found.items():
            f.write(f"#: {where}\n")
            f.write(f"msgid {quote(msgid)}\n")
            f.write(f"msgstr {quote(translations.get(msgid, ''))}\n\n")


def main():
    found = extract()
    os.makedirs(PO, exist_ok=True)
    pot_header = ('# Control Panel translation template.\n# This file is distributed under the same license as '
                  'the Control Panel package.\nmsgid ""\nmsgstr ""\n"Project-Id-Version: controlpanel\\n"\n'
                  '"Content-Type: text/plain; charset=UTF-8\\n"\n"Content-Transfer-Encoding: 8bit\\n"\n')
    write_po(os.path.join(PO, "controlpanel.pot"), found, {}, pot_header)
    for path in sorted(glob.glob(os.path.join(PO, "*.po"))):
        lang = os.path.splitext(os.path.basename(path))[0]
        old = read_po(path)
        header = (f'# Control Panel – {lang} translation.\nmsgid ""\nmsgstr ""\n"Project-Id-Version: controlpanel\\n"\n'
                  f'"Language: {lang}\\n"\n"Content-Type: text/plain; charset=UTF-8\\n"\n'
                  '"Content-Transfer-Encoding: 8bit\\n"\n')
        write_po(path, found, old, header)
        missing = sum(1 for m in found if not old.get(m))
        print(f"{lang}: {len(found) - missing}/{len(found)} translated")
    print(f"{len(found)} strings in po/controlpanel.pot")


if __name__ == "__main__":
    main()
