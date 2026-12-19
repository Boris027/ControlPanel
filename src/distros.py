#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Host-side: which distributions and versions can be downloaded for a box right now. Runs like scanner.py.

Nothing here has to be changed for a new release: the versions are read from the servers the images come from. Prints
{"distros": {id: [[version, address], …]}, "failed": [id or "toolbox"]}, the newest version first. What failed is kept as it
was by boxes.py, which also knows the names and the distributions that have only one, always current image.
"""
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from pm.base import download

DAY = 86400
QUAY = "https://quay.io/api/v1/repository"
NAMESPACES = ("toolbx", "toolbx-images")   # images made for this purpose, rebuilt every week
ELSEWHERE = ("ubuntu", "opensuse")         # there is a better source for these
ANY_MANIFEST = {"Accept": ", ".join(f"application/vnd.{t}+json" for t in (
    "oci.image.index.v1", "docker.distribution.manifest.list.v2", "oci.image.manifest.v1", "docker.distribution.manifest.v2"))}


def ask(url):
    return json.loads(download(url))


def number(version):
    """"stream10" -> (10,), "3.24" -> (3, 24), "testing" -> ()"""
    return tuple(int(n) for n in re.findall(r"\d+", version))


def newest_first(versions):
    """Numbers first, then names like "testing"."""
    return sorted(sorted(versions), key=number, reverse=True)


# ------------------------------------------------------------------ Fedora
def fedora():
    """The two supported versions. "latest" is the same image as the last released one; higher numbers aren't finished."""
    base = "https://registry.fedoraproject.org/v2/fedora-toolbox"
    tags = {int(t) for t in ask(f"{base}/tags/list?n=10000")["tags"] if re.fullmatch(r"\d+", t)}

    def manifest(tag):
        return download(f"{base}/manifests/{tag}", ANY_MANIFEST)

    latest = manifest("latest")
    current = next((n for n in sorted(tags, reverse=True)[:5] if manifest(n) == latest), None)
    if current is None:
        raise RuntimeError("No version is the latest one")
    return [[str(n), f"registry.fedoraproject.org/fedora-toolbox:{n}"] for n in (current, current - 1) if n in tags]


# ------------------------------------------------------------------ Ubuntu
def is_lts(version):
    year, month = number(version)
    return month == 4 and year % 2 == 0


def ubuntu_supported(version, today):
    """Is an Ubuntu version still getting updates? 5 years for the long-term ones, otherwise 9 months."""
    year, month = number(version)
    age = (today[0] - 2000 - year) * 12 + today[1] - month
    return 0 <= age <= (60 if is_lts(version) else 9)


def ubuntu(today=None):
    """Ubuntu's own images have a new version on the day of its release (and before: "rolling" is the last released one).
    Those of Toolbx come later, but are complete and set up faster."""
    own = {t["name"]: t.get("digest") for t in
           ask("https://hub.docker.com/v2/repositories/library/ubuntu/tags?page_size=100&ordering=last_updated")["results"]}
    ready = {t["name"] for t in ask(f"{QUAY}/toolbx/ubuntu-toolbox/tag/?limit=100&onlyActiveTags=true")["tags"]}
    found = {v for v in own if re.fullmatch(r"\d\d\.\d\d", v)}
    released = [v for v in found if own.get("rolling") and own[v] == own["rolling"]]
    if not released:
        raise RuntimeError("No version is the last released one")
    versions = [v for v in found | {t for t in ready if re.fullmatch(r"\d\d\.\d\d", t)}
                if number(v) <= number(released[0]) and ubuntu_supported(v, today or time.localtime()[:2])]
    return [[v + (" LTS" if is_lts(v) else ""), f"quay.io/toolbx/ubuntu-toolbox:{v}" if v in ready else f"docker.io/library/ubuntu:{v}"]
            for v in newest_first(versions)]


# ----------------------------------------------------- everything of Toolbx
def toolboxes():
    """{id: repository}; a distribution that is added there appears by itself."""
    out = {}
    for space in NAMESPACES:
        for repo in ask(f"{QUAY}?public=true&namespace={space}")["repositories"]:
            m = re.fullmatch(r"([a-z0-9]+)-toolbox", repo["name"])
            if m and m.group(1) not in ELSEWHERE:
                out.setdefault(m.group(1), f"{space}/{repo['name']}")
    if not out:
        raise RuntimeError("No images were found")
    return out


def maintained(tags, now):
    """The versions that are still rebuilt. Others (too old, or given up) stay on the server, but get no updates.
    Not Alpine's "edge": its packages often don't fit together, and then a box can't be set up."""
    when = {t["name"]: t.get("start_ts", 0) for t in tags
            if re.fullmatch(r"(stream)?\d+(\.\d+)?|latest|testing|unstable", t["name"])}
    newest = max(when.values(), default=0)
    if newest < now - 180 * DAY:
        return []
    fresh = [v for v, ts in when.items() if ts > newest - 45 * DAY]
    return newest_first(v for v in fresh if v != "latest") or fresh


def toolbox(repo):
    tags = ask(f"{QUAY}/{repo}/tag/?limit=100&onlyActiveTags=true")["tags"]
    return [[re.sub(r"^stream", "Stream ", v).capitalize() if v != "latest" else "", f"quay.io/{repo}:{v}"]
            for v in maintained(tags, time.time())]


def main():
    distros, failed = {}, []
    jobs = {"fedora": fedora, "ubuntu": ubuntu}
    try:
        jobs.update({i: (lambda r=repo: toolbox(r)) for i, repo in toolboxes().items() if i not in jobs})
    except Exception as exc:  # noqa: BLE001
        print(f"distros: {exc}", file=sys.stderr)
        failed.append("toolbox")
    with ThreadPoolExecutor(max_workers=6) as pool:
        for name, job in [(n, pool.submit(j)) for n, j in jobs.items()]:
            try:
                distros[name] = job.result()
            except Exception as exc:  # noqa: BLE001
                print(f"distros: {name}: {exc}", file=sys.stderr)
                failed.append(name)
    return {"distros": {n: v for n, v in distros.items() if v}, "failed": failed}


if __name__ == "__main__":
    json.dump(main(), sys.stdout)
