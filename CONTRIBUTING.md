# Contributing

Thanks for helping! The project is small and plain Python, so it is easy to get into.

## Setup

```sh
git clone <your fork>
cd <repo>
./run-dev.sh              # run from source
```

You need Python 3, GTK 4 and libadwaita (≥ 1.6) with PyGObject.

## Project layout

```
src/ui/            the WINDOW, a process that ends when it is closed (GTK):
  window.py          sidebar, list, dialogs
  discover_ui.py     Install programs: popular, new, categories, with pages
  install_ui.py      Install programs: searching and installing
  updates_ui.py      the Updates section
  sources_ui.py      the Package sources dialog (Flatpak remotes)
  exchange.py        the Export / Import dialogs
  reset_ui.py        the Reset App dialog (delete a Flatpak's data)
  package_ui.py      opening package files (.rpm, .deb…)
  repair_ui.py       the Repair updates section (Nobara)
  boxes_ui.py        the Distrobox section
  sysinfo_window.py  the System Information window
  icons/, style.css  symbolic icons that icon themes don't have; styling
src/main.py        starts the window: application, settings, language switching
src/service.py     the BACKGROUND SERVICE: tray menu, schedule, notifications (no GTK)
src/tray.py        its icon and menu on D-Bus (StatusNotifierItem)
src/worker.py      short-lived helper of the service: looks for updates or installs them
src/state.py       what window and service share: last check, schedule, installation lock
src/launcher.py    starts window and service independently of each other, and the autostart entry
src/backend.py     runs commands on the host, builds uninstall/install steps, preview, safety checks
src/boxes.py       Distrobox: distributions, names, commands, and the copy of its scripts for the host (no GTK)
src/pm/            one module per package manager (registry.py lists them, base.py has the shared helpers)
src/live.py        live readings for System Information, read inside the sandbox
src/i18n.py        translation loader (reads po/*.po) and settings file
src/scanner.py     runs on the HOST: detects managers and inventories them
src/locator.py     runs on the HOST: finds install folders and leftover user data
src/transfer.py    runs on the HOST: writes/reads .cpbackup files
src/package.py     runs on the HOST: describes a package file and what it needs
src/boxinfo.py     runs on the HOST: lists boxes, deletes their data, opens a terminal in them
src/distros.py     runs on the HOST: looks up the distributions and versions for a new box
src/runner.py      runs on the HOST: starts an installed program
src/filetypes.py   runs on the HOST: which program opens package files
src/updates.py     runs on the HOST: lists available updates
src/search.py      runs on the HOST: searches or browses one package manager for new programs
src/sysinfo.py     runs on the HOST: describes the hardware, system and drivers
tests/             tests that need no real package manager
po/                translations (.pot template + one .po per language)
tools/extract_pot.py   regenerates po/controlpanel.pot and syncs the .po files
```

## Guidelines

- **Every user-visible string** goes through `_("…")` (or `N_("…")` for constants, `ngettext` for plurals).
  Use `{placeholders}` with `.format()`, never f-strings, inside translated strings.
- After adding or changing strings run `python3 tools/extract_pot.py`.
- **Deleting is dangerous.** Anything that removes files must go through the safety checks in
  `pm/base.py` (`is_safe_data_path`) and must be confirmed by the user in a dialog first.
- Keep `scanner.py`, `locator.py` and `pm/` dependency-free (standard library only): they run on the host's Python.
- Run all `python3 tests/test_*.py` files before sending a change; add a test with sample output for new parsers.
- Test with the real thing: `./run-dev.sh`, then try the dialogs. Never confirm an uninstall of something you need.

## Adding a package manager

Each manager is one class in `src/pm/` (see `src/pm/base.py` for the full interface):

1. Subclass `Manager`: set `id`, `label`, `requires` (executables used by the default `detect()`), and implement
   `scan(system)` returning records built with `item(...)`.
2. Removal: set `remove_cmd` (package names are appended) or override `steps(items, data_paths)`; set `root = True`
   if it needs administrator rights (the backend adds `pkexec` for you).
3. Optional: `install_cmd` (so Import can reinstall it; check that `name_re` fits its package names), `scan_unused`,
   `can_search` / `search` (so new programs can be found in *Install programs*),
   `preview_argv` / `parse_preview`, `install_paths` / `data_paths`, `note`, `blurb`.
4. Import it and add it to `MANAGERS` in `src/pm/registry.py`, and add a `.chip-<id>` color in `src/ui/style.css`.
5. Add a test with sample output to `tests/test_managers.py`.

A complete example, for an imaginary tool whose `foo list` prints `name version` lines:

```python
from .base import Manager, N_, item, run


class Foo(Manager):
    id = "foo"
    label = "Foo"
    requires = ("foo",)
    blurb = N_("Programs installed with foo.")
    remove_cmd = ("foo", "remove", "--yes")
    install_cmd = ("foo", "install", "--yes")

    def scan(self, system):
        return [item("foo", name, name, version=version)
                for name, version in (line.split() for line in run(["foo", "list"]).splitlines())]
```

The sidebar section, uninstall dialog, details page, export and import pick it up automatically. Commands must never
ask questions (there is no terminal). Keep `pm/` standard-library only and Python 3.8 compatible: `backend.bundle()`
sends it to the host's Python.

## Pull requests

Describe what changed and how you tested it. Keep changes focused.

## License

Control Panel is under the GNU General Public License, version 3 or later, with the attribution term in `NOTICE`. By contributing, you
agree that your contribution is published under the same terms. New source files start with:

```python
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
```
