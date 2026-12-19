# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Schedule, shared state, background worker, tray menu and catalogue pages. Needs neither a display nor a network."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

TEMP = tempfile.TemporaryDirectory()
os.environ["XDG_CACHE_HOME"] = os.environ["XDG_CONFIG_HOME"] = TEMP.name
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path[:0] = [SRC]

import backend  # noqa: E402
import launcher  # noqa: E402
import service  # noqa: E402
import state  # noqa: E402
import worker  # noqa: E402
from pm import registry  # noqa: E402

DAY = 86400


def update(key, **more):
    return {"key": key, "source": "flatpak", "pkg": key, "name": key, "summary": "", "version": "2", "size": 1,
            "kind": "update", "protected": False, "extra": {}, **more}


class StateCase(unittest.TestCase):
    def setUp(self):
        if os.path.exists(state.path()):
            os.remove(state.path())


class Schedule(StateCase):
    def due(self, age, chosen, **more):
        return state.is_due({"time": time.time() - age, "errors": {}, "updates": [], **more}, chosen)

    def test_intervals(self):
        self.assertTrue(self.due(DAY + 1, "daily"))
        self.assertFalse(self.due(DAY - 60, "daily"))
        self.assertFalse(self.due(6 * DAY, "weekly"))
        self.assertTrue(self.due(8 * DAY, "weekly"))
        self.assertFalse(self.due(29 * DAY, "monthly"))
        self.assertTrue(self.due(31 * DAY, "monthly"))

    def test_manual_never_checks(self):
        self.assertFalse(state.is_due(state.load(), "manual"))
        self.assertTrue(state.is_due(state.load(), "daily"))

    def test_failed_check_is_repeated_sooner(self):
        self.assertTrue(self.due(2 * 3600, "monthly", errors={"rpm": "offline"}))
        self.assertFalse(self.due(60, "monthly", errors={"rpm": "offline"}))

    def test_unknown_setting(self):
        self.assertEqual(state.interval({"update_interval": "yearly"}), "daily")
        self.assertEqual(state.interval({}), "daily")


class State(StateCase):
    def test_damaged_file(self):
        for text in ("", "[]", "{", '{"time": "x", "updates": 3}'):
            with open(state.path(), "w", encoding="utf-8") as f:
                f.write(text)
            self.assertEqual((state.load()["time"], state.load()["updates"]), (0, []))

    def test_save_keeps_the_rest(self):
        state.save(time=5, updates=[update("a")])
        state.save(restart=False)
        self.assertEqual(state.load()["updates"][0]["key"], "a")

    def test_restart_hint_ends_with_a_restart(self):
        state.save(time=time.time(), restart=True)
        self.assertTrue(state.load()["restart"])
        with mock.patch.object(state, "boot_time", return_value=time.time() + 5):
            self.assertFalse(state.load()["restart"])

    def test_lock(self):
        first = state.install_lock()
        self.assertIsNone(state.install_lock())
        first.close()
        second = state.install_lock()
        self.assertIsNotNone(second)
        second.close()


class Worker(StateCase):
    def run_worker(self, mode, updates, ok=True, errors=None):
        events, steps = [], []

        def build(items, _all):
            return [SimpleNamespace(label=i.name, items=[i]) for i in items]

        def run(step, on_line=None):
            steps.append(step.label)
            return SimpleNamespace(ok=ok, output="it failed", step=step, done=step.items if ok else [])

        with mock.patch.multiple(backend, scan=mock.DEFAULT, can_update_os=lambda: True, build_refresh_steps=lambda: [],
                                 check_updates=lambda fresh: {"updates": updates, "errors": errors or {}, "restart": False},
                                 complete_selection=lambda items, _all: [i for i in items if not i.protected],
                                 build_update_steps=build, run_step=run, needs_restart=lambda r: False), \
                mock.patch.object(worker, "say", lambda event, **f: events.append((event, f))):
            worker.main(mode)
        return events, steps

    def test_check_installs_nothing(self):
        events, steps = self.run_worker("check", [update("a"), update("b", protected=True)])
        self.assertEqual((events, steps), ([("done", {"count": 1, "errors": {}})], []))
        self.assertEqual(len(state.load()["updates"]), 2)

    def test_update(self):
        events, steps = self.run_worker("update", [update("a"), update("b")])
        self.assertEqual(steps, ["a", "b"])
        self.assertEqual(events[-1][1]["installed"], 2)
        self.assertEqual(state.load()["updates"], [])
        self.assertGreater(state.load()["installed"], 0)

    def test_failed_update_stays(self):
        events, _steps = self.run_worker("update", [update("a")], ok=False)
        self.assertIn("it failed", events[-1][1]["failed"][0])
        self.assertEqual(len(state.load()["updates"]), 1)

    def test_not_while_the_window_installs(self):
        lock = state.install_lock()
        events, steps = self.run_worker("update", [update("a")])
        lock.close()
        self.assertEqual((events, steps), ([("done", {"busy": True})], []))

    def test_unreachable_manager_keeps_its_updates(self):
        state.save(time=1, updates=[update("old", source="rpm")])
        self.run_worker("check", [update("a")], errors={"rpm": "offline"})
        self.assertEqual({u["key"] for u in state.load()["updates"]}, {"a", "old"})


class Launcher(unittest.TestCase):
    def test_command(self):
        self.assertTrue(launcher.command(True)[-1].endswith("service.py"))
        with mock.patch.object(launcher, "SANDBOXED", True):
            self.assertEqual(launcher.command(True), ["flatpak", "run", launcher.APP_ID, "--background"])
            self.assertIn(f"Exec=flatpak run {launcher.APP_ID} --background\n", launcher.autostart_entry())


class TrayMenu(StateCase):
    def menu(self, **settings):
        shown = {}
        s = service.Service.__new__(service.Service)
        s.settings, s.mode, s.step = {"updates": True, **settings}, None, ""
        s.tray = SimpleNamespace(update=lambda icon, title, text, menu: shown.update(icon=icon, text=text, menu=menu))
        s.refresh()
        return shown, {m[0]: m[1] for m in shown["menu"] if m}

    def test_updates(self):
        state.save(time=time.time(), updates=[update("a")])
        shown, menu = self.menu()
        self.assertTrue(shown["icon"].endswith("-updates"))
        self.assertTrue(menu["Update Everything"] and menu["Check for Updates"] and menu["Quit"])

    def test_nothing_to_update(self):
        state.save(time=time.time())
        shown, menu = self.menu()
        self.assertEqual(shown["icon"], launcher.APP_ID)
        self.assertFalse(menu["Update Everything"])

    def test_restart_comes_first(self):
        state.save(time=time.time(), updates=[update("kernel")], restart=True)
        self.assertIn("Restart", self.menu()[0]["text"])

    def test_updates_switched_off(self):
        _shown, menu = self.menu(updates=False)
        self.assertEqual(list(menu), ["Open Control Panel", "Quit"])


class Separation(unittest.TestCase):
    def test_core_never_loads_gtk(self):
        code = "import sys, service, worker; sys.exit(any('Gtk' in m or 'Adw' in m for m in sys.modules))"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=SRC, check=False).returncode, 0)


class Catalogue(unittest.TestCase):
    def test_flathub_page(self):
        flatpak = registry.BY_ID["flatpak"]
        answer = {"hits": [{"app_id": "org.videolan.VLC", "name": "VLC", "summary": "Player", "installs_last_month": 5,
                            "developer_name": "VideoLAN", "verification_verified": True},
                           {"app_id": "bad id;", "name": "x", "summary": ""}], "page": 2, "totalPages": 9}
        module = sys.modules[type(flatpak).__module__]
        remotes = "flathub\tF\thttps://dl.flathub.org/repo/\tsystem\t-\n"
        with mock.patch.object(module, "run", return_value=remotes), \
                mock.patch.object(module, "download", return_value=__import__("json").dumps(answer).encode()) as get, \
                mock.patch.object(module, "fetch_icons"):
            found, pages = flatpak.browse("popular", 2, {"arch": "x86_64"})
        self.assertIn("popular?page=2", str(get.call_args))
        self.assertEqual(pages, 9)
        self.assertEqual(found[0]["extra"]["installs"], 5)


if __name__ == "__main__":
    unittest.main()
