# Architecture and safety design

## Big picture

```
┌────────────── Flatpak sandbox ─────────────┐        ┌────────────── host ───────────────┐
│ GTK4/libadwaita UI  (window.py, main.py)   │        │ scanner.py   inventory (JSON)     │
│ backend.py ── flatpak-spawn --host ──────────────►  │ locator.py   folders + user data  │
│ pm/ (manager plugins) + i18n.py            │        │ package managers / pkexec / rm    │
└────────────────────────────────────────────┘        └───────────────────────────────────┘
```

The UI is sandboxed and never touches host files directly. Anything that needs the host is a command run
through `flatpak-spawn --host` (when the app is run from source, the same commands run directly).

## Package-manager plugins (`src/pm/`)

Every package manager is a `Manager` subclass (`pm/base.py`) registered in `pm/registry.py`:

| Concern | Methods | Runs |
|---|---|---|
| Detection | `detect(system)` (default: any of `requires` on the extended PATH) | host |
| Inventory | `scan(system)`, `scan_unused(items, system)` | host |
| Locations | `install_paths(item)`, `data_paths(item)` | host |
| Removal | `steps(items, data_paths)` → `[(argv, items)]`, `needs_root(items)`, `refused(output)` | UI |
| Updates | `check_updates(system, fresh)`, `restart_pending()` | host |
| Updating | `can_pick(system)`, `update_steps(items, everything, system)`, `needs_restart(items, output)` | UI |
| Installing | `can_install(entry)`, `install_steps(entries, system)` → `[(command, names, entries)]` | UI |
| Preview | `preview_argv(items)`, `parse_preview(text)` | UI, command runs on the host |

Methods in the "UI" rows must be pure: in the Flatpak they run inside the sandbox and can't look at the host. If one
needs a fact about the host, `scan()` stores it in the `system` dict (for example `npm_root`, `nix_env`).

`base.distro_info()` reads os-release and derives a family (debian, rpm, arch, suse, alpine, void, gentoo, solus,
nix, slackware, guix) plus an `immutable` flag. Detection is per manager, never per distribution, so a machine
with e.g. APT + Flatpak + Homebrew + Nix shows all four. The search PATH is extended with the usual user-level
locations (`~/.cargo/bin`, `~/.nix-profile/bin`, Linuxbrew, Guix, Volta, nvm…).

Two managers can sit on the same database: RPM (DNF) and Zypper both read `rpm`, so exactly one is enabled
(Zypper on openSUSE, DNF elsewhere); on ostree systems rpm-ostree replaces DNF. AUR packages are the
"foreign" subset of the pacman database and move to their own section when an AUR helper is installed.

## Running commands on the host

`backend._run()` is the only way commands are run and waited for. A small shell wrapper on the host sets the
environment, because `flatpak-spawn` doesn't forward the app's own:

- `PATH` is extended with the one the scanner found, so per-user tools work from a desktop session.
- `LC_ALL=C.UTF-8` and an empty `LANGUAGE` keep output untranslated; otherwise parsing fails on non-English systems.
- There is no stdin, so a command that asks a question fails instead of hanging forever.

## Scanning

`backend.scan()` builds one script (`pm/*.py` + `scanner.py`, see `backend._bundle`), pipes it into the host's
`python3 -` and reads one JSON document back: `{system, managers, items, errors}`.

Each manager gets its own thread that lists its programs and then its unused dependencies, so a scan takes about as
long as the slowest manager. One that fails is reported in `errors` without hiding the others. *Apps* are packages
that own a visible menu launcher (`.desktop`), read from the package database where possible; the rest are "System
packages". Icons are embedded as base64, so the sandbox needs no filesystem permissions.

The window keeps the list in a `Gio.ListStore` behind a filter and a sorter. Both run for every program on each
keystroke, so they only use values prepared in advance (`search_text`, `sort_name`, the section's predicate).
Switching the language hands the scanned programs to the new window instead of scanning again.

## Uninstalling

`backend.build_steps()` asks each manager for its commands, grouped into as few password prompts as possible, and
prefixes `pkexec` where root is needed (unless the app already runs as root).

- Before removal, the dialog runs the manager's dry run where one exists (`dnf remove --assumeno`,
  `apt-get -s remove`, `pacman -Rsp`…). If a *protected* package would go too, the button stays disabled.
- Options that delete data (`flatpak --delete-data`, `snap --purge`) affect a whole command, so programs whose data
  must stay are removed by a separate command.
- Some tools exit successfully without removing anything; `refused()` recognises that.
- Leftover data is deleted last, and only for programs that were really removed.

## Updates

Optional, setting `updates`. `updates_ui.py` is the part of the main window that deals with them (a mixin);
`updates.py` runs on the host and asks every manager in parallel, like the scanner.

- **Checking changes nothing and needs no root.** Where new package lists can only be downloaded as root, the manager
  has a `refresh_cmd`, which runs only when the user presses *Check for Updates*.
- A check that fails raises (`base.query()`), so the app never says "up to date" when it doesn't know.
- The section is only offered if a detected manager has `updates_os`, i.e. the operating system itself can be updated
  (`backend.can_update_os()`); Flatpak or Homebrew alone are not enough.
- `can_pick()` is false where partial updates break a system. `backend.complete_selection()` then adds the rest
  before the confirmation is shown.
- Nobara's own `nobara-sync` is used instead of `dnf` when present: it stages core packages and reports if a restart is
  needed. Container-based images (Bazzite…) are compared with the registry through `skopeo`, because
  `rpm-ostree upgrade --check` isn't reliable for them.
- `run_step(step, on_line)` streams the output. Suspend and logout are inhibited and the window stays open meanwhile.

Updates are `Program` objects of kind `update`, linked to the installed program for its name and icon.

## Export / import

`transfer.py` (host) writes a gzip'd tar, readable only by the user:

```
manifest.json                       first, so a large file opens instantly
data/<n>/<path below $HOME>         data of entry n, if requested (without caches)
files/<n>/<name>.AppImage           the program itself
```

Hard-linked files are stored in full, unreadable ones are skipped and counted, and the archive is written to a
`.part` file that is renamed when complete. In the Flatpak the file chooser returns a document-portal path;
`real_path()` asks the portal for the real location.

Importing installs each manager's programs in one transaction and, if that fails, retries one by one, so a single
unknown package doesn't block the rest. A program's data is restored unless its installation just failed.

**A `.cpbackup` is untrusted input.** Its names end up in commands that run as root, so:

- Names must match the manager's `name_re`: no options (`--setopt=…`), local files, URLs, or shell characters.
- Data is only written below a folder that is listed for that entry *and* passes `is_safe_data_path()`. `..`, hard
  links and special files are skipped. Existing links can't lead out of the folder, and links from the archive are
  created last, only if they point inside it.
- Files are written next to their destination and swapped in, so nothing is left half-written.

This stops a file from reaching outside its programs' folders. It can't make a malicious file harmless: whoever wrote
it still chooses which packages are installed and what settings they start with.

## System information

`sysinfo_window.py` combines two sources:

- `sysinfo.py` runs once on the **host** (and again on refresh), because the sandbox can't see the host's os-release,
  firmware or kernel modules. It needs no root: it reads `/sys`, `/proc`, `pci.ids` and a few tools (`udevadm`,
  `nvidia-smi`). Its parts run in parallel; one that fails is `None` and listed in `errors`.
- `live.py` runs in the **app** every two seconds while the window is visible. `/proc` and most of `/sys` are readable
  in the sandbox, so this starts no processes. Only NVIDIA needs `nvidia-smi`: one call at a time, and never while the
  card is powered down.

`sections()` turns the facts into plain data that both the cards and the copied report use, so they can't disagree.
Serial numbers, MAC and IP addresses are deliberately not collected.

## Safety rules for deleting user data

`pm.base.is_safe_data_path()` decides which folders may be deleted, exported or restored. It is checked on the host,
since the sandbox can't see symlinks there. Below the home directory no part of the path may be a symlink (the home
directory itself may be behind one, as on Silverblue and Bazzite), and it must be one of:

- `~/.config/<x>`, `~/.cache/<x>`, `~/snap/<x>`
- `~/.var/app/<id>`
- `~/.local/share/<x>`, `~/.local/state/<x>`
- `~/.<x>` (a single dot-folder directly in home)

Names that many programs share are always refused: `.ssh`, `.gnupg`, `.mozilla`, `flatpak`, `containers`, `systemd`,
`keyrings`, `fonts`, `.cargo`… (the full list is `_SHARED` in `pm/base.py`).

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
- The multi-distribution support is covered by tests with sample output, not yet by runs on real installations of
  every distribution. Managers without a dry-run (Homebrew, eopkg, Distrobox…) show no dependency preview.
- `pkexec` (polkit) is required for root actions; there is no sudo/doas fallback because they need a terminal.
