# Control Panel

**One window for every program on your Linux system.** See what is installed, whichever way it was installed,
and remove it safely. Works on Fedora, Ubuntu, Debian, Arch, openSUSE, Alpine, Void, Gentoo, NixOS, Bazzite and
more: it detects your distribution and **every** package manager on it (system-wide and per-user) and shows
only what is really there.

Built with GTK 4 and libadwaita, packaged as a Flatpak.

## What you can do

- **See everything in one list**: search, sort by name / size / install date / source, one colored badge per origin.
- **Uninstall safely**: one program or many at once, one password prompt per package manager, critical system packages are locked.
- **Preview before removing**: see which other packages would go with it (RPM, Zypper, APT, Pacman, APK).
- **Clean up**: optionally delete a program's leftover settings and data, folder by folder; remove unused
  dependencies and Flatpak runtimes in one click.
- **Free up space**: see how much the trash, crash reports, system log, thumbnails, downloaded
  packages, old kernels, old Snap and Nix versions and unused dependencies take up, look inside each of them, and delete what you don't need. Settings and data of programs are never touched.
- **Export and import**: save your programs, optionally with their data, into one `.cpbackup` file and bring them
  back on a new machine or after a reinstall.
- **Open package files**: double-click an .rpm, .deb, .flatpak, .AppImage… to see what it needs and install it. On by default; Preferences
  gives the files back to the previous program.
- **Default apps** (in the main menu): choose your web browser, e-mail program, file manager, picture viewer, video player and more in one place.
- **Autostart** (in the main menu): choose which programs start when you log in, and add your own login and logout scripts.
- **Health check** (in the main menu): full disks, failing drives, failed services, broken packages, repeated crashes and waiting restarts, with advice.
- **Install .deb files on Fedora and .rpm files on Debian/Ubuntu**: they are converted with alien, checked against your system and
  installed with one click. Their install scripts only run if you allow them after reading them, and any .deb/.rpm can be converted and
  saved for another computer. Packages for other distributions (Arch, Alpine…) are refused, with a search for the right one.
- **Install in a box what your system can't install**: an Arch, Alpine or Void package, or a .deb/.rpm that can't be converted, can go
  into a Distrobox box of its own distribution. Its programs then appear in your menu.
- **Find the command**: the details of a program show how to start it from a terminal.
- **Repair updates** (Nobara): retry a failed update or repair the system with Nobara's own tools.
- **Drivers** (optional, switched on in Preferences): see your NVIDIA, AMD and Intel graphics cards, which driver each one uses and whether it works. Install, update,
  uninstall or switch NVIDIA's driver (open or proprietary kernel module) with your distribution's own packages, after a dry run
  shows what will change and checks of the kernel and Secure Boot. AMD and Intel drivers are part of the kernel and are never removed.
  On Nobara, its own Driver Manager is used.
- **Update**: see the available updates of your system and programs, and
  install all of them or just the ones you pick. Checked daily, weekly, monthly or only when you ask.
- **Update by itself** (optional): install everything that needs no password in the background, and get a notification about the rest.
- **Distrobox** (optional, switched on in Preferences): run Ubuntu, Debian, Arch, Fedora and others inside your system, each in its own
  box. New releases appear in the list by themselves. Boxes are kept apart from your files unless you choose to share your home folder.
  Create, update, open a terminal or the folder, delete the data, uninstall. Distrobox is included; only Podman (or Docker) has to
  be on your system.
- **Tray icon** (optional): check for updates and install them without opening the window. Uses little memory.
- **Install**: search everything your package managers offer, filter by RPM,
  Flatpak, Snap, AUR… and install with one click. Or discover popular and new ones on Flathub, page by page. Only programs made for your system are shown.
- **Know your computer**: a *System Information* window with your operating system, processor, graphics, memory,
  motherboard, displays, storage, network and drivers, plus live load and temperatures.
- **Reset a Flatpak**: delete only its data and settings, so it opens like the first time.
- **Run** any installed program with a right-click.
- **Explore**: right-click for details, install folder, data folder, package name.
- Seven languages (English, Español, Français, Deutsch, Italiano, Português (Brasil), Русский) and light/dark mode.

## Install

Download `ControlPanel-<version>-x86_64.flatpak` from the Releases page, then:

```sh
flatpak install --user ControlPanel-2.1.0-x86_64.flatpak
flatpak run dev.controlpanel.Programs
```

Or build it yourself: see [docs/BUILDING.md](docs/BUILDING.md).

## Run from source (no build)

Requires Python 3.8+, GTK 4 (≥ 4.10) and libadwaita ≥ 1.6 with PyGObject (preinstalled on most GNOME/KDE
distributions; on Debian/Ubuntu: `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1`; on Arch: `python-gobject gtk4 libadwaita`).

```sh
./run-dev.sh
```

> If the Flatpak version is already running, close it first: both use the same application id,
> so a second launch just re-opens the running one.

## Updates

The section is on by default and can be switched off with *Show the Updates section* in Preferences. It is only available if the app can update the operating system it
detected (those in this table). Below the switch you choose how often to look for them.

| System | How it updates | Pick single updates? |
|---|---|---|
| Fedora, RHEL family | `dnf upgrade` | yes |
| Nobara | `nobara-sync cli`, as Nobara asks | yes (with its current updater) |
| Bazzite, Silverblue, Kinoite… | `rpm-ostree upgrade`, the whole image; used after a restart | no |
| Ubuntu, Linux Mint, Debian, Pop!_OS… | `apt-get upgrade --with-new-pkgs` (never removes packages) | yes |
| Arch, Manjaro, EndeavourOS, CachyOS | `pacman -Syu`; checking needs `pacman-contrib` | no |
| openSUSE Leap · Tumbleweed · MicroOS | `zypper update` · `zypper dist-upgrade` · `transactional-update dup` | Leap only |
| Alpine · Void · Gentoo · Solus | `apk` · `xbps-install` · `emerge` · `eopkg` | no |
| Flatpak, Snap, Homebrew, NPM (any distribution) | their own update command | yes |
| Firmware (any distribution with `fwupd`) | `fwupdmgr update`, only from the window | yes |

AUR updates are listed, but have to be installed in a terminal. Not covered: Slackware, AppImage, Nix, Guix, pipx, uv,
Cargo, SteamOS system updates, and upgrades to a new release of your distribution. Distrobox containers are updated in their own section.

**Automatic updates** (*Install updates automatically*) cover what needs no password: usually Flatpak, Homebrew, per-user NPM and the
Distrobox boxes. System packages always need your password, so you are notified instead.

## Installing new programs

On by default; *Show the Install section* in Preferences switches it off. A search asks every source below that exists on your system:

| System | Searches | Installs with |
|---|---|---|
| Fedora, Nobara, RHEL family | enabled DNF repositories | `dnf install` |
| Bazzite, Silverblue, Kinoite… | enabled DNF repositories | `rpm-ostree install`; used after a restart |
| Ubuntu, Linux Mint, Debian, Pop!_OS… | APT repositories | `apt-get install` (never removes other packages) |
| Arch, Manjaro, EndeavourOS, CachyOS | Pacman repositories | `pacman -S` |
| …with `yay` or `paru` installed | the AUR | `yay` / `paru`, after a warning with a link to the build script |
| openSUSE | Zypper repositories | `zypper install`; `transactional-update` on MicroOS |
| Alpine · Void · Gentoo · Solus · Slackware | their repositories | `apk` · `xbps-install` · `emerge` · `eopkg` · `slackpkg` |
| NixOS, Guix System, or any distribution with Nix or Guix | nixpkgs · Guix channels | your own profile |
| Flatpak, Snap, Homebrew (any distribution) | their remotes / stores | their own install command |

*Sources…* lists the Flatpak sources that are set up. Add well-known ones with one click (Flathub, Flathub Beta, elementary
AppCenter, COSMIC, GNOME Nightly) or any other by its `.flatpakrepo` address. Snap has a single store, which is used where
`snapd` is installed.

Not covered: SteamOS system packages (read-only system; Flatpak works), AppImage (there is no common catalogue, but a downloaded file can be opened), and
pipx, uv, Cargo and NPM, whose catalogues mix programs with libraries that can't be installed as programs.

## Permissions (why the Flatpak needs host access)

A sandboxed app cannot remove programs outside its own sandbox. The Flatpak therefore asks for
`--talk-name=org.freedesktop.Flatpak`, which lets it run commands on the host through
`flatpak-spawn --host`. It uses that to run the package managers listed below, `pkexec`, `rm`,
`xdg-open`, Podman or Docker, the included Distrobox (if you use the Distrobox section), your terminal, `gio` (to start programs), `nvidia-smi` (if you have an NVIDIA card) and its own Python helper scripts (so the host needs Python 3.8 or newer). Details in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Supported systems

The distribution is read from `/etc/os-release` and each package manager is detected independently, so a
machine can have several at once (e.g. Bazzite: rpm-ostree + Flatpak + Homebrew + Distrobox). Sections for
managers that aren't installed are simply not shown.

| Manager | Detected by | Uninstall command | Root |
|---|---|---|---|
| Flatpak | `flatpak` | `flatpak uninstall` (user + system) | Flatpak asks by itself for system apps |
| RPM (DNF) | `rpm` + `dnf` (not on image-based systems) | `dnf remove` | pkexec |
| Zypper | `rpm` + `zypper` (openSUSE) | `zypper remove` | pkexec |
| rpm-ostree | `rpm-ostree` on an ostree system | `rpm-ostree uninstall` (layered packages) | pkexec |
| APT / DPKG | `apt-get` + a non-empty dpkg database | `apt-get remove` | pkexec |
| Pacman | `pacman` + `/var/lib/pacman/local` | `pacman -Rs` | pkexec |
| AUR | pacman + `yay`/`paru`/`pikaur`/`trizen`/`aura` | `pacman -Rs` | pkexec |
| APK | `apk` (Alpine) | `apk del` | pkexec |
| XBPS | `xbps-query` (Void) | `xbps-remove` | pkexec |
| Portage | `emerge` + `/var/db/pkg` (Gentoo) | `emerge --depclean` | pkexec |
| eopkg | `eopkg` (Solus) | `eopkg remove` | pkexec |
| Slackware tools | `removepkg` + `/var/log/packages` | `removepkg` | pkexec |
| Snap | `snap` | `snap remove` (`--purge` only if you also delete its data) | pkexec |
| AppImage | files found via launchers / common folders | deletes the file + launcher | no |
| Nix | `nix` / `nix-env` | `nix profile remove` / `nix-env -e` | no |
| Guix | `guix` | `guix package --remove` | no |
| Homebrew | `brew` | `brew uninstall` | no |
| pipx · uv · Cargo | `pipx` · `uv` · `cargo` | `pipx uninstall` · `uv tool uninstall` · `cargo uninstall` | no |
| NPM (global) | `npm` | `npm uninstall -g` | only if the prefix isn't writable |
| Distrobox | `distrobox` | `distrobox rm --force` (deletes the container) | no |

Control Panel needs Python 3.7 or newer on the system (the newest installed one is used; if there is none, it offers to install it),
Flatpak and, for administrator actions, polkit. It works on Wayland and X11 and with any desktop: folders open with `xdg-open`, `gio` or the
file manager, and terminals are found among the common ones of GNOME, KDE, XFCE, Cinnamon, MATE, LXQt and others.

Graphics drivers can be changed on Fedora, Ubuntu (and Mint, Pop!_OS…), Debian, Arch (and Manjaro, EndeavourOS…), openSUSE and
Void, each with its own method; Nobara's are changed with Nobara Driver Manager. Elsewhere, and on image-based systems, they are only
shown.

Root actions go through `pkexec` (polkit), or run directly when the app itself already runs as root. On NixOS only your user
profile can be changed; packages from `configuration.nix` are declarative. On image-based systems the read-only
base image is not listed; use rpm-ostree for layered packages.

> **Testing status.** Developed and tried on Nobara (Fedora-based) with RPM, Flatpak and AppImage. Searching and
> installing was also tried with the real package managers of Fedora, Debian, openSUSE Tumbleweed, Alpine, Void, Arch
> (with the AUR), Slackware, Gentoo, Nix and Homebrew, in containers. Everything else is checked by automated tests with
> sample output, **not yet on real installations**. Look at the dependency preview before confirming, and please report what you find.

## Run the tests

```sh
python3 tests/test_managers.py
python3 tests/test_sysinfo.py
python3 tests/test_updates.py
python3 tests/test_background.py
python3 tests/test_reset.py
python3 tests/test_search.py
python3 tests/test_packages.py
python3 tests/test_convert.py
python3 tests/test_boxes.py
python3 tests/test_drivers.py
python3 tests/test_space.py
python3 tests/test_autostart.py
python3 tests/test_health.py
```

They need neither a display nor a real package manager (sample output and temporary folders) and change nothing on your system.

## Documentation

- [User guide](docs/USER-GUIDE.md)
- [Building and releasing](docs/BUILDING.md)
- [Translating](docs/TRANSLATING.md)
- [Architecture and safety design](docs/ARCHITECTURE.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## License

Copyright © 2026 Boris027. Control Panel is free software under the [GNU General Public License, version 3 or later](LICENSE): you may
use, study, share and change it, and every copy or changed version you pass on must stay under the same license, with its source code.

As an additional term (section 7(b) of the GPL, see [NOTICE](NOTICE)), every version based on Control Panel must keep the attribution
"Control Panel, created by Boris027" in its About window, and the copyright notices in the source files.

The Flatpak also contains [Distrobox](https://github.com/89luca89/distrobox), unchanged, under the GPL-3.0-only.
