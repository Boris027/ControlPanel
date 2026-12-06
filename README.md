# Control Panel

A "Programs and Features" for Linux. See **everything installed on your system in one list**
and uninstall it, however it was installed: **Flatpak, RPM (dnf), Snap or AppImage**.

Built with GTK 4 and libadwaita, packaged as a Flatpak.

## Features

- **One list for every kind of program**: search, sort by name / size / install date / source.
- **Uninstall one or many**: select several programs and remove them in one go (one password prompt for all RPMs).
- **Right-click menu**: show details, open the install folder, open the data folder, copy the package name.
- **Remove leftover data**: when uninstalling, optionally delete the program's settings and data too, choosing folder by folder.
- **Dependency preview** for RPM: before removing a package, see which other packages dnf would remove with it.
- **Unused dependencies**: a dedicated section listing libraries (RPM) and runtimes (Flatpak) nothing needs any more, removable in one click.
- **Protected packages**: critical system packages (running kernel, systemd, dnf, sudo, …) cannot be uninstalled from the app.
- **Languages**: English, Español, Français, Deutsch, Italiano, Português (Brasil), Русский. Switch live in *Preferences*.
- **Light / dark / system** color scheme.

## Install

Download `ControlPanel-<version>-x86_64.flatpak` from the Releases page, then:

```sh
flatpak install --user ControlPanel-1.1.0-x86_64.flatpak
flatpak run dev.controlpanel.Programs
```

Or build it yourself: see [docs/BUILDING.md](docs/BUILDING.md).

## Run from source (no build)

Requires Python 3, GTK 4 and libadwaita ≥ 1.5 with PyGObject (preinstalled on Fedora/GNOME/KDE spins).

```sh
./run-dev.sh
```

> If the Flatpak version is already running, close it first: both use the same application id,
> so a second launch just re-opens the running one.

## Permissions (why the Flatpak needs host access)

A sandboxed app cannot remove programs outside its own sandbox. The Flatpak therefore asks for
`--talk-name=org.freedesktop.Flatpak`, which lets it run commands on the host through
`flatpak-spawn --host`. It uses that only to run `flatpak`, `dnf`, `snap`, `pkexec`, `rm` and
`xdg-open`. Details in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Supported systems

| Source   | Needs                                   | Notes |
|----------|------------------------------------------|-------|
| Flatpak  | `flatpak`                                | user and system installations |
| RPM      | `rpm` and `dnf` (dnf5 tested on Fedora/Nobara) | root actions go through `pkexec` |
| Snap     | `snap` (optional)                        | listed and removed, not yet tested on a Snap system |
| AppImage | nothing                                  | found via launcher entries and common folders |

Debian/Ubuntu (`apt`) and Arch (`pacman`) are not supported yet; contributions welcome.

## Documentation

- [User guide](docs/USER-GUIDE.md)
- [Building and releasing](docs/BUILDING.md)
- [Translating](docs/TRANSLATING.md)
- [Architecture and safety design](docs/ARCHITECTURE.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## License

[MIT](LICENSE)
