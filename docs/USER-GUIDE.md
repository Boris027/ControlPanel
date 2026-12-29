# User guide

## The window

- **Sidebar**: *All programs*, one section per package manager found on your system (APT, Pacman, RPM, Flatpak, Snap, AppImage, Homebrew, Nix, Cargo, NPM, Distrobox…), and *System packages*, with *New*, *Updates* and *Disk space* around them (and *Hardware* and *Distrobox* if you switch them on). Managers that aren't installed are not shown.
  The number is how many items are in each. AppImage only appears if you have any.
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
- **Dependency preview** (RPM, Zypper, APT, Pacman, APK): shows which other packages would be removed along with this one. If it lists
  packages you need, press *Cancel*. If it would take a protected system package along, *Uninstall* stays disabled.
  Other package managers have no preview.
- **Snap**: if you don't choose to delete the data, snapd keeps a snapshot of it for a while (`snap saved`).
- **Password**: removing system packages (RPM, APT, Pacman, Snap…) asks for your administrator password (through polkit), once per package manager.

### Protected packages

Critical system packages (the running kernel, systemd, dnf, sudo, …) show a locked trash button and
cannot be removed here.

## Right-click menu

*Run* · *Show Details* · *Open Install Location* · *Open Data Folder* · *Copy Package Name* · *Reset App…* (Flatpak) · *Uninstall…*

*Run* starts the program like your application menu does. Programs without a window open in a terminal, which stays open until you press
Enter. Packages that aren't programs (libraries, for example) don't have this entry.

Details also lists every install and data folder with its size and a button to open it in your file manager.
RPM packages spread files across the system, so "install location" shows the package's main folder
(for example `/opt/brave.com` or `/usr/share/inkscape`) or, failing that, the program's executable.

## Resetting a Flatpak

Right-click a Flatpak → **Reset App…** (also at the bottom of its details). This deletes its folder `~/.var/app/<id>`: settings, logins,
caches and anything else the program saved there. The program stays installed and opens like the first time. Useful when it misbehaves.

- You see the folder and its size before anything is deleted. **It can't be undone.** To keep a copy, use
  [Export](#export-and-import) with *Include app data and settings* first.
- Close the program completely first, including its tray icon; otherwise the button stays disabled.
- Your documents and files elsewhere are not touched. A few programs also keep settings outside that folder, and permissions you changed
  (for example with Flatseal) stay as they are.

## Unused dependencies

- **System packages**: dependencies nothing needs any more (RPM, Zypper, APT, Pacman/AUR, XBPS, Homebrew).
- **Flatpak**: runtimes and extensions that no installed app uses.

Select what you want, or press **Remove All Unused…**.

While the [Free up space](#free-up-space) section is switched on, it has two rows there instead of a section of its
own: *Unused dependencies* for the packages of your system and *Unused Flatpak runtimes*.

## Free up space

On by default, below *Installed* under the heading *Disk space*. **Preferences → Show the Free up space section** switches it off. It shows only what
is really there, the biggest first. Opening it changes nothing; **Delete…** measures again, shows what will go and asks first.

Everything in this section is on your main disk, with one exception: if your trash on another disk has files in it, it gets a row of its own
(*Trash on /mnt/…*). Other files on those disks are never offered.

**Click a row to see what is in it**: the unused dependencies and runtimes, the programs that crashed with the number and size of their reports, the
files in the trash and where they were, the log files, the folders of the previews, the packages or the kernels. The arrow at
the top leads back. Of very long lists, the first 300 lines are shown.

| Row | What is deleted | Password |
|---|---|---|
| **Trash** | The files in the trash of your home folder, and those in your trash on other disks. They can't be brought back. | no |
| **Crash reports** | Memory copies of crashed programs in `/var/lib/systemd/coredump` and `/var/crash`. | yes |
| **System log** | Old messages of systemd's journal. The newest 200 MB stay. | yes |
| **Thumbnails** | Preview copies in `~/.cache/thumbnails`, never the pictures and videos themselves. They are made again when needed. | no |
| **Downloaded packages** | The package cache of DNF, Zypper, APT, XBPS, eopkg or Pacman (with Pacman, only packages that aren't installed in that version). | yes |
| **Old kernels** | With DNF: all but the running kernel and the two newest of each kind, with the driver modules built for them. Elsewhere, *Unused dependencies* or the system itself takes care of them. | yes |
| **Old versions of Snaps** | The previous version that Snap keeps of each program after an update. Snaps that you switched off stay. | yes |
| **Old versions of Nix** | On NixOS old versions of the system, elsewhere those of your Nix profile, and packages that nothing uses. The current version and the two newest others stay. | on NixOS |
| **Unused dependencies** | Libraries that nothing needs any more: see [Unused dependencies](#unused-dependencies). In the list you can also select only some of them. | if needed |
| **Unused Flatpak runtimes** | Runtimes and extensions that none of your Flatpak programs uses, also in a list to choose from. | your desktop may ask |

Folders of uninstalled programs are not offered, because they may hold passwords, mail or saved games. Delete those together with a program
when you uninstall it.

## Export and import

Use this to move your programs to a new computer, or to get them back after reinstalling your system.

**Export** (main menu → *Export Programs…*)
1. Optional: select some programs in the list first (Ctrl+S). Otherwise every app is offered.
2. Untick what you don't want. Switch on *Include app data and settings* to also save each program's settings,
   saved games, logins, etc. The file gets bigger; `~/.cache` and Flatpak cache folders are left out. Close the programs first,
   so their data is complete.
3. Choose where to save the `.cpbackup` file.

**Import** (main menu → *Import Programs…*)
1. Open a `.cpbackup` file. Every program is listed with its status:
   *Will be installed*, *Already installed* (skipped, though its data can still be restored) or greyed out when
   its package manager doesn't exist on this machine (e.g. an APT package imported on Fedora).
2. Pick what to bring over, choose whether to restore the data, press *Import*.

Good to know:
- Programs are reinstalled with the package manager they came from, so the *same kind* of system works best.
  Flatpak, Homebrew, Nix, pipx, uv, Cargo and NPM programs work on any distribution that has those tools.
- You get the current version of each program, not the exact version you had.
- If some programs can't be installed, the others still are, and you get a list of the ones that failed. Their
  saved data stays in the file, so you can import again later.
- **Reinstall by hand:** AUR and Slackware packages, and anything that was installed from a local folder, a Git
  address or another non-standard place. They are in the list as a reminder, and their data can be restored.
- Cargo programs are compiled, which can take a while.
- AppImage files are stored inside the export and restored to `~/Applications`. An existing, different file with the
  same name is kept.
- Restoring data replaces files with the same name inside each program's own folder and touches nothing else.
  Close the programs first.
- **Keep the file private** if it includes data: it can contain logins and other personal settings. It is created so
  that only your user can read it, but it is not encrypted. Only import files you trust: it decides what gets
  installed and which settings your programs start with.

## Updates

On by default; **Preferences → Show the Updates section** switches it off. If the switch is greyed out, the app can't update
your operating system (for example NixOS, Guix System, Slackware or SteamOS): use its own tools. The sidebar
has the part *Updates*: *All updates*, plus one entry per package manager that has some.

- **Look for updates** (below the switch): once a day, once a week, once a month, or only when you ask. This needs no password. It
  happens when you open the window, or by itself with the [tray icon](#tray-icon).
- **Check for Updates** looks again right now. With APT,
  Zypper, APK, Portage and eopkg only the administrator can download new package lists, so the button asks for your
  password; until then you see what the system already knew.
- **Update All** installs everything in the section you are looking at. To update a single program, use the button in
  its row; for several, use selection mode (Ctrl+S).
- Some systems must be updated as a whole (Arch, Bazzite, openSUSE Tumbleweed…). Choosing one package there includes
  all the others, and the confirmation tells you.
- While installing, *Show details* shows the package manager's output. The window can't be closed until it's done.
- **Restart your computer** appears at the top when updates only take effect after a restart. The app never restarts
  by itself. On Nobara, core packages are prepared first and installed during that restart.
- On Debian-based systems, configuration files you edited are kept as they are.
- **Install updates automatically**: see below.
- **AUR** packages are listed but greyed out: update them in a terminal, where you can review their build scripts.

Save your work and close important programs before a big system update.

### Automatic updates

Switch on **Preferences → Install updates automatically**. As often as you chose to look for updates, Control Panel then installs
everything that needs no password, without asking: usually Flatpaks, Homebrew and your own NPM programs. The
[tray icon](#tray-icon) does this, so it is switched on too.

- **System packages** (RPM, APT, Pacman…), Snaps and AUR packages need your password. You are notified when there are some, and install them
  with one click.
- You are also notified about what was installed, and if something failed. Without a connection it waits until there is one.
- A program that is open keeps running in its old version until you start it again.
- With *Only when I ask*, nothing is installed by itself.
- [Distrobox boxes](#distrobox) have a switch of their own.
- Control Panel itself isn't updated this way if you installed it from a `.flatpak` file: install the newer file.

### Firmware

If `fwupd` is installed, as on most distributions, firmware updates of your mainboard, disks, docks or mice are listed too, as far as their makers
publish them on the Linux Vendor Firmware Service. They are never installed automatically or by *Update Everything* in the tray menu. Connect a laptop to its
charger, don't switch the computer off meanwhile, and restart when you are asked to: some firmware is written during the restart.

## Tray icon

Off by default. Switch on **Preferences → Show an icon in the system tray**. A small helper then keeps running when the window is closed,
and starts when you log in. Click the icon to open the window; its menu has:

- **Check for Updates** and **Update Everything** (if the Updates section is on). Updating starts right away, without another
  question, and asks for your password if your system needs it. You are notified when it is finished.
- **Quit**: closes the helper and the window. It returns when you log in or open Control Panel again; to get rid of it, switch it off in
  Preferences. While updates are being installed you can't quit.

A green arrow on the icon means that updates are available. You are also notified when a scheduled check finds some.

KDE Plasma, Cinnamon, XFCE, Budgie, MATE and LXQt show tray icons. GNOME needs the extension *AppIndicator and KStatusNotifierItem
Support*, which Ubuntu includes.

Switch the icon off before you uninstall Control Panel. Otherwise `~/.config/autostart/dev.controlpanel.Programs.Service.desktop`
stays behind; it does nothing any more and can be deleted.

## Install programs

On by default; **Preferences → Show the Install section** switches it off. Below the switch you see which sources your system
has. *Install programs* then appears in the sidebar.

**Discover**: without a search you see the most installed, trending, new and recently updated programs. *See all* or the buttons at the top
show one list, page by page; *Categories* has games, office, graphics and more. They come from Flathub, so it has to be set up, and
from the Snap Store if Snap is installed.

**Search**:

1. Type what you are looking for: a name ("gimp") or a description in English ("video editor"). All words must match.
2. Use the buttons below the search bar to see only one kind: RPM, Flatpak, Snap, AUR… Results appear as soon as each
   source answers.
3. Press **Install** and confirm. Click a result first if you want to see its version, size and source.

- You only see what your own system's sources offer for your computer's architecture. Other kinds of packages
  (for example `.deb` packages on Fedora) are never shown.
- The same program often exists in several kinds. If you don't know which to choose, take the Flatpak, or else your
  distribution's package.
- **AUR** appears on Arch-based systems if `yay` or `paru` is installed. Its packages are made by other users and nobody checks
  them: read the build script linked in the confirmation, and cancel if you don't trust it. You may be asked for your password
  more than once.
- **Bazzite, Silverblue and similar**: RPM packages become part of the system image and can be used after a restart.
  Flatpaks can be used immediately.
- **Flathub isn't set up**: press *Add Flathub* to get the largest source of Flatpak programs, for your user only.
- **More sources**: press *Sources…* (also in *Preferences*) to see where Flatpak programs come from, add another source or
  remove one. Programs from sources other than Flathub show the source's name. Sources you add are only for your user. Only add
  those you trust. A source can't be removed while installed programs come from it. Snap has only one store, the Snap
  Store; it appears by itself once `snapd` is installed.
- The first search with Nix can take a minute or more.

## Distrobox

Off by default. Switch on **Preferences → Show the Distrobox section**. It then has a heading of its own at the end of the sidebar.

A **box** is another Linux distribution inside yours. Use one to install programs that your distribution doesn't have, or to try things
out: what you install in a box doesn't change your system. Distrobox itself is included in Control Panel. The boxes are run by
**Podman**, which many distributions include; if it is missing, the section offers to install it. Docker works too.

**Make a box**: press **New Box…**, choose a distribution and its version, and press *Create*. Only then is it downloaded and set up, which
takes from one to several minutes and 1 to 4 GB. Nothing is on your computer before.

- **New releases appear by themselves.** The section asks the servers of the images which versions there are, at most every six hours; F5 asks
  at once. Versions that get no more updates disappear. Without a connection, you see the last known list. A new version can take a
  few days to appear, until its image is published. Arch, Kali, openSUSE Tumbleweed, Void and Wolfi have no versions: you always get the current state.
- A box stays on its version: *Update* doesn't turn Ubuntu 26.04 into 26.10. Make a new box for that.

- **Another image…**: any image that works with Distrobox, by its full address (`quay.io/toolbx-images/debian-toolbox:12`).
- **Keep it apart from your files** (on): the box gets its own home folder, `~/distrobox/<name>`, and can't see yours or your other drives
  (`/mnt`, `/media`). Everything that is installed, saved or set up in it stays in that folder, which you can open from your computer with
  *Open Folder*. Its programs can still be put into your menu. Switch it off if the programs in the box should use your own home folder,
  files and settings. This can't be changed later; make a new box instead.
- **Use the NVIDIA driver of this computer**: only shown if you have one.

**Use a box**: the buttons in its row, or click it for everything else.

| Action | What it does |
|---|---|
| **Open Terminal** | Opens your terminal inside the box. Install programs there with the tools of that distribution (`sudo apt install …`, `sudo dnf install …`, `sudo pacman -S …`); `sudo` needs no password. |
| **Open Folder** | Shows the home folder of the box in your file manager. |
| **Update** / **Update All** | Updates all packages in the box. One that wasn't running is stopped again afterwards. |
| **Stop** | Closes everything that runs in it. It starts again when you open a terminal. |
| **Delete Data…** | Empties the home folder of the box. The box and its programs stay. Not possible if it shares your own home folder. |
| **Uninstall…** | Deletes the box and everything installed in it; if you want, also its home folder and the downloaded image. |

**Update boxes automatically** in *Preferences* updates all of them as often as updates are looked for, otherwise once a week. It needs the
tray icon, which is switched on too.

Good to know:
- **A box is not a wall.** A box that shares your home folder can read and change all your files. One that is kept apart can't, but it still
  shares the screen, sound, network and `/tmp` with your system, so it isn't a complete sandbox either. Only install what you trust.
- On image-based systems (Silverblue, Bazzite…) Distrobox always shows `/var/home` inside boxes, so there a box can't be kept apart from your
  files; the dialog says so.
- To put a program of a box into your menu, type `distrobox-export --app <name>` in its terminal.
- Boxes made with Distrobox itself are shown and can be used here, and the other way round. Those made with `--root` are not shown.
- **Uninstall your boxes before you uninstall Control Panel together with its data**: they use the Distrobox files in
  `~/.var/app/dev.controlpanel.Programs/data/distrobox` and don't start without them. Installing Control Panel again and opening the section
  puts them back.

## Drivers

Off by default. Switch on **Preferences → Show the Drivers section**. It then has the heading *Hardware* in the sidebar, below the
programs and above Distrobox. It shows each graphics card with:

| Row | What it says |
|---|---|
| **Driver** | The driver in use and its version: NVIDIA's (with its open or proprietary kernel module), or one that is part of the kernel (Nouveau, AMDGPU, Radeon, Intel i915 or Xe) with the version of Mesa. |
| **State** | *Working*, *Restart to use…* (a new version is installed), or what is wrong: no driver, a kernel module that isn't built, Secure Boot that doesn't know its key. |
| **Comes from** | Nobara, RPM Fusion, the repositories of your distribution, NVIDIA's own installer, or the Linux kernel. |
| **Vulkan** | Whether the Vulkan driver for the card is installed. Games need it. |
| **Updates** | Updates of the driver's packages, if the Updates section found any. *Update…* installs them like any other update. |

Below that are the changes that are possible and safe on your system. Each one first asks your package manager what it would install
and remove, without changing anything, and shows that. Then it asks for your password and runs. Nothing happens before you confirm.

- **Install NVIDIA's driver**: the one your distribution recommends, from its own repositories. On Fedora it comes from RPM Fusion, which is
  added if needed; on Debian the non-free component has to be switched on first (the section says how). Building the kernel module takes a
  few minutes.
- **Switch to NVIDIA's open / proprietary kernel module**: for cards from 2018 on (GeForce RTX 20 and newer, GTX 16), for which NVIDIA
  recommends the open one. On Ubuntu also **Switch to** a newer driver version that Ubuntu recommends.
- **Uninstall NVIDIA's driver**: after a restart Nouveau, the open-source driver in the kernel, takes over. Firmware that Nouveau needs stays.
- **Add Vulkan support** and **Install the firmware** for AMD and Intel cards, if they are missing. Their drivers are part of the kernel and
  can't be removed here.
- **Enroll the key for Secure Boot**: if Secure Boot is on and a self-built kernel module (akmods, DKMS) isn't loaded. A terminal asks for a
  password of your choice; when the computer restarts, choose *Enroll MOK* on the blue screen and type it again.

After a change, restart the computer: the window reminds you.

Good to know:
- **Nobara** has its own NVIDIA drivers, already signed for Secure Boot. The section shows them, and *Open Nobara Driver Manager* starts Nobara's
  tool to install, switch between *Production* and *New Feature*, or remove them. Their updates come with the system's updates.
- A change is refused if it would remove essential packages (Mesa, the kernel, firmware, your desktop), and nothing is offered while a newer
  kernel waits for a restart (Fedora) or the running kernel was removed by an update.
- A driver that was installed with NVIDIA's own `.run` installer is left alone. Remove it with `sudo nvidia-uninstall` first.
- Cards older than 2014 (Kepler and older) have no current NVIDIA driver: Nouveau is the one that works. For cards from 2014 to 2017
  (Maxwell, Pascal, Volta), only the 580 series is offered, where the distribution has it.
- On image-based systems (Bazzite, Silverblue…) and on distributions that Control Panel doesn't know a method for, the section only shows the
  drivers and explains what to do.

## System information (Ctrl+I)

Also in the main menu and at the top of *Preferences*. It shows:

- **At the top**: your distribution, computer model and how long it has been running.
- **Live readings**, every two seconds: processor and memory, plus graphics if the driver reports it (AMD and
  NVIDIA). The *System disk* tile is updated when you press refresh.
- **Cards**: operating system, processor, graphics, memory (with each module), motherboard, displays, storage,
  network and, on laptops, the battery.
- **Drivers**: the driver each device uses and its version. *Included in the kernel* means it is updated together
  with the kernel. *No driver in use* on a graphics or network device usually means something needs installing.

**Copy System Report** puts everything on the clipboard as text, handy when asking for help. The computer's name and the names of the folders
where your disks are mounted are left out, and serial numbers, MAC and IP addresses are never read. Anything your hardware doesn't report is simply not shown.

## Preferences (Ctrl+,)

- **System Information**: opens the window described above.
- **Show the Updates section**: see [Updates](#updates).
- **Look for updates**: daily, weekly, monthly or only when you ask.
- **Install updates automatically**: see [Automatic updates](#automatic-updates).
- **Show the Free up space section**: see [Free up space](#free-up-space).
- **Show the Drivers section**: see [Drivers](#drivers).
- **Show the Distrobox section**, **Update boxes automatically**: see [Distrobox](#distrobox).
- **Show an icon in the system tray**: see [Tray icon](#tray-icon).
- **Show the Install section**: see [Install programs](#install-programs).
- **Open package files with Control Panel**: see [Opening package files](#opening-package-files).
- **Language**: *Same as the system* or any bundled language. The change is immediate.
  (Sizes and dates still follow your system locale.)
- **Color scheme**: system, light or dark.

Settings are stored in `~/.var/app/dev.controlpanel.Programs/config/controlpanel/settings.json`
(Flatpak) or `~/.config/controlpanel/settings.json` (from source).

## Default apps

Main menu → *Default Apps*: choose which program opens websites, e-mail, folders, pictures, videos, music, text files, PDF documents and
archives. Only programs that say they can open them are listed; a row is greyed out if there is nothing else to choose. The change is
immediate and for your user only. A program gets all the types of its kind that it can open; the others stay with the previous one.

## Autostart

Main menu → *Autostart* shows what starts when you log in. Every change is immediate and for your user only.

- **Programs**: *Add Program…* lists the programs of your menu. The switch turns an entry off without removing it; the trash button removes it from the
  list, never the program. Entries of your distribution can only be switched off. Parts of the desktop itself aren't listed, and Control Panel's
  own tray icon has its switch in *Preferences*.
- **Login scripts**: *Add Script…* and choose a file. It doesn't need permission to be executed; without a first line such as `#!/bin/bash` it runs with `sh`.
- **Logout scripts** run when you log out, restart or shut down. They can't show windows reliably, because the desktop may be gone already, and are
  stopped after a minute. With systemd each is a small service of your user (`controlpanel-logout-….service`). Without systemd, a helper waits for the end
  of the session, which needs elogind; it starts with your next login, and the system may give the script less time. Where neither is there, the button is greyed out.

The script stays where it is: if you move or delete the file, the list says so.

## Health check

Main menu → *Health Check* looks at your system without changing anything and without a password. Problems come first, with advice and, where there is
one, a button to the section that helps.

| Check | Reports |
|---|---|
| Disk space | less than 10 % free, unless that is still 50 GB or more (not on sticks) |
| Condition of the drives | a drive that says it is failing (through UDisks) |
| System services | services that stopped with an error; *Details* shows their last messages (systemd or OpenRC). A failed `dkms.service` doesn't count if your system has the drivers for the running kernel anyway |
| Restart | an update that needs one, or a running kernel that was replaced |
| Installed packages | half installed packages or missing dependencies (Debian, Ubuntu, Arch and their relatives) |
| Crashes | programs that crashed three times or more in the last seven days |
| Updates | updates that the *Updates* section found |

What can't be checked on your system isn't listed.

## Keyboard shortcuts

| Keys | Action |
|------|--------|
| Ctrl+F | Search |
| Ctrl+S | Select several programs |
| Ctrl+O | Open a package file |
| Ctrl+R / F5 | Rescan |
| Ctrl+I | System information |
| Ctrl+, | Preferences |
| Ctrl+Q | Quit |

## Troubleshooting

- **"Couldn't scan the system"**: the Flatpak needs the host-access permission. Check with
  `flatpak info --show-permissions dev.controlpanel.Programs` that it lists
  `org.freedesktop.Flatpak=talk`.
- **Changes don't show after editing the source**: if the Flatpak is installed and running, you are
  looking at the installed copy. Rebuild it (see BUILDING.md) or close it and use `./run-dev.sh`.
- **Password prompt never appears**: you need a polkit authentication agent (every normal desktop has one),
  and `pkexec` must be installed. Without it, root actions fail with a clear message; run them in a terminal.
- **"Control Panel needs Python 3.7 or newer"**: press *Install Python*, or install `python3` with your package manager and press *Try Again*.
- **A package manager is missing from the sidebar**: the app only shows what it can find. User-level tools are
  searched in `~/.cargo/bin`, `~/.local/bin`, Linuxbrew, `~/.nix-profile`, Guix, Volta and nvm. If yours lives
  elsewhere, add it to your login `PATH`.
- **"Couldn't read X packages" toast**: that one manager failed (for example a locked package database); the
  others still work. Close other package tools (Software, `apt`, `dnf`) and press F5.
- **Bazzite / Silverblue / other image-based systems**: only packages you layered with rpm-ostree are listed;
  apps from Flatpak, Homebrew and Distrobox appear in their own sections. Layered changes need a reboot.
- **NixOS**: only your own profile can be changed; packages in `configuration.nix` are declarative.

- **A box can't be created**: open the details of the error message. Usually there is no connection, the disk is full, or the address of the
  image is wrong. The development versions (Debian
  Testing and Unstable) and very new releases can have broken packages for a few days. If it was created but its setup failed, open its terminal to try again, or uninstall it.
- **No terminal opens**: none of the known ones was found. Set the variable `TERMINAL`, or copy the command from the details of the box.
- **"Couldn't check for updates"**: check your connection, and that no other package tool is running. On Arch-based
  systems install `pacman-contrib`.
- **"Couldn't search X"**: press *Details*. Usually there is no connection, or another package tool is running. Press Enter
  in the search bar to try again.
- **An installation fails with "Your programs or package lists are out of date"** (Arch, Void): install all updates first.
- **Memory modules are missing from System Information**: they come from `udevadm` (systemd 248 or newer). Without it
  only the total is shown.

## FAQ

**Is it safe?** Removals use your package manager's own command, system-critical packages are locked, and deleting
leftover data is limited to clearly app-specific folders in your home directory after you confirm.

**Does it use the network?** The app itself sends nothing. The package managers it runs do what they always do:
importing, installing and updating download programs, looking for updates contacts their servers, the Distrobox section asks the Fedora registry, Quay and Docker Hub for the available
versions, what you type in *Install programs* is sent to the
AUR, the Snap store and Homebrew where you have them (RPM, Flatpak and the other sources are searched on your computer), and some (such as `dnf`) may refresh their package lists while scanning.

**Why is a program's data not offered for deletion?** Folders are matched by exact name, and folders that several
programs share (such as `~/.config/systemd` or `~/.local/share/flatpak`) are never offered.

**Why does the Flatpak need host access?** A sandboxed app cannot see or remove programs outside its sandbox.
See the README for exactly which commands it runs.

## Opening package files

Double-click a package file, or choose *Open Package File…* in the main menu (Ctrl+O). You see what it is, what else will be
installed, and what is missing. Control Panel becomes the program that opens these files when it is started for the first time, and tells you
so. Switch off *Open package files with Control Panel* in Preferences to bring back the previous program.

A package for another distribution (a .deb on Fedora, for example) isn't installed, because it could damage your system.
*Search for…* looks for the same program in your own sources.

If the file can't be installed on your system, *Install in a Box…* puts it into a Distrobox box of a distribution it is made for: one you
already have (one that is kept apart from your files is preferred), or a new one that is kept apart (that downloads a few hundred megabytes).
Its programs then appear in your menu. The package's install scripts run in the box; only do this with packages you trust.

## Starting a program from a terminal

Click a program: *Run from a terminal* shows the command. Often it isn't the name of the program: OBS Studio is `obs`.

## Repairing updates on Nobara

*Repair updates* in the sidebar: use *Retry the update* first, and *Repair the system* if that isn't enough.
