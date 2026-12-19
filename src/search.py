#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: which programs does one package manager offer? Prints one JSON document; changes nothing.

Runs like scanner.py. backend.py prepends PAYLOAD_JSON = '{"manager": id, "system": {…}, …}' with either
"words": […] (search) or "section": id, "page": number (one page of its catalogue).
"""
import json
import sys

from pm import registry


def search(manager, system, words=None, section="", page=1):
    m = registry.BY_ID[manager]
    try:
        if words is None:
            results, pages = m.browse(section, page, system)
            return {"results": results, "pages": pages}
        return {"results": m.search(words, system)}
    except Exception as exc:  # must not look like "nothing found"
        return {"results": [], "error": str(exc) or type(exc).__name__}


if __name__ == "__main__":
    json.dump(search(**json.loads(PAYLOAD_JSON)), sys.stdout)  # noqa: F821
