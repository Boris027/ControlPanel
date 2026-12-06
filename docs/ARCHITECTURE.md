# Architecture and safety design

## Big picture

```
┌────────────── Flatpak sandbox ─────────────┐        ┌────────────── host ───────────────┐
│ GTK4/libadwaita UI  (window.py, main.py)   │        │ scanner.py   inventory (JSON)     │
│ backend.py ── flatpak-spawn --host ──────────────►  │ locator.py   folders + user data  │
│ i18n.py (po files) + settings.json         │        │ flatpak / dnf / snap / pkexec / rm│
└────────────────────────────────────────────┘        └───────────────────────────────────┘
```

The UI is sandboxed and never touches host files directly. Anything that needs the host is a command run
through `flatpak-spawn --host` (when the app is run from source, the same commands run directly).

## Scanning

`backend.scan()` sends `scanner.py` to the host's Python (`python3 -c <code>`) and reads one JSON document back:

- **Flatpak**: `flatpak list --app` (all installations) with icons from the export folders.
- **RPM**: every package from `rpm -qa`, flagged as an *app* when it owns a `.desktop` launcher
  (those get the launcher's real name and icon); the rest are "System packages". Packages in
  `/etc/dnf/protected.d`, the running kernel, and a built-in list are flagged *protected*.
- **Snap**: `snap list`, if present.
- **AppImage**: launcher entries in `~/.local/share/applications` whose `Exec=` points to an `.AppImage`,
  plus `~/Applications`, `~/AppImages`, `~/.local/bin`, `~/Downloads`.
- **Unused**: `dnf repoquery --unneeded`, and for Flatpak the list printed by `flatpak uninstall --unused`
  (Flatpak has no dry-run, so the scanner answers "no" to its prompts and only reads the table).

Icons are embedded in the JSON as base64, so the sandbox needs no filesystem permissions.

## Uninstalling

`backend.build_steps()` groups the chosen programs into the fewest commands:

| Source | Command |
|---|---|
| Flatpak | `flatpak uninstall -y --noninteractive --user\|--system [--delete-data] <ids>` |
| RPM | `pkexec dnf remove -y <name.arch …>` (one prompt for the whole batch) |
| Snap | `pkexec snap remove --purge <names>` |
| AppImage | `rm -f -- <appimage, launcher, icon>` |
| Leftover data | `rm -rf -- <folders>` (only after the program was removed successfully) |

Before an RPM removal the confirmation dialog runs `dnf remove --assumeno` (needs no root, changes nothing)
and shows what else would go.

## Safety rules for deleting user data

`backend.is_safe_data_path()` is the gatekeeper for every `rm -rf`. A path is accepted only if, after
resolving symlinks, it is still the same path **and** it is one of:

- `~/.config/<x>`, `~/.cache/<x>`, `~/snap/<x>`
- `~/.var/app/<id>`
- `~/.local/share/<x>`, `~/.local/state/<x>`
- `~/.<x>` (a single dot-folder directly in home), except `.config .local .cache .var .ssh .gnupg .mozilla .pki .steam`

Folders are *offered* by `locator.py` only when their name matches the program (case-insensitively), and
the user must switch on "Also delete app data" and can untick each one. Nothing outside the home directory
is ever deleted this way.

## Translations

`i18n.py` parses `po/<lang>.po` into a dict at start-up. `_()` looks strings up in it. Switching language
rebuilds the window (`ControlPanelApp.switch_language`) so every label is recreated.

## Known limitations

- RPM install-location detection is heuristic (it picks the package's main folder under `/opt`,
  `/usr/lib*`, `/usr/share`).
- Leftover-data matching is name-based and conservative, so some data is missed rather than risking a wrong deletion.
- `dnf` only (no apt/pacman yet). Snap and the Flatpak "unused" parsing were not verified against real output.
