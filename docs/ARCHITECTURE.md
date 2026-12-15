# Architecture and safety design

## Big picture

```
┌────────────── Flatpak sandbox ─────────────┐        ┌────────────── host ───────────────┐
│ window: main.py, ui/  (GTK4/libadwaita)    │        │ scanner.py   inventory (JSON)     │
│ service.py + worker.py  (tray, no GTK)     │        │ search.py, updates.py             │
│ backend.py ── flatpak-spawn --host ──────────────►  │ locator.py   folders + user data  │
│ pm/ (manager plugins) + i18n.py            │        │ package managers / pkexec / rm    │
└────────────────────────────────────────────┘        └───────────────────────────────────┘
```

The UI is sandboxed and never touches host files directly. Anything that needs the host is a command run
through `flatpak-spawn --host` (when the app is run from source, the same commands run directly).

## Window, service and worker

Three programs share the core (`backend.py`, `pm/`, `i18n.py`, `state.py`):

| Process | Lives | Job |
|---|---|---|
| `main.py` + `ui/` | while the window is open | everything you see |
| `service.py` | from login to logout, if the setting `tray` is on | tray icon, schedule, notifications; only waits |
| `worker.py check\|refresh\|update\|auto\|boxes` | seconds to minutes | looks for updates or installs them for the service |

The service uses GLib/Gio only. **Nothing outside `ui/` and `main.py` may import GTK** (a test checks this): GTK would multiply its
memory. For the same reason it doesn't scan by itself but starts the worker, whose memory is freed when it ends.

- They share `updates.json` in the cache folder (last check, updates found, errors) and watch it and the settings with file monitors.
  `state.save()` replaces the file at once. A change of `installed` tells the window to scan again.
- `state.install_lock()` (flock) is held while anything is installed or removed, so window and service never do it at once. In the window,
  `begin_work()` / `end_work()` take it and keep the window open; everything that changes the system must go through them.
- The schedule (`state.is_due()`) compares the clock with the last check, whoever made it. The service looks every 30 minutes, because
  timers stand still during sleep. A check in which nothing could be reached is repeated after an hour.
- Each is started on the host (`launcher.start()`), not as a child, so closing one never ends the other. The service owns the bus name
  `dev.controlpanel.Programs.Service`; a second one exits. It controls an open window through its `show`, `show-updates`, `show-boxes` and
  `quit` actions.
- **Automatic updates** (settings `auto_update`, `box_updates`): `Service.due()` picks `auto` or `boxes`, each with its own time in
  `updates.json`. `auto` only runs steps for which `backend.is_silent()` is true (no `pkexec`, no AUR). Offline or while the
  window is busy they do nothing and are tried again half an hour later.
- A scheduled check never asks for a password; *Check for Updates* and *Update Everything* in the menu may.
- `tray.py` implements StatusNotifierItem and dbusmenu directly, as the common libraries for it need GTK 3.

## Package-manager plugins (`src/pm/`)

Every package manager is a `Manager` subclass (`pm/base.py`) registered in `pm/registry.py`:

| Concern | Methods | Runs |
|---|---|---|
| Detection | `detect(system)` (default: any of `requires` on the extended PATH) | host |
| Inventory | `scan(system)`, `scan_unused(items, system)` | host |
| Locations | `file_list(item)`, `install_paths(item)`, `data_paths(item)`, `run_commands(item)` | host |
| Package files | `inspect_file(path, format, system)` (host); `file_steps(path, info, system)` → `[(argv, root)]` (UI) | both |
| Removal | `steps(items, data_paths)` → `[(argv, items)]`, `needs_root(items)`, `refused(output)` | UI |
| Updates | `check_updates(system, fresh)`, `restart_pending()` | host |
| Updating | `can_pick(system)`, `update_steps(items, everything, system)`, `needs_restart(items, output)` | UI |
| Installing | `can_install(entry)`, `install_steps(entries, system)` → `[(command, names, entries)]` | UI |
| Finding programs | `search(words, system)` → `available()` records | host |
| Browsing a catalogue | `sections`, `categories`, `can_browse(system)` (UI); `browse(section, page, system)` → `(records, pages)` | host |
| …and installing them | `can_search(system)`, `can_get(result)`, `get_steps(result, system)`, `install_hint(output)` | UI |
| Deleting only the data | `can_reset(item)` | UI |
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

`backend.run_on_host()` is the only way commands are run and waited for. A small shell wrapper on the host sets the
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
- Managers with `cleans` also remove dependencies that nothing else needs, if the switch in the dialog is on: in `steps()`, or
  afterwards through `clean_steps()`. What is unneeded is always the package manager's decision.
- *Unused dependencies* leaves out protected packages, programs with a launcher and, with DNF, whatever a dry run can't remove
  on its own. Flatpak is asked per installation: the same runtime can be used in one and unused in the other.
- Some tools exit successfully without removing anything; `refused()` recognises that.
- Leftover data is deleted last, and only for programs that were really removed.

**Resetting** (`backend.reset()`) deletes the data of one Flatpak that stays installed. The folder comes from the locator on the host,
passes `is_safe_data_path()` and must be named exactly like the program. The same host command that deletes it first checks
`flatpak ps`, because an open program would write its old settings again. Our own app is excluded: it is always running.

## Updates

Optional, setting `updates`. `updates_ui.py` is the part of the main window that deals with them (a mixin);
`updates.py` runs on the host and asks every manager in parallel, like the scanner.

- **Checking changes nothing and needs no root.** It follows the schedule (setting `update_interval`), not every scan. Where new package lists can only be downloaded as root, the manager
  has a `refresh_cmd`, which runs only when the user presses *Check for Updates*.
- A check that fails raises (`base.query()`), so the app never says "up to date" when it doesn't know.
- The section is only offered if a detected manager has `updates_os`, i.e. the operating system itself can be updated
  (`backend.can_update_os()`); Flatpak or Homebrew alone are not enough.
- `can_pick()` is false where partial updates break a system. `backend.complete_selection()` then adds the rest
  before the confirmation is shown.
- A restart is needed if a package says so after its installation, or if an update is waiting for one: `/run/reboot-required` (Debian)
  or the link `/system-update` (systemd offline updates, as Nobara and PackageKit use them).
- Nobara's own `nobara-sync` is used instead of `dnf` when present: it stages core packages and reports if a restart is
  needed. Container-based images (Bazzite…) are compared with the registry through `skopeo`, because
  `rpm-ostree upgrade --check` isn't reliable for them.
- `run_step(step, on_line)` streams the output. Suspend and logout are inhibited and the window stays open meanwhile.

Updates are `Program` objects of kind `update`, linked to the installed program for its name and icon.

## Installing new programs

Optional, setting `install`. `install_ui.py` is a mixin of the main window; `search.py` runs on the host for **one** manager,
so slow sources don't hold up the others. Each manager runs one search at a time; if the words changed meanwhile it
starts again, and outdated answers are dropped.

- The section is offered if any detected manager's `can_search()` is true. Compatibility comes from asking only the
  system's own sources; `search()` also drops other architectures, debug packages, end-of-life Flatpaks, etc.
- Where a manager can list everything quickly (DNF, APT, Pacman, Zypper, APK, XBPS…), `search()` lists all and filters with
  `base.best_matches()`. `base.rank()` scores a result, so the order is the same for every source.
- Results come from the network and their names end up in commands run as root: `can_get()` must accept only harmless names.
- The AUR helpers run as the user and call `pkexec` instead of `sudo`, because there is no terminal. Importing a
  `.cpbackup` still never builds AUR packages: there the user wouldn't see a build script.
- `sources_ui.py` lists, adds and removes Flatpak remotes. New ones are always added with `--user` from an https
  `.flatpakrepo` file; without a key in that file Flatpak accepts the source
  unsigned, so the dialog marks it. Removing never uses `--force`.
- `discover_ui.py` shows catalogues while nothing is typed: Flathub's collections and Snap's featured list. Only fully set up
  sources are browsed, and a distribution's Flathub filter is respected. Pages are kept until a refresh. Icons come from the
  local AppStream data where possible and are downloaded otherwise.
- Results are `Program` objects of kind `available`; `installed` points to the installed program, if any.

## Package files

The desktop file registers the MIME types in `pm/formats.py`; the ones that shared-mime-info lacks are defined in
`dev.controlpanel.Programs.mime.xml`. `package_ui.py` is the dialog, `package.py` runs on the host.

- In the Flatpak, files arrive as document-portal paths. `base.real_path()` finds the real file, because root can't read the portal.
- `formats.recognise()` compares name and first bytes. A manager's `inspect_file()` then describes the file (`base.file_info()`) from
  its header and a dry run (`dnf install --assumeno`, `apt-get -s`, `pacman -Up`…). Nothing is changed and no code from the file runs.
- `base.diagnose()` turns the output of a dry run or a failed installation into a reason and the missing dependencies.
- `file_steps()` are the commands. A package is only ever installed by a package manager of its own format; nothing is converted.
- AppImages are moved to `~/Applications`. Launcher and icon are extracted by the AppImage itself, so only after the confirmation.
- `filetypes.py` edits the user's `mimeapps.list` when the setting is switched, and remembers the previous programs.

## Starting programs

*Run* in the right-click menu: `backend.run_program()` runs `runner.py` on the host. It asks the manager for the .desktop files of the package
(`launchers()`), takes the one with the name that is shown, and starts it with `gio launch`. Entries with `Terminal=true`, and programs without a
launcher (`run_commands()`), open in a terminal. An activation token of the window lets the new one come to the front.

## Distrobox

Optional, setting `boxes`. `boxes_ui.py` is a mixin of the main window, `boxes.py` has everything that needs no GTK (the worker uses it too), and
`boxinfo.py` runs on the host.

- The manifest puts the unchanged Distrobox scripts into `/app/share/distrobox`. They have to run on the host, and every container has
  `distrobox-init`, `distrobox-export` and `distrobox-host-exec` bind-mounted by path, so that path must never change. The path of the Flatpak
  contains its commit; therefore `boxes.script()` copies them to the data folder (`~/.var/app/<id>/data/distrobox`) when they differ.
- **Distributions**: `distros.py` asks the servers on the host (the sandbox has no network). No version number is written down anywhere except
  in `boxes.FIRST`, which is used until the first answer. Fedora: the last released version has the same manifest as `latest`. Ubuntu: the
  tags of Docker Hub up to `rolling`, as long as they are supported; from Toolbx if it has that version, because those images are complete.
  Everything else: all `*-toolbox` repositories of `toolbx` and `toolbx-images` on Quay, and of those the tags that are still rebuilt. So a
  distribution that is added there appears too; `boxes.KNOWN` only gives it a nicer name and colour. The answer is checked and kept in
  `distributions.json` in the data folder, and what couldn't be reached stays as it was.
- **Images**: a tag like `latest` moves. Before creating, the image is pulled (Distrobox alone would take any old copy), and an image is
  deleted by the id that the box was made from.
- **Setup**: `boxes._HOOK` runs in the box before it is set up. It switches off the TPM settings of Ubuntu 26.10 and later, which fail in a
  container without real administrator rights. If the setup fails, the end of the box's log is added to the output.
- Boxes are read from the engine (label `manager=distrobox`), not from `distrobox list`, which is made for people.
- Commands are small shell scripts in `boxes.py` around `distrobox create | enter | upgrade | rm`. They check first that the box exists (`enter`
  and `upgrade` would make a new one) and afterwards what really happened (`rm` reports success for nothing; `podman stop` reports an error if a
  terminal was open). Names and image addresses are matched against strict patterns.
- **Deleting data**: `boxinfo.deletable()` only allows a folder that is recorded as the home of the box, at least two levels below the user's home,
  not hidden, not reached through a link, and not overlapping with the home of another box. It is checked again on the host right
  before. `podman unshare` is needed because `sudo` in a box makes files that belong to a sub-uid. The folder of an existing box is emptied, not
  removed: it is a mount point.
- The terminal is the user's own. `pm/terminals.py` knows how each one takes a command. This call and *Run* avoid `run_on_host()`,
  whose untranslated environment would end up in the shell or program.
- If the host has a Distrobox too, `pm/distrobox.py` lists the containers in *All programs*; its own sidebar entry is hidden while this
  section is on.

## Repairing updates (Nobara)

`repair_ui.py` is offered if `nobara-sync` knows `retry-update` and `repair` (`system["nobara_repair"]`). Both run through `pkexec`.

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
