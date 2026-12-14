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
src/main.py        application, settings, language switching
src/window.py      the main UI (sidebar, list, dialogs)
src/exchange.py    the Export / Import dialogs
src/updates_ui.py  the Updates section of the main window
src/sysinfo_window.py  the System Information window
src/live.py        its live readings (CPU, memory, temperatures), read inside the sandbox
src/icons/         symbolic icons that icon themes don't have
src/backend.py     runs commands on the host, builds uninstall/install steps, preview, safety checks
src/pm/            one module per package manager (registry.py lists them, base.py has the shared helpers)
src/scanner.py     runs on the HOST: detects managers and inventories them
src/locator.py     runs on the HOST: finds install folders and leftover user data
src/transfer.py    runs on the HOST: writes/reads .cpbackup files
src/updates.py     runs on the HOST: lists available updates
src/sysinfo.py     runs on the HOST: describes the hardware, system and drivers
src/i18n.py        translation loader (reads po/*.po) and settings file
src/style.css      styling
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
- Run all three `python3 tests/test_*.py` files before sending a change; add a test with sample output for new parsers.
- Test with the real thing: `./run-dev.sh`, then try the dialogs. Never confirm an uninstall of something you need.

## Adding a package manager

Each manager is one class in `src/pm/` (see `src/pm/base.py` for the full interface):

1. Subclass `Manager`: set `id`, `label`, `requires` (executables used by the default `detect()`), and implement
   `scan(system)` returning records built with `item(...)`.
2. Removal: set `remove_cmd` (package names are appended) or override `steps(items, data_paths)`; set `root = True`
   if it needs administrator rights (the backend adds `pkexec` for you).
3. Optional: `install_cmd` (so Import can reinstall it; check that `name_re` fits its package names), `scan_unused`,
   `preview_argv` / `parse_preview`, `install_paths` / `data_paths`, `note`, `blurb`.
4. Import it and add it to `MANAGERS` in `src/pm/registry.py`, and add a `.chip-<id>` color in `src/style.css`.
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
ask questions (there is no terminal). Keep `pm/` standard-library only and Python 3.8 compatible: `backend._bundle()`
sends it to the host's Python.

## Pull requests

Describe what changed and how you tested it. Keep changes focused.
