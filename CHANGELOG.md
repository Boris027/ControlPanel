# Changelog

## 2.1.0 – 2026-12-29
### Added
- **Free up space**, under a heading of its own (*Disk space*) below *Installed*: shows how much
  space the trash, crash reports, the system log, thumbnails, downloaded packages, old kernels, unused dependencies and unused Flatpak runtimes take up, and
  deletes them one by one after a confirmation that says exactly what goes. Nothing that programs need is offered, nor the data of
  uninstalled programs, which may hold passwords or mail. The kernel that runs and the two newest always stay. A click on a row shows
  what is in it, for example which programs crashed or where the files in the trash were. Your trash
  on other disks gets a row of its own if there is something in it.
- **Default Apps** (main menu): choose which program opens websites, e-mail, folders, pictures, videos, music, text, PDF
  files and archives. Works on every desktop, with programs from packages, Flatpak and Snap.
- **Autostart** (main menu): choose which programs start when you log in, and add scripts that run at login or at logout. What your
  distribution starts can be switched off too, except for the parts of the desktop itself. Works on every desktop; logout scripts need
  systemd or elogind.
- **Health Check** (main menu): looks for full disks, failing drives, services that stopped with an error, half installed packages, programs
  that crash repeatedly, a waiting restart and missing updates, and says what to do. It changes nothing. If DKMS failed for a kernel whose drivers your
  distribution brings itself, it says that nothing is missing.
- **Firmware updates** in the *Updates* section, for mainboards, disks, docks, mice… that the Linux Vendor Firmware Service knows (needs
  `fwupd`). They are never installed automatically or from the tray icon, only from the window, which says first what to mind.
- *Free up space* also offers old versions of Snaps, and old versions and unused packages of Nix and NixOS.
- *System Information* has a visible **Copy System Report** button. The report no longer contains the names of the folders where your disks are.
### Changed
- The main menu has a new order, with *Preferences* first.
- *Updates*, *Install programs* and *Free up space* are switched on by default. Each can be switched off in Preferences; what you chose
  there before is kept.
- Package files (.rpm, .deb, .flatpak, .AppImage…) open with Control Panel by default. A message says so once after the first start,
  instead of a question. Switching it off in Preferences brings back the previous program. If you answered the question before, nothing changes.
- *Unused dependencies* is a part of *Free up space* while that section is switched on, instead of a section of its own. Unused Flatpak
  runtimes have their own row there; *Remove Unused Flatpak Runtimes* is gone from the main menu.
- **Faster**: on systems with DNF the list of programs is there in about a third of the time. The packages are listed without checking the
  signature of each one again, and DNF is only asked for unused dependencies if packages changed since the last time.
- Every action on the system starts a little faster, because the helper scripts only load the parts they need.
- The list of programs appears faster: icons are prepared in the background instead of holding up the window, and long lists are sorted
  with less work.
### Fixed
- The tray icon's service ended with an error when logging out, if the session bus was closed first.
- After a rescan, "Nothing installed here" or "All tidy!" could flash before the list appeared.
- Long titles could be too wide for a narrow window in some languages.

## 2.0.0 – 2026-12-20
### Added
- **Drivers** (optional, switched on in *Preferences → Show the Drivers section*, under the heading *Hardware* between *Installed*
  and *Distrobox*): a new section shows every graphics card (NVIDIA, AMD, Intel), the driver it uses, its version, whether it works,
  where the driver comes from and whether Vulkan is installed, plus the kernel, Secure Boot and Mesa. Where it is safe, NVIDIA's
  driver can be installed, switched between NVIDIA's open and proprietary kernel modules, or uninstalled with one click:
  - with each distribution's own way: RPM Fusion and akmods on Fedora, `ubuntu-drivers` on Ubuntu and its relatives, Debian's
    non-free packages, Arch's DKMS packages, NVIDIA's repository on openSUSE, Void's non-free repository;
  - only packages that your repositories offer, and only after a dry run shows what would be installed and removed. A change that
    would take essential packages along (Mesa, the kernel, firmware, the desktop) is refused;
  - first it checks the card's generation (old cards only get what still supports them), the running kernel, a newer kernel that
    is waiting, Secure Boot (with help to enroll the key of self-built modules) and a driver from NVIDIA's own installer, which is
    left alone. It warns when the card shows your screen.
  The section shows updates of the driver packages and installs them like other updates. AMD and Intel drivers are part of the
  kernel and are never removed; Vulkan support or missing firmware is offered if your repositories have it. On **Nobara**, its
  own drivers are shown and changed with Nobara Driver Manager, so nothing gets installed twice. On image-based systems and
  distributions without a known way, the section shows the drivers and explains what to do.
### Fixed
- Spanish and French questions in dialogs got their own punctuation (“¿…?”, “… ?”).

## 1.9.1 – 2026-12-19
### Changed
- **License**: Control Panel is now under the GNU GPL, version 3 or later (before: MIT), with the additional term that
  versions based on it keep the attribution to Boris027 in their About window (see `NOTICE`).

## 1.9.0 – 2026-12-19
### Added
- **.deb packages on Fedora, .rpm packages on Debian/Ubuntu** are converted with alien when they are opened, then checked like
  any other file (what they need, what they clash with, a newer C library) and installed with one click. If the tools for
  that are missing, the dialog offers to install them. The install scripts of the package are left out unless you switch them
  on after reading them; the original file isn't changed. Any .deb or .rpm can also be converted to the other format and saved
  (**Convert to…**, **Save As…**).
- **Install in a Box…**: a package file that your system can't install (a .deb or .rpm that can't be converted, an Arch, Alpine or
  Void package) can be installed in a Distrobox box of a distribution it is made for: an existing one, or a new one that is made for
  it. Its programs then appear in your menu. If Podman is missing, it is offered first.
- **Boxes that are kept apart from your files** (the new default): such a box has its own home folder and can't see yours, nor your
  other drives, so whatever is installed or saved in it stays in its folder. Its programs can still be in your menu. Switch it off in
  *New Box* for a box that shares your home folder, as before.
- If your system has a **newer Distrobox** than the one in the app, that one is used. The Flatpak manifest also tells
  flatpak-external-data-checker about new Distrobox releases.
### Changed
- Control Panel only needs **Python 3.7** on the system now, and if `python3` is missing or too old it uses the newest Python that is
  installed. If there is none, the window says so and offers to install it, instead of "Couldn't scan the system".
- Packages that Control Panel itself needs (Python, Flatpak, polkit, the desktop portal) are protected like other critical packages.
### Fixed
- A box with "a home folder of its own" could still read and change everything in your home folder, because Distrobox always
  mounts it: programs installed there could put their files between yours. New boxes are either kept apart for real or share it.
- Launchers of programs exported from a box didn't start unless Distrobox was installed on the system, because they called
  `distrobox-enter` without its path.
- The filter buttons above *Install programs* had a scrollbar drawn over them, and the last ones were cut off. They wrap to a
  second line now.
- *Open Folder* and similar commands did nothing on systems without `xdg-open`. Now `gio` or the file manager is used too.
- Deleting leftover data, *Reset App* and *Delete Data* of a box failed with "Permission denied" for files that belong to the
  administrator (made with `sudo`), without asking for the password. Now they ask once and finish the job.
- The same commands failed on folders without write permission, such as Go's module cache. They are deleted now.
- Removing Flatpaks of the system installation said "not allowed for user" where polkit couldn't ask. It asks for the password now.
- AppImages in a folder of the administrator (`/opt`…) couldn't be uninstalled. Now the password is asked for.
- Uninstalling an AppImage could delete an icon of the system that its launcher pointed to. Only its own icon in the home folder is deleted.
- One program whose data folders couldn't be looked up broke the lookup for all others in the uninstall dialog.

## 1.8.0 – 2026-12-15
### Added
- **Run** in the right-click menu of installed programs. Programs without a window open in a terminal.
- The distributions for a new box are **looked up**: new releases appear by themselves, versions that get no more updates disappear, and
  each distribution has a list of its versions. New: CentOS Stream, Amazon Linux, Wolfi.
### Changed
- *Distrobox* is a heading of its own in the sidebar, like *Installed*, with the number of boxes.
- The list of boxes shows the version of the distribution.
### Fixed
- A new box could be made from an old image that was still on the disk. Now the current one is downloaded, if there is a connection.
- Uninstalling an older box could delete the newer image of the same distribution and leave its own on the disk.
- If a box couldn't be set up, the details only said "An error occurred". Now they show why.
- *Run from a terminal* showed a wrong command for programs whose launcher contains an escaped “$”.

## 1.7.0 – 2026-12-15
### Added
- **Distrobox** section (switch it on in Preferences): other Linux distributions inside yours. Create a box from eleven distributions or any
  other image, update it, open a terminal in it or its folder, stop it, delete its data, uninstall it. Distrobox is included in the Flatpak;
  it needs Podman (which can be installed from the section) or Docker.
- **Install updates automatically**: everything that needs no password, in the background. You are notified about the rest.
- **Update boxes automatically**.
- *Update Everything* in the tray menu also updates the boxes, if the section is on.
### Fixed
- The window could be closed while programs were being uninstalled, imported or cleaned up, which could interrupt it.
- Importing programs and removing unused runtimes didn't wait for updates that were being installed in the background.
- If something unexpected went wrong while uninstalling, the progress window never closed.
- Messages were empty if the name of the program contained “&” or “<”.
- Several package files opened at once were forgotten if an update was running.
- Colour codes of some tools showed up in the details.

## 1.6.0 – 2026-12-15
### Added
- **Open package files**: double-click an .rpm, .deb, .flatpak, .flatpakref, .flatpakrepo, .AppImage, .snap, .pkg.tar.zst, .apk,
  .xbps or .eopkg file (or use *Open Package File…*, Ctrl+O) to see what it is, which other packages it needs, and install it
  without a terminal. Explains what is wrong with a file that can't be installed: missing dependencies, conflicts, damaged,
  wrong processor, made for another distribution. Control Panel asks once if it should open these files; see Preferences.
- **Repair updates** section on Nobara: `nobara-sync retry-update`, `nobara-sync repair` and the report of the last failed update.
- **Run from a terminal** in the details of a program: the command that starts it, with a copy button.
- **Also remove unused dependencies** when uninstalling (on by default), now also for Flatpak, APT, Zypper, XBPS and Homebrew.
### Changed
- *Unused dependencies* only lists what can really be removed. Programs with a launcher are no longer listed there.
### Fixed
- Unused Flatpak runtimes couldn't be removed if the same runtime was also installed, and used, in the other installation
  (user or system).
- Removing something from the system installation of Flatpak failed where that needs a password.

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
