# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Tests for "Free up space": what is offered, and that deleting it touches nothing else.

Run:  python3 tests/test_space.py
"""
import ast
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import backend  # noqa: E402
import space  # noqa: E402
from pm import base  # noqa: E402

HEAD = "Package         Arch   Version                 Repository                  Size\nRemoving:\n"
KERNEL = " kernel-core    x86_64 0:7.3.7-201.nobara.fc44 nobara-kernel-mainline  29.7 MiB\n"
MODULE = " kmod-nvidia-7.3.7-201.nobara.fc44.x86_64 x86_64 0:620.85-1.fc44 @commandline  10.0 MiB\n"


def write(path, size=5000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)


def names(item):
    return [e["name"] for e in item["entries"]]


class OldVersions(unittest.TestCase):
    def test_snaps(self):
        text = ("Name     Version  Rev    Tracking       Publisher   Notes\n"
                "core22   2024     1000   latest/stable  canonical   base,disabled\n"
                "core22   2025     1100   latest/stable  canonical   base\n"
                "firefox  140      5000   latest/stable  mozilla     -\n"
                "firefox  139      4900   latest/stable  mozilla     disabled\n"
                "vlc      3.0      7      latest/stable  videolan    disabled\n")
        with tempfile.TemporaryDirectory() as tmp:
            write(f"{tmp}/firefox_4900.snap", 9000)
            found = space.old_snaps(text, tmp)
        # VLC was switched off by the user: that is its only version.
        self.assertEqual(found["commands"], [["snap", "remove", "core22", "--revision=1000"], ["snap", "remove", "firefox", "--revision=4900"]])
        self.assertEqual((found["size"], found["root"]), (9000, True))
        self.assertIsNone(space.old_snaps(text.splitlines()[0] + "\n"))

    def test_nix_keeps_the_current_and_the_two_newest_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in range(1, 13):
                os.mkdir(f"{tmp}/store{n}")
                os.symlink(f"{tmp}/store{n}", f"{tmp}/system-{n}-link")
            os.symlink("system-12-link", f"{tmp}/system")
            self.assertEqual([n for n, _l in space.nix_generations(f"{tmp}/system")], list(range(1, 10)))
            os.remove(f"{tmp}/system")
            os.symlink("system-3-link", f"{tmp}/system")  # the user went back
            self.assertEqual([n for n, _l in space.nix_generations(f"{tmp}/system")], [1, 2, *range(4, 11)])


class Reading(unittest.TestCase):
    def test_journal(self):
        text = "Archived and active journals take up {} in the file system."
        self.assertEqual(space.journal_size(text.format("1.5G")), int(1.5 * 1024 ** 3))
        self.assertEqual(space.journal_size(text.format("800M")), 800 * 1024 ** 2)
        self.assertEqual(space.journal_size("No journal files were found."), 0)

    def test_other_disks(self):
        def line(folder, source, kind="ext4"):
            return f"1 2 8:1 / {folder} rw shared:1 - {kind} {source} rw\n"
        text = (line("/", "/dev/n1p3") + line("/home", "/dev/n1p4") + line("/boot/efi", "/dev/n1p1") + line("/dev/shm", "tmpfs", "tmpfs")
                + line("/mnt/HDD", "/dev/sda1") + line("/run/media/me/My\\040disk", "/dev/sdb1") + line("/snap/x/1", "/dev/loop3")
                + line("/mnt/again", "/dev/sda1") + line("/mnt/nas", "nas:/share", "nfs"))
        with mock.patch.object(space, "HOME", "/home/me"):
            self.assertEqual(space.other_disks(text), ["/mnt/HDD", "/run/media/me/My disk"])
            # Subvolumes of one partition: nothing else is there.
            self.assertEqual(space.other_disks(line("/", "/dev/a") + line("/home", "/dev/a") + line("/data", "/dev/a")), [])

    def test_small_journal_is_not_offered(self):
        with mock.patch.object(space, "which", return_value="/x"), mock.patch.object(space, "run", return_value="take up 100M in"):
            self.assertIsNone(space.journal())

    def test_crashed_program(self):
        self.assertEqual(base.crashed_program("core.Discord.1000.05b7.132039.1798481106000000.zst"), "Discord")
        self.assertEqual(base.crashed_program("core.open-mountain\\x2ex.1000.05b7.13.17.zst"), "open-mountain.x")
        self.assertEqual(base.crashed_program("_usr_bin_foo.bar.1000.crash"), "/usr/bin/foo.bar")

    def test_long_lists_are_cut(self):
        found = space.item("packages", 1, [], entries=[space.entry(str(n), n) for n in range(space.ENTRIES + 5)])
        self.assertEqual((len(found["entries"]), found["more"]), (space.ENTRIES, 5))


class Kernels(unittest.TestCase):
    COMMAND = space.kernels_command(True)

    def test_old_ones_with_their_modules(self):
        found = space.old_kernels(HEAD + KERNEL + MODULE, "7.3.8-201.nobara.fc44.x86_64", self.COMMAND)
        self.assertEqual(names(found), ["kernel-core 7.3.7-201.nobara.fc44", "kmod-nvidia-7.3.7-201.nobara.fc44.x86_64 620.85-1.fc44"])
        self.assertEqual(found["commands"], [["dnf", "remove", "--oldinstallonly", "--limit=2", "-y"]])
        self.assertGreater(found["size"], 39 * 1024 ** 2)

    def test_never_the_running_one(self):
        self.assertIsNone(space.old_kernels(HEAD + KERNEL, "7.3.7-201.nobara.fc44.x86_64", self.COMMAND))

    def test_not_if_anything_else_would_go(self):
        other = " gnome-shell    x86_64 0:49.1-1.fc44           fedora                      10.0 MiB\n"
        self.assertIsNone(space.old_kernels(HEAD + KERNEL + other, "7.3.8-201.nobara.fc44.x86_64", self.COMMAND))
        self.assertIsNone(space.old_kernels("Nothing to do.\n", "7.3.8", self.COMMAND))


class Folders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "my home")
        self.trash = os.path.join(self.home, ".local/share/Trash")
        patch = mock.patch.object(space, "HOME", self.home)
        patch.start()
        self.addCleanup(patch.stop)

    def delete(self, item):
        for step in backend.build_space_steps(item, "x"):
            subprocess.run(step.argv, check=True)

    def test_trash_is_emptied_and_links_are_not_followed(self):
        precious = os.path.join(self.home, "Documents/precious.txt")
        write(precious)
        write(os.path.join(self.trash, "files/old folder/a.txt"))
        write(os.path.join(self.trash, "info/old folder.trashinfo"), 50)
        os.symlink(os.path.dirname(precious), os.path.join(self.trash, "files/link"))
        os.chmod(os.path.join(self.trash, "files/old folder"), 0o500)  # no write permission
        found = space.trash()
        self.assertEqual(names(found), ["old folder", "link"])
        self.assertGreaterEqual(found["entries"][0]["size"], 5000)
        self.assertLess(found["entries"][1]["size"], 5000)  # what the link leads to doesn't count
        self.assertFalse(found["root"])
        self.delete(found)
        self.assertEqual(os.listdir(os.path.join(self.trash, "files")), [])
        self.assertTrue(os.path.exists(precious))
        self.assertIsNone(space.trash())

    def test_trash_says_where_it_was(self):
        write(os.path.join(self.trash, "files/a.2.txt"))
        os.makedirs(os.path.join(self.trash, "info"))
        with open(os.path.join(self.trash, "info/a.2.txt.trashinfo"), "w") as f:
            f.write(f"[Trash Info]\nPath={self.home.replace(' ', '%20')}/My%20files/a.txt\nDeletionDate=2026-12-01T10:00:00\n")
        found = space.trash()["entries"][0]
        self.assertEqual((found["name"], found["where"]), ("a.txt", "~/My files"))
        self.assertGreater(found["date"], 0)

    def test_only_previews_and_never_the_pictures(self):
        picture = os.path.join(self.home, "Pictures/a.png")
        write(picture)
        folder = os.path.join(self.home, ".cache/thumbnails")
        for name in ("large/1.png", "large/2.png", "normal/3.png"):
            write(os.path.join(folder, name))
        found = space.thumbnails()
        self.assertEqual({e["name"]: e["count"] for e in found["entries"]},
                         {"~/.cache/thumbnails/large": 2, "~/.cache/thumbnails/normal": 1})
        self.delete(found)
        self.assertEqual(os.listdir(folder), [])
        self.assertTrue(os.path.exists(picture))

    def test_trash_of_another_disk(self):
        disk = os.path.join(self.home, "HDD")
        base = os.path.join(disk, f".Trash-{os.getuid()}")
        write(os.path.join(disk, "keep.txt"))
        write(os.path.join(disk, ".Trash-99999/files/other user.txt"))
        write(os.path.join(base, "files/a.txt"))
        os.makedirs(os.path.join(base, "info"))
        with open(os.path.join(base, "info/a.txt.trashinfo"), "w") as f:
            f.write("[Trash Info]\nPath=Films/a.txt\n")
        with mock.patch.object(space, "PARTS", (lambda: None,)), mock.patch.object(space, "mounted", return_value=[disk]):
            found, = space.main()["items"]
        self.assertEqual((found["id"], found["entries"][0]["where"]), ("trash:" + disk, "~/HDD/Films"))
        self.delete(found)
        self.assertEqual(os.listdir(os.path.join(base, "files")), [])
        self.assertTrue(os.path.exists(os.path.join(disk, "keep.txt")))
        self.assertTrue(os.path.exists(os.path.join(disk, ".Trash-99999/files/other user.txt")))
        self.assertEqual(list(space.trash_on(disk)), [])

    def test_names_that_are_no_text(self):
        write(os.path.join(self.trash, os.fsdecode(b"files/caf\xe9.txt")))
        found = space.trash()
        self.assertEqual(names(found), ["caf?.txt"])
        self.delete(found)
        self.assertEqual(os.listdir(os.path.join(self.trash, "files")), [])

    def test_linked_trash_of_another_disk_is_left_alone(self):
        disk = os.path.join(self.home, "HDD")
        write(os.path.join(self.home, "Documents/files/a.txt"))
        os.makedirs(disk)
        os.symlink(os.path.join(self.home, "Documents"), os.path.join(disk, f".Trash-{os.getuid()}"))
        self.assertEqual(list(space.trash_on(disk)), [])

    def test_a_linked_folder_is_left_alone(self):
        write(os.path.join(self.home, "Pictures/a.png"))
        os.makedirs(os.path.join(self.home, ".cache"))
        os.symlink(os.path.join(self.home, "Pictures"), os.path.join(self.home, ".cache/thumbnails"))
        self.assertIsNone(space.thumbnails())

    def test_nothing_there(self):
        self.assertIsNone(space.trash())
        self.assertIsNone(space.thumbnails())

    def test_only_crash_reports(self):
        folder = os.path.join(self.home, "coredump")
        write(os.path.join(folder, "core.app.1.zst"))
        write(os.path.join(folder, "notes.txt"))
        with mock.patch.object(space, "CRASHES", ((folder, "core.*"), ("/nonexistent", "*.crash"))):
            found = space.crashes()
        self.assertTrue(found["root"])
        self.assertEqual([(e["name"], e["count"]) for e in found["entries"]], [("app", 1)])
        with mock.patch.dict(backend.SYSTEM, {"root": True}):  # no pkexec in a test
            self.delete(found)
        self.assertEqual(os.listdir(folder), ["notes.txt"])

    def test_pacman_keeps_what_is_installed(self):
        folder = os.path.join(self.home, "pkg")
        for name in ("mesa-24.3-1-x86_64.pkg.tar.zst", "mesa-24.2-1-x86_64.pkg.tar.zst", "gone-app-1.0-2-any.pkg.tar.zst"):
            write(os.path.join(folder, name))
        with mock.patch.object(space, "run", return_value="mesa 24.3-1\n"):
            files, command = space.pacman_cache(folder)[0]
        self.assertEqual({e["name"] for e in files}, {n for n in os.listdir(folder) if "24.3" not in n})
        self.assertEqual(command, ["pacman", "-Sc", "--noconfirm"])
        with mock.patch.object(space, "run", return_value=""):  # pacman didn't answer
            self.assertEqual(space.pacman_cache(folder), [])


class Whole(unittest.TestCase):
    def test_one_failure_doesnt_hide_the_rest(self):
        def broken():
            raise OSError("no")
        with mock.patch.object(space, "mounted", return_value=[]), mock.patch.object(space, "PARTS", (broken, lambda: space.item("trash", 5, []), lambda: None)):
            answer = space.main()
        self.assertEqual([i["id"] for i in answer["items"]], ["trash"])
        self.assertEqual(answer["errors"], ["broken: no"])

    def test_one_password(self):
        with mock.patch.dict(backend.SYSTEM, {"root": False}):
            steps = backend.build_space_steps(space.item("packages", 1, [["apt-get", "clean"], ["dnf", "clean", "packages"]], root=True), "x")
        self.assertEqual([s.argv for s in steps], [["pkexec", "sh", "-c", "apt-get clean && dnf clean packages"]])

    def test_every_item_has_a_text(self):
        with open(os.path.join(os.path.dirname(space.__file__), "ui", "space_ui.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        table = next(n.value for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "ITEMS")
        self.assertEqual({k.value for k in table.keys}, {"trash", "crashes", "journal", "thumbnails", "packages", "kernels", "snaps", "nix"})

    def test_host_code_runs_on_python_3_7(self):
        with open(space.__file__, encoding="utf-8") as f:
            ast.parse(f.read(), feature_version=(3, 7))


if __name__ == "__main__":
    unittest.main()
