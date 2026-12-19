# Building and releasing

## Requirements

- `flatpak` and Flathub enabled
- `flatpak-builder` (either from your distro, or the Flatpak: `flatpak install flathub org.flatpak.Builder`)
- The GNOME runtime/SDK the manifest uses:

```sh
flatpak install flathub org.gnome.Platform//50 org.gnome.Sdk//50
```

## Build and install locally

```sh
flatpak run org.flatpak.Builder --user --force-clean --install --repo=repo \
    build-dir dev.controlpanel.Programs.yml
flatpak run dev.controlpanel.Programs
```

(With a distro-packaged builder, replace `flatpak run org.flatpak.Builder` with `flatpak-builder`.)

The builder downloads the [Distrobox](https://github.com/89luca89/distrobox) release named in the manifest. To update it, change the address and
the `sha256`, run the tests, and try creating, updating and uninstalling a box. `./run-dev.sh` uses the Distrobox of your system, if there is one.

Run it again after every change: the installed app is a copy and does not follow the source folder.

## Create the distributable `.flatpak` bundle

```sh
mkdir -p dist
flatpak build-bundle \
    --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    repo dist/ControlPanel-1.9.0-x86_64.flatpak dev.controlpanel.Programs master
```

`--runtime-repo` makes `flatpak install` fetch the GNOME runtime automatically on machines that don't have it.

Users install it with:

```sh
flatpak install --user ControlPanel-1.9.0-x86_64.flatpak
```

## Publishing a release on GitHub

0. Run the tests: all `python3 tests/test_*.py` files.
1. Bump the version in `src/main.py` (`VERSION`), the manifest `<release>` in
   `dev.controlpanel.Programs.metainfo.xml`, and `CHANGELOG.md`.
2. Rebuild the bundle (above).
3. `git tag 1.9.0 && git push origin main 1.9.0`
4. On GitHub: *Releases → Draft a new release*, pick the tag, attach `dist/ControlPanel-<version>-x86_64.flatpak`.

The `.flatpak` bundle is a build artefact, so it is git-ignored: attach it to the release instead of committing it.

## Notes

- The bundle only targets `x86_64` because it was built on x86_64. Build on an aarch64 machine (or with
  `--arch=aarch64` and QEMU) for ARM.
- Submitting to Flathub requires a proper app id on a domain/GitHub namespace you own
  (e.g. `io.github.<user>.ControlPanel`) and a screenshot in the metainfo file. Rename the id in the
  manifest, `.desktop`, `.metainfo.xml`, icon file and `APP_ID` in `src/launcher.py` if you go that way.
  Flathub also reviews broad permissions such as `--talk-name=org.freedesktop.Flatpak` strictly.
