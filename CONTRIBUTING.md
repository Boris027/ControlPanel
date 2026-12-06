# Contributing

Thanks for helping! The project is small and plain Python, so it is easy to get into.

## Setup

```sh
git clone <your fork>
cd <repo>
./run-dev.sh              # run from source
```

You need Python 3, GTK 4 and libadwaita (≥ 1.5) with PyGObject.

## Project layout

```
src/main.py       application, settings, language switching
src/window.py     all the UI (sidebar, list, dialogs)
src/backend.py    runs commands on the host, builds uninstall steps, safety checks
src/scanner.py    runs on the HOST: inventories Flatpak/RPM/Snap/AppImage (+ unused deps)
src/locator.py    runs on the HOST: finds install folders and leftover user data
src/i18n.py       translation loader (reads po/*.po) and settings file
src/style.css     styling
po/               translations (.pot template + one .po per language)
tools/extract_pot.py   regenerates po/controlpanel.pot and syncs the .po files
```

## Guidelines

- **Every user-visible string** goes through `_("…")` (or `N_("…")` for constants, `ngettext` for plurals).
  Use `{placeholders}` with `.format()`, never f-strings, inside translated strings.
- After adding or changing strings run `python3 tools/extract_pot.py`.
- **Deleting is dangerous.** Anything that removes files must go through the safety checks in
  `backend.py` (`is_safe_data_path`) and must be confirmed by the user in a dialog first.
- Keep `scanner.py` and `locator.py` dependency-free (standard library only): they run on the host's Python.
- Test with the real thing: `./run-dev.sh`, then try the dialogs. Never confirm an uninstall of something you need.

## Adding a package manager

1. Add a `scan_<name>()` to `scanner.py` returning dicts in the same shape as the existing ones.
2. Add the uninstall command in `backend.build_steps()`.
3. Teach `locator.py` where its files and data live.
4. Add a category in `window.py` (`CATEGORIES`) and a chip color in `style.css`.

## Pull requests

Describe what changed and how you tested it. Keep changes focused.
