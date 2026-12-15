"""Distrobox section, starting programs and automatic updates. Needs PyGObject, but no container engine, display or network.

Run:  python3 tests/test_boxes.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

TEMP = tempfile.TemporaryDirectory()
for _name in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
    os.environ[_name] = TEMP.name
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path[:0] = [SRC]

import backend  # noqa: E402
import boxes  # noqa: E402
import boxinfo  # noqa: E402
import distros  # noqa: E402
import i18n  # noqa: E402
import service  # noqa: E402
import runner  # noqa: E402
import state  # noqa: E402
import worker  # noqa: E402
from pm import registry, terminals  # noqa: E402

HOME = boxinfo.HOME
INFO = {"engine": "podman", "distrobox": "/d/distrobox"}
DAY = 86400


def container(name, home=None, running=True, **more):
    return {"Name": name, "ImageName": "quay.io/x:1", "Created": "2026-12-15T17:09:34Z", "SizeRootFs": 5,
            "State": {"Running": running}, "Config": {"Env": [f"HOME={home or HOME}", "A=b=c"], "Image": "x"}, **more}


def box(name="deb", **more):
    return boxes.Box(**{"name": name, "image": "i:1", "running": False, "created": "", "size": 0, "home": f"{HOME}/distrobox/{name}",
                        "own_home": True, "home_size": 0, "deletable": True, **more})


class Reading(unittest.TestCase):
    def test_describe(self):
        b = boxinfo.describe(container("/deb", f"{HOME}/distrobox/deb"), sizes=False)  # Docker puts a slash before the name
        self.assertEqual((b["name"], b["own_home"], b["created"], b["running"]), ("deb", True, "2026-12-15", True))
        self.assertFalse(boxinfo.describe(container("deb"), sizes=False)["own_home"])

    def test_names_of_systems(self):
        for image, name in (("quay.io/toolbx/ubuntu-toolbox:24.04", "Ubuntu 24.04"), ("docker.io/library/ubuntu:13.12", "Ubuntu 13.12"),
                            ("quay.io/toolbx-images/debian-toolbox:latest", "Debian"), ("docker.io/kalilinux/kali-rolling:latest", "Kali Linux"),
                            ("quay.io/toolbx-images/centos-toolbox:stream10", "CentOS Stream 10"),
                            ("registry.opensuse.org/opensuse/distrobox:20261214", "openSUSE Tumbleweed"), ("localhost:5000/fedora", "Fedora")):
            self.assertEqual(box(image=image).system[0], name)
        self.assertEqual(box(image="quay.io/toolbx/ubuntu-toolbox:22.04").system[1], "orange")
        self.assertEqual(box(image="example.org/a/b:c").system[0], "b:c")


class Deleting(unittest.TestCase):
    def test_only_folders_of_boxes(self):
        ok = boxinfo.deletable
        self.assertTrue(ok(f"{HOME}/distrobox/deb"))
        for bad in (HOME, "/", "/etc", f"{HOME}/Documents", f"{HOME}/.config/foo", f"{HOME}/distrobox/../Documents", f"{HOME}x/a/b"):
            self.assertFalse(ok(bad), bad)

    def test_not_shared_with_another_box(self):
        home = f"{HOME}/distrobox/deb"
        for other in (home, f"{home}/inner", f"{HOME}/distrobox"):
            self.assertFalse(boxinfo.deletable(home, [other]), other)
        self.assertTrue(boxinfo.deletable(home, [f"{HOME}/distrobox/debian", HOME]))

    def test_not_through_a_link(self):
        with tempfile.TemporaryDirectory() as home:
            home = os.path.realpath(home)
            os.makedirs(f"{home}/Documents/a")
            os.symlink(f"{home}/Documents", f"{home}/distrobox")
            with mock.patch.object(boxinfo, "HOME", home):
                self.assertFalse(boxinfo.deletable(f"{home}/distrobox/a"))

    def run_delete(self, found, name="deb", stopped="false", **more):
        """Returns the commands that were run, in a home folder with ~/distrobox/deb/file."""
        with tempfile.TemporaryDirectory() as home:
            home = os.path.realpath(home)
            os.makedirs(f"{home}/distrobox/deb/sub")
            calls = []

            def ask(cmd, timeout=0):
                calls.append(cmd)
                if "stop" in cmd:
                    return 125, "has active exec sessions"
                proc = subprocess.run(cmd[cmd.index("find"):], check=False)
                return proc.returncode, ""

            with mock.patch.multiple(boxinfo, HOME=home, engine=lambda: "podman", ask=ask, run=lambda *a, **k: stopped + "\n",
                                     boxes=lambda *_a, **_k: [dict(b, home=b["home"].replace("~", home)) for b in found]):
                boxinfo.delete(name, more.get("home", f"{home}/distrobox/deb"))
                return calls, os.path.isdir(f"{home}/distrobox/deb"), os.path.isdir(f"{home}/distrobox")

    def test_existing_box_keeps_the_empty_folder(self):
        calls, folder, _parent = self.run_delete([{"name": "deb", "home": "~/distrobox/deb", "running": True}])
        self.assertTrue(folder)
        self.assertEqual(calls[0][:2], ["podman", "stop"])  # Podman's error doesn't matter: it did stop
        self.assertEqual(calls[1][:3], ["podman", "unshare", "find"])

    def test_nothing_is_left_of_a_removed_box(self):
        self.assertEqual(self.run_delete([])[1:], (False, False))

    def test_refusals(self):
        with self.assertRaises(RuntimeError):  # still running
            self.run_delete([{"name": "deb", "home": "~/distrobox/deb", "running": True}], stopped="true")
        with self.assertRaises(RuntimeError):  # that isn't the home of this box
            self.run_delete([{"name": "deb", "home": "~/distrobox/other", "running": False}])
        with self.assertRaises(RuntimeError):  # another box uses it too
            self.run_delete([{"name": "two", "home": "~/distrobox/deb", "running": False}])


class Catalogue(unittest.TestCase):
    """The distributions to choose from."""
    NOW = 1_800_000_000

    def tags(self, **days):
        return [{"name": n.replace("_", ".").lstrip("v"), "start_ts": self.NOW - d * DAY} for n, d in days.items()]

    def test_only_what_is_still_rebuilt(self):
        tags = self.tags(v13=1, v12=1, v11=200, testing=1, edge=1, latest=1, **{"v13-1797249346": 1, "sha256-ab.sig": 1})
        self.assertEqual(distros.maintained(tags, self.NOW), ["13", "12", "testing"])
        self.assertEqual(distros.maintained(self.tags(latest=1), self.NOW), ["latest"])
        self.assertEqual(distros.maintained(self.tags(v3_9=2, v3_10=1), self.NOW), ["3.10", "3.9"])
        self.assertEqual(distros.maintained(self.tags(v13=300), self.NOW), [])  # given up
        self.assertEqual(distros.maintained([], self.NOW), [])

    def test_ubuntu(self):
        def ask(url):
            if "hub.docker.com" in url:
                return {"results": [{"name": n, "digest": d} for n, d in (
                    ("rolling", "b"), ("latest", "a"), ("29.04", "c"), ("28.10", "b"), ("28.04", "a"), ("27.10", "x"), ("24.04", "y"),
                    ("22.04", "z"), ("noble", "y"), ("28.04-20281101", "a"))]}
            return {"tags": [{"name": n} for n in ("28.04", "24.04", "27.10", "latest")]}

        with mock.patch.object(distros, "ask", ask):
            self.assertEqual(distros.ubuntu((2028, 12)), [
                ["28.10", "docker.io/library/ubuntu:28.10"],            # new, and not in Toolbx yet; 29.04 isn't released
                ["28.04 LTS", "quay.io/toolbx/ubuntu-toolbox:28.04"], ["24.04 LTS", "quay.io/toolbx/ubuntu-toolbox:24.04"]])

    def test_fedora(self):
        pages = {"tags/list?n=10000": json.dumps({"tags": ["9", "51", "52", "53", "52-x86_64", "latest", "rawhide"]}).encode(),
                 "manifests/latest": b"two", "manifests/53": b"three", "manifests/52": b"two", "manifests/51": b"one"}
        with mock.patch.object(distros, "download", lambda url, *_a: pages[url.split("fedora-toolbox/")[1]]):
            self.assertEqual([v for v, _image in distros.fedora()], ["52", "51"])

    def look(self, answer):
        reply = SimpleNamespace(returncode=0, stdout=json.dumps(answer), stderr="")
        with mock.patch.object(backend, "run_on_host", lambda *a, **k: reply):
            boxes.look_for_distros()
        return {d.id: d.versions for d in boxes.distros()}

    def test_keeping_the_list(self):
        self.addCleanup(lambda: os.path.exists(boxes._catalogue_path()) and os.remove(boxes._catalogue_path()))
        self.assertTrue(boxes.distros_due())
        found = self.look({"distros": {"ubuntu": [["13.12", "u:13.12"]], "debian": [["9", "d:9"]], "newone": [["1", "n:1"]],
                                       "evil": [["1", "--privileged"]]}, "failed": []})
        self.assertEqual((found["ubuntu"], found["newone"]), ([("13.12", "u:13.12")], [("1", "n:1")]))
        self.assertNotIn("evil", found)
        self.assertNotIn("alpine", found)          # no longer there
        self.assertIn("kali", found)               # isn't looked up
        self.assertEqual(boxes.distros()[-1].title, "Newone")
        self.assertFalse(boxes.distros_due())
        found = self.look({"distros": {"debian": [["10", "d:10"]]}, "failed": ["ubuntu", "toolbox"]})
        self.assertEqual((found["ubuntu"], found["debian"]), ([("13.12", "u:13.12")], [("10", "d:10")]))
        self.assertIn("newone", found)
        self.assertTrue(boxes.distros_due())       # something is missing: ask again
        with self.assertRaises(RuntimeError):      # offline
            self.look({"distros": {}, "failed": ["toolbox", "fedora", "ubuntu"]})
        self.assertIn("newone", {d.id for d in boxes.distros()})

    def test_damaged_file(self):
        self.addCleanup(lambda: os.remove(boxes._catalogue_path()))
        for text in ("", "[]", '{"time": 1}', '{"time": 1, "distros": {"a": [1]}}', '{"time": 1, "distros": 3}'):
            with open(boxes._catalogue_path(), "w", encoding="utf-8") as f:
                f.write(text)
            self.assertIn("fedora", {d.id for d in boxes.distros()}, text)


class Running(unittest.TestCase):
    """Starting programs."""

    def start(self, entries, commands=(), source="rpm", name="Foo", gio=True):
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for n, text in enumerate(entries):
                paths.append(f"{folder}/{n}.desktop")
                with open(paths[-1], "w", encoding="utf-8") as f:
                    f.write("[Desktop Entry]\nType=Application\n" + text)
            m = registry.BY_ID[source]
            with mock.patch.object(type(m), "launchers", lambda _s, _i: paths), \
                    mock.patch.object(type(m), "run_commands", lambda _s, _i: list(commands)), \
                    mock.patch.object(runner, "which", lambda _n: "gio" if gio else None), \
                    mock.patch.object(runner, "start", lambda argv, **k: calls.append(("window", argv)) and None), \
                    mock.patch.object(runner, "open_terminal", lambda argv, _cwd: calls.append(("terminal", argv)) or {"terminal": "x"}):
                runner.main({"item": {"key": "k", "source": source, "pkg": "foo", "name": name, "extra": {}}, "hint": "bye"})
        kind, argv = calls[0]
        return kind, [a.replace(folder + "/", "") for a in argv]

    def test_launcher(self):
        self.assertEqual(self.start(["Name=Other\nExec=a", "Name=Foo\nExec=b %U"]), ("window", ["gio", "launch", "1.desktop"]))
        self.assertEqual(self.start(["Name=Foo\nNoDisplay=true\nExec=a", "Name=X\nExec=b %U 'c d'"], gio=False),
                         ("window", ["b", "c d"]))

    def test_terminal(self):
        kind, argv = self.start(["Name=Foo\nExec=htop\nTerminal=true"])
        self.assertEqual((kind, argv[-2:]), ("terminal", ["htop", "bye"]))
        kind, argv = self.start([], ["rg"], "cargo")
        self.assertEqual((kind, argv[-2:]), ("terminal", ["rg", "bye"]))

    def test_appimage_has_a_window(self):
        kind, argv = self.start([], ["'/a b.AppImage'"], "appimage")
        self.assertEqual((kind, argv[-1]), ("window", "'/a b.AppImage'"))

    def test_nothing_to_start(self):
        with self.assertRaises(RuntimeError) as caught:
            self.start([])
        self.assertEqual(str(caught.exception), "")

    def test_what_can_be_run(self):
        def can(kind="app", **extra):
            return backend.can_run(SimpleNamespace(kind=kind, extra=extra))
        self.assertTrue(can())
        self.assertFalse(can("package") or can("unused") or can(runtime=True) or can(cask=True))

    def test_an_error_is_reported(self):
        self.assertIsNone(terminals.start(["true"]))
        self.assertIn("broken", terminals.start(["sh", "-c", "echo broken; exit 3"]))


class Names(unittest.TestCase):
    def test_check(self):
        for bad in ("", "-x", "a b", "a;b", "ä", "a" * 61, "$(x)", "a\n"):
            self.assertIsNotNone(boxes.check_name(bad, []), bad)
        self.assertIsNone(boxes.check_name("deb-13.1_x", []))
        self.assertIsNotNone(boxes.check_name("DEB", [box()]))

    def test_suggestions_are_valid_and_free(self):
        for image in [image for d in boxes.distros() for _version, image in d.versions]:
            self.assertTrue(boxes.is_image(image))
            self.assertIsNone(boxes.check_name(boxes.suggest_name(image, []), []), image)
        self.assertEqual(boxes.suggest_name("x/debian-toolbox:latest", [box("debian")]), "debian-2")
        self.assertEqual(boxes.suggest_name("", []), "box")

    def test_hostile_input(self):
        for image in ("", "-v/:/x", "a b", "$(x)", "a;b"):
            with self.assertRaises(ValueError):
                boxes.create_step(INFO, "deb", image)
        with self.assertRaises(ValueError):
            boxes.update_steps(INFO, [box("--all")])


class Scripts(unittest.TestCase):
    """The shell scripts, with fake programs that write down how they are called."""

    def run_step(self, step, state_="", fail="", address_id="new"):
        with tempfile.TemporaryDirectory() as folder:
            log = f"{folder}/log"
            for name in ("distrobox", "podman"):
                with open(f"{folder}/{name}", "w", encoding="utf-8") as f:
                    f.write(f'#!/bin/sh\necho "{name} $*" >> {log}\ncase "{name} $*" in\n'
                            f'  *Running*) [ -f {folder}/gone ] && exit 125; [ -f {folder}/made ] && echo true && exit 0;\n'
                            f'    [ -n "{state_}" ] && echo "{state_}" && exit 0; exit 125;;\n'
                            f'  *.Image*) echo old;;\n  *.Id*) echo {address_id};;\n  *ExecIDs*) echo 0;;\n  "distrobox create"*) touch {folder}/made;;\n'
                            f'  "distrobox rm"*) touch {folder}/gone;;\nesac\ncase "{name} $*" in "{fail or "-"}"*) exit 1;; esac\n')
                os.chmod(f"{folder}/{name}", 0o755)
            argv = [a.replace("/d/distrobox", f"{folder}/distrobox") if a == "/d/distrobox" else a for a in step.argv]
            argv[argv.index("podman")] = f"{folder}/podman"
            code = subprocess.run(argv, capture_output=True, check=False).returncode
            with open(log, encoding="utf-8") as f:
                return code, [line for line in f.read().splitlines() if "inspect" not in line]

    def test_create(self):
        code, calls = self.run_step(boxes.create_step(INFO, "deb", "i:1", "/h/deb", True))
        self.assertEqual((code, calls), (0, ["podman pull i:1", "distrobox create --yes --no-entry --image i:1 --name deb "
                                             f"--pre-init-hooks {boxes._HOOK} --home /h/deb --nvidia",
                                             "distrobox enter --name deb --no-workdir --no-tty -- true"]))

    def test_create_stops_after_a_failure(self):
        code, calls = self.run_step(boxes.create_step(INFO, "deb", "i:1"), fail="distrobox create")
        self.assertEqual((code, len(calls)), (1, 2))

    def test_failed_setup_shows_the_log(self):
        code, calls = self.run_step(boxes.create_step(INFO, "deb", "i:1"), fail="distrobox enter")
        self.assertEqual((code, calls[-1]), (1, "podman logs --tail 80 deb"))

    def test_create_without_connection(self):
        """An image that is here already will do; the fake Podman has every image."""
        self.assertEqual(self.run_step(boxes.create_step(INFO, "deb", "i:1"), fail="podman pull")[0], 0)

    def test_existing_box_is_not_replaced(self):
        self.assertEqual(self.run_step(boxes.create_step(INFO, "deb", "i:1"), "false"), (1, []))

    def test_update(self):
        step = boxes.update_steps(INFO, [box()])[0]
        self.assertEqual(self.run_step(step, "true"), (0, ["distrobox upgrade deb"]))
        self.assertEqual(self.run_step(step, "false"), (0, ["distrobox upgrade deb", "podman stop -t 5 deb"]))
        self.assertEqual(self.run_step(step, "false", fail="distrobox upgrade")[0], 1)
        self.assertEqual(self.run_step(step), (1, []))  # Distrobox would make a new box

    def test_remove(self):
        self.assertEqual(self.run_step(boxes.remove_step(INFO, box(), True), "true"),
                         (0, ["distrobox rm --force deb", "podman image rm old"]))
        removed = boxes.remove_step(INFO, box(), True)  # "old" has several addresses, or is in use
        self.assertEqual(self.run_step(removed, "true", fail="podman image rm", address_id="old")[1][1:],
                         ["podman image rm old", "podman image rm i:1"])
        self.assertEqual(self.run_step(removed, "true", fail="podman image rm")[1][1:], ["podman image rm old"])  # i:1 is a newer one
        self.assertEqual(self.run_step(boxes.remove_step(INFO, box(), False), "true"), (0, ["distrobox rm --force deb"]))
        self.assertEqual(self.run_step(boxes.remove_step(INFO, box(), True)), (1, []))

    def test_stop(self):
        self.assertEqual(self.run_step(boxes.stop_step(INFO, box()), "false", fail="podman stop")[0], 0)
        self.assertEqual(self.run_step(boxes.stop_step(INFO, box()), "true")[0], 1)


class Files(unittest.TestCase):
    def test_deploy(self):
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(f"{folder}/new")
            with open(f"{folder}/new/distrobox", "w", encoding="utf-8") as f:
                f.write("1")
            target = f"{folder}/a/b"
            boxes._deploy(f"{folder}/new", target)
            first = os.stat(f"{target}/distrobox")
            self.assertTrue(first.st_mode & 0o100)
            boxes._deploy(f"{folder}/new", target)
            self.assertEqual(os.stat(f"{target}/distrobox").st_ino, first.st_ino)  # nothing to do
            with open(f"{folder}/new/distrobox", "w", encoding="utf-8") as f:
                f.write("2")
            boxes._deploy(f"{folder}/new", target)
            with open(f"{target}/distrobox", encoding="utf-8") as f:
                self.assertEqual(f.read(), "2")
            self.assertEqual(os.listdir(target), ["distrobox"])


class Terminals(unittest.TestCase):
    def test_command_lines(self):
        self.assertEqual(terminals.terminal_argv("konsole", ["k"], ["a", "b c"]), ["k", "-e", "a", "b c"])
        self.assertEqual(terminals.terminal_argv("tilix", ["t"], ["a", "b c"]), ["t", "-e", "a 'b c'"])
        self.assertEqual(terminals.terminal_argv("kitty", ["k"], ["a"]), ["k", "a"])

    def test_preference(self):
        with mock.patch.multiple(terminals, which=lambda n: f"/bin/{n}", run=lambda *a, **k: "", read_text=lambda p: ""), \
                mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "KDE", "TERMINAL": ""}):
            self.assertEqual(terminals.terminals()[0][0], "konsole")
            with mock.patch.dict(os.environ, {"TERMINAL": "/usr/bin/kitty"}):
                self.assertEqual(terminals.terminals()[0][0], "kitty")


class Automatic(unittest.TestCase):
    ON = {"updates": True, "auto_update": True, "update_interval": "daily", "boxes": True, "box_updates": True}

    def setUp(self):
        if os.path.exists(state.path()):
            os.remove(state.path())
        i18n.save_settings(self.ON)

    def due(self, settings, **data):
        state.save(**{"time": time.time(), **data})
        s = service.Service.__new__(service.Service)
        s.settings = settings
        return s.due()

    def test_schedule(self):
        now = time.time()
        self.assertEqual(self.due(self.ON), "auto")
        self.assertEqual(self.due(self.ON, auto=now), "boxes")
        self.assertIsNone(self.due(self.ON, auto=now, boxes=now))
        self.assertEqual(self.due(self.ON, auto=now - DAY - 1, boxes=now), "auto")
        self.assertIsNone(self.due({"updates": True}))

    def test_never_unless_switched_on(self):
        self.assertIsNone(state.auto_interval({**self.ON, "update_interval": "manual"}, "auto"))
        self.assertIsNone(state.auto_interval({**self.ON, "updates": False}, "auto"))
        self.assertIsNone(state.auto_interval({**self.ON, "boxes": False}, "boxes"))
        self.assertIsNone(state.auto_interval({**self.ON, "box_updates": False}, "boxes"))
        self.assertEqual(state.auto_interval({**self.ON, "update_interval": "manual"}, "boxes"), "weekly")
        self.assertEqual(state.auto_interval({**self.ON, "updates": False}, "boxes"), "weekly")

    def test_silent(self):
        def silent(argv, source="flatpak"):
            return backend.is_silent(backend.Step("", argv, [SimpleNamespace(source=source)]))
        self.assertTrue(silent(["flatpak", "update"]))
        self.assertFalse(silent(["pkexec", "dnf"], "rpm"))
        self.assertFalse(silent(["yay"], "aur"))

    def run_worker(self, mode, offline=False, box_result=(1, [])):
        events, ran = [], []

        def record(key, source):
            return {"key": key, "source": source, "pkg": key, "name": key, "summary": "", "version": "2", "size": 1, "kind": "update",
                    "protected": False, "extra": {}}

        def run(step, on_line=None):
            ran.append(step.argv[0])
            return SimpleNamespace(ok=True, output="", step=step, done=step.items)

        def update_all(_on_step):
            ran.append("boxes")
            return box_result

        with mock.patch.multiple(
                backend, scan=mock.DEFAULT, can_update_os=lambda: True, run_step=run, needs_restart=lambda r: False,
                run_on_host=lambda *a, **k: SimpleNamespace(returncode=2 if offline else 0),
                build_refresh_steps=lambda: self.fail("that asks for a password") if mode == "auto" else [],
                check_updates=lambda fresh: {"updates": [record("a", "flatpak"), record("b", "rpm")], "errors": {}, "restart": False},
                complete_selection=lambda items, _all: items,
                build_update_steps=lambda items, _all: [backend.Step(i.key, ["pkexec" if i.source == "rpm" else "flatpak"], [i], update=True)
                                                        for i in items]), \
                mock.patch.object(boxes, "update_all", update_all), \
                mock.patch.object(worker, "say", lambda event, **f: events.append(f)):
            worker.main(mode)
        return events[-1], ran

    def test_only_without_password(self):
        result, ran = self.run_worker("auto")
        self.assertEqual(ran, ["flatpak"])
        self.assertEqual((result["installed"], result["count"]), (1, 1))
        self.assertGreater(state.load()["auto"], 0)

    def test_everything_includes_boxes(self):
        self.assertEqual(self.run_worker("update")[1], ["flatpak", "pkexec", "boxes"])

    def test_offline_waits(self):
        for mode in ("auto", "boxes"):
            self.assertEqual(self.run_worker(mode, offline=True), ({"busy": True}, []))
        self.assertEqual((state.load()["auto"], state.load()["boxes"]), (0, 0))

    def test_boxes(self):
        result, ran = self.run_worker("boxes", box_result=(1, ["deb: no"]))
        self.assertEqual((ran, result["failed"]), (["boxes"], ["deb: no"]))
        self.assertGreater(state.load()["boxes"], 0)


class Bundle(unittest.TestCase):
    def test_runs_on_the_host(self):
        code = backend.bundle("boxinfo.py", {"mode": "delete", "name": "x", "home": "/etc"})
        with tempfile.TemporaryDirectory() as empty:  # no container engine in there
            out = subprocess.run([sys.executable, "-"], input=code, capture_output=True, text=True, check=False,
                                 env={"PATH": empty, "HOME": empty}).stdout
        self.assertIn("Refusing", json.loads(out)["error"])


if __name__ == "__main__":
    unittest.main()
