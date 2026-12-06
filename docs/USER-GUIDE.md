# User guide

## The window

- **Sidebar**: *All programs*, *Flatpak*, *RPM apps*, *Snap*, *AppImage*, *Unused dependencies*, *System packages*.
  The number is how many items are in each. Snap/AppImage only appear if you have any.
- **Top cards**: how many programs are shown, how much disk space they use, and the biggest one.
- **List**: icon, name, version and description, where it came from (colored badge), size, and a trash button.

## Finding things

- **Search** (Ctrl+F, or just start typing): matches the name, package id and description.
- **Sort** (the sort button): by name, size (largest first), install date (newest first) or source.
  Sorting by size is the quickest way to find what is eating your disk.

## Uninstalling

**One program**: click the trash button, or right-click → *Uninstall…*, then confirm.

**Several**: click the selection button (Ctrl+S), tick programs (or *Select All*), then *Uninstall Selected*.

### What the confirmation dialog shows

- **Also delete app data and settings** (off by default). Turn it on to also remove the program's leftover
  folders (for example `~/.var/app/<id>` for Flatpaks, `~/.config/<name>` for others). The folders found are
  listed with their sizes, and you can untick any of them.
  Detection is conservative: only folders whose name matches the program are offered, so some data
  (for example Brave's `~/.config/BraveSoftware`) may not be found and will need manual removal.
- **RPM dependency preview**: shows which other packages dnf would remove along with this one. If it lists
  packages you need, press *Cancel*.
- **Password**: removing RPM or Snap packages asks for your administrator password (through polkit).

### Protected packages

Critical system packages (the running kernel, systemd, dnf, sudo, …) show a locked trash button and
cannot be removed here.

## Right-click menu

*Show Details* · *Open Install Location* · *Open Data Folder* · *Copy Package Name* · *Uninstall…*

Details also lists every install and data folder with its size and a button to open it in your file manager.
RPM packages spread files across the system, so "install location" shows the package's main folder
(for example `/opt/brave.com` or `/usr/share/inkscape`) or, failing that, the program's executable.

## Unused dependencies

- **RPM**: packages dnf considers *unneeded* (installed only as a dependency of something you removed).
- **Flatpak**: runtimes and extensions that no installed app uses.

Select what you want, or press **Remove All Unused…**. The main menu also has *Remove Unused Flatpak Runtimes*
which runs `flatpak uninstall --unused`.

## Preferences (Ctrl+,)

- **Language**: *Same as the system* or any bundled language. The change is immediate.
  (Sizes and dates still follow your system locale.)
- **Color scheme**: system, light or dark.

Settings are stored in `~/.var/app/dev.controlpanel.Programs/config/controlpanel/settings.json`
(Flatpak) or `~/.config/controlpanel/settings.json` (from source).

## Keyboard shortcuts

| Keys | Action |
|------|--------|
| Ctrl+F | Search |
| Ctrl+S | Select several programs |
| Ctrl+R / F5 | Rescan |
| Ctrl+, | Preferences |
| Ctrl+Q | Quit |

## Troubleshooting

- **"Couldn't scan the system"**: the Flatpak needs the host-access permission. Check with
  `flatpak info --show-permissions dev.controlpanel.Programs` that it lists
  `org.freedesktop.Flatpak=talk`.
- **Changes don't show after editing the source**: if the Flatpak is installed and running, you are
  looking at the installed copy. Rebuild it (see BUILDING.md) or close it and use `./run-dev.sh`.
- **Password prompt never appears**: you need a polkit authentication agent (every normal desktop has one).
