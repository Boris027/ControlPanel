# Changelog

## 1.5.0 – 2026-12-14
### Added
- **Reset App…** for Flatpaks (right-click, or at the bottom of the details): deletes only the program's data and settings, so that it
  opens like the first time. It stays installed. Programs that are open are left alone.
### Changed
- Scanning is about a third faster with DNF.
### Fixed
- A prepared update that waits for a restart (Nobara, Fedora) is now recognised whichever tool prepared it, and the tray menu
  shows the restart message first instead of listing those updates again.
- The window missed updates installed from the tray if it was scanning at that moment.

## 1.4.0 – 2026-12-14
### Added
- **Discover programs**: *Install programs* now opens with the most installed, trending, new and recently updated programs
  of Flathub, eleven categories, and the featured snaps where Snap is installed. Page through all of them.
- **Tray icon** (switch it on in Preferences): open Control Panel, check for updates, update everything, quit. Tells you when
  updates are available.
- **Choose how often to look for updates**: once a day, week or month, or only when you ask.
### Changed
- The tray icon is a small background service of its own, without the window's libraries. Closing the window frees all of its
  memory; checking and installing happen in a helper that ends afterwards.
- The sidebar order is now *New*, *Updates*, *Installed*.
- The result of the last check is remembered, so the window no longer looks for updates at every start.

## 1.3.0 – 2026-12-14
### Added
- **Install programs** section (switch it on in Preferences): one search bar for all package managers of your system,
  with filters for RPM, Flatpak, Snap, AUR… Only programs offered for your system and architecture are shown. Works with
  DNF, rpm-ostree, APT, Pacman, AUR (yay or paru), Zypper, APK, XBPS, Portage, eopkg, slackpkg, Flatpak, Snap, Homebrew,
  Nix and Guix.
- **Package sources** (*Sources…* in the Install section, or Preferences): see where Flatpak and Snap programs come from,
  add Flatpak sources (Flathub, Flathub Beta, elementary AppCenter, COSMIC, GNOME Nightly or any `.flatpakrepo` address)
  and remove them.

## 1.2.0 – 2026-12-14
### Added
- **Updates** section (switch it on in Preferences): available updates of the system and programs, update all or
  selected ones. Works with DNF, Nobara's updater, rpm-ostree (Bazzite…), APT, Pacman, Zypper, APK, XBPS, Portage, eopkg,
  Flatpak, Snap, Homebrew and NPM; AUR updates are listed. The sidebar then separates *Installed* and *Updates*.
  The option is only available if the detected operating system can be updated this way.
- **System Information** window (Ctrl+I, main menu or Preferences): operating system, processor, graphics, memory,
  motherboard, displays, storage, network, battery and drivers, with live load and temperatures and a copy button.
- **Export / Import programs** (main menu): save the programs you pick into one `.cpbackup` file, optionally with
  their app data and settings; import it on this or another machine to reinstall them with the package managers
  available there and restore the data. AppImage files travel inside the file; AUR and Slackware packages are not
  reinstalled automatically.
- **Universal package management.** The distribution is detected from `/etc/os-release` and every package manager
  is detected independently (system and per-user); only the ones present get a section.
- New managers: APT/DPKG, Pacman, AUR (yay/paru/…), Zypper, rpm-ostree, Nix, Guix, Homebrew, APK, XBPS, Portage,
  eopkg, Slackware tools, pipx, uv, Cargo, NPM and Distrobox (existing: Flatpak, RPM/DNF, Snap, AppImage).
- Dependency preview before removal now also works for Zypper, APT, Pacman and APK; unused-dependency lists for
  APT, Pacman, Zypper, XBPS and Homebrew.
- Modular `src/pm/` package: one class per package manager, registered in `pm/registry.py`.
### Changed
- Faster scans: RPM launcher ownership is queried in batches instead of one process per file, icon lookup is lazy,
  managers are scanned in parallel and the host scripts are built once.
- The window subtitle shows the detected distribution; the "Remove Unused Flatpak Runtimes" menu entry only
  appears when Flatpak exists.
- Image-based Fedora (Bazzite, Silverblue…) lists rpm-ostree layered packages instead of the read-only base image.
- Switching the language no longer scans the system again.
- Removal is blocked when the preview shows that a protected system package would go too.
- All languages cover the new features.
### Fixed
- The window and its dialogs fit on narrow screens in every language; the selection bar no longer overlaps.
- 32-bit packages next to their 64-bit version are marked, for example "librtmp (i686)".
- "Installed in" no longer points to folders that many programs share.
- Icons that some desktop themes lack (KDE's Breeze, for example) now ship with the app.
- **Uninstalling several Flatpaks and deleting the data of one deleted the data of all of them.** (Also in 1.1.0.)
- Removing a Snap always discarded its data, even without "Also delete app data"; removing several at once used an
  option `snap` accepts for a single one only. (Also in 1.1.0.)
- In the Flatpak, the dependency preview could come out empty on non-English systems. (Also in 1.1.0.)
- Leftover data can be deleted again on systems where `/home` is a symlink (Bazzite, Silverblue). (Also in 1.1.0.)
- Folders shared by many programs (`~/.config/systemd`, `~/.local/share/flatpak`…) are no longer offered as "data".

## 1.1.0 – 2026-12-06
### Added
- **Preferences** dialog (Ctrl+,): language and color scheme.
- Translations: Español, Français, Deutsch, Italiano, Português (Brasil), Русский. Language changes apply instantly.
- Right-click menu on every program: details, open install location, open data folder, copy package name, uninstall.
- *Locations* section in the details dialog (install folders and user data with sizes).
- Optional deletion of a program's leftover data and settings when uninstalling (per-folder choice).
- **Unused dependencies** section: unneeded RPM packages and unused Flatpak runtimes, with "Remove All Unused".
- Documentation, MIT license, `po/` translation files.
### Fixed
- Icons are now centered in their tile and rows line up in a clean column.

## 1.0.0 – 2026-12-06
- First release: unified list of Flatpak, RPM, Snap and AppImage programs; search, sort, multi-select;
  uninstall with dnf dependency preview.
