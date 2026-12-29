# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Firmware of the mainboard, disks, docks, mice… through fwupd, which every larger distribution has."""
import json

from .base import N_, Manager, ask, update, which


class Firmware(Manager):
    id = "fwupd"
    label = N_("Firmware")
    icon = "cp-cpu-symbolic"
    requires = ("fwupdmgr",)
    root = True          # so it is never installed "automatically": that is only for what needs no password
    programs = False
    by_hand = True
    updates = True
    update_cmd = ("fwupdmgr", "update")
    ok_codes = (0, 2)    # 2: nothing left to do
    update_note = N_("Firmware runs inside your devices. Connect a laptop to its charger, and never switch the computer off meanwhile, "
                     "also not during the restart. If your disk is encrypted, have your recovery key at hand.")
    _OPTIONS = ["--assume-yes", "--no-reboot-check", "--no-unreported-check", "--no-metadata-check"]

    def check_updates(self, system, fresh):
        tool = which("fwupdmgr")
        if fresh:  # without news of today (exit code 2) or without a network, what is known already counts
            ask([tool, "refresh", "--no-authenticate"], timeout=120)
        code, text = ask([tool, "get-updates", "--json"], timeout=120)
        return self.parse(code, text)

    def parse(self, code, text):
        """Virtual machines and many computers have nothing that fwupd knows: that is no error."""
        try:
            data = json.JSONDecoder().raw_decode(text[text.index("{"):])[0]
        except ValueError:
            data = {}
        if code not in (0, 2) and "Devices" not in data:
            message = (data.get("Error") or {}).get("Message") or text.strip()
            if any(t in message for t in ("onnect to daemon", "ServiceUnknown", "o updatable", "o upgrades", "othing to do")):
                return []
            raise RuntimeError(message[-1500:] or "fwupdmgr failed")
        found = []
        for d in data.get("Devices") or []:
            releases = d.get("Releases") or []
            if d.get("DeviceId") and releases:
                new = releases[0]  # the newest comes first
                flags = set(d.get("Flags") or [])
                found.append(update(self.id, d["DeviceId"], " ".join(filter(None, (d.get("Vendor"), d.get("Name")))) or d["DeviceId"],
                                    str(new.get("Version") or ""), str(d.get("Version") or ""), size=new.get("Size") or 0,
                                    summary=new.get("Summary") or d.get("Summary") or "",
                                    extra={"restart": bool(flags & {"needs-reboot", "needs-shutdown"})}))
        return found

    def update_steps(self, items, everything, system):
        """One device after the other, with one password: fwupdmgr takes a single device."""
        if len(items) == 1:
            return [([*self.update_cmd, items[0].pkg, *self._OPTIONS], items)]
        script = 'rc=0; for d in "$@"; do fwupdmgr update "$d" ' + " ".join(self._OPTIONS) + '; c=$?; [ $c = 0 ] || [ $c = 2 ] || rc=1; done; exit $rc'
        return [(["sh", "-c", script, "sh", *self.names(items)], items)]

    def needs_restart(self, items, output):
        return any(i.extra.get("restart") for i in items)
