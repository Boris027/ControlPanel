# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Boris027
"""Live readings for the System information window: load, memory, temperatures.

These come from /proc and /sys, which are also readable inside the Flatpak sandbox, so a refresh only reads a few
small files instead of starting processes on the host. (NVIDIA cards are the exception, see sysinfo_window.py.)
"""
import glob
import os
import re

SYS = "/sys"
PROC = "/proc"


def _number(path):
    try:
        with open(path, encoding="ascii") as f:
            return int(f.read())
    except (OSError, ValueError):
        return None


def _text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _cpu_sensor():
    """The temperature file of the processor, if there is a known sensor."""
    for chip in sorted(glob.glob(f"{SYS}/class/hwmon/hwmon*")):
        if _text(f"{chip}/name").strip() in ("k10temp", "zenpower", "coretemp", "cpu_thermal", "cpu-thermal"):
            labels = {_text(p).strip(): p[:-len("label")] + "input" for p in glob.glob(f"{chip}/temp*_label")}
            return labels.get("Tdie") or labels.get("Tctl") or labels.get("Package id 0") or f"{chip}/temp1_input"
    return None


class Live:
    def __init__(self, gpu_slots=()):
        self.sensor = _cpu_sensor()
        self.gpus = {}
        for slot in gpu_slots:
            base = f"{SYS}/bus/pci/devices/{slot}"
            temps = sorted(glob.glob(f"{base}/hwmon/hwmon*/temp1_input"))
            self.gpus[slot] = (base, temps[0] if temps else None)
        self.last = self._cpu_times()

    @staticmethod
    def _cpu_times():
        """(busy, total) jiffies since boot."""
        fields = [int(x) for x in _text(f"{PROC}/stat").split("\n", 1)[0].split()[1:9]]
        if len(fields) < 5:
            return 0, 0
        idle = fields[3] + fields[4]  # idle + waiting for a disk
        return sum(fields) - idle, sum(fields)

    def cpu(self):
        """Load in percent since the previous call; None if that was too recently to tell."""
        now, before = self._cpu_times(), self.last
        total = now[1] - before[1]
        if total < 50:
            return None
        self.last = now
        return max(0.0, min(100.0, 100 * (now[0] - before[0]) / total))

    def cpu_temperature(self):
        value = _number(self.sensor) if self.sensor else None
        return value / 1000 if value else None

    @staticmethod
    def memory():
        """Bytes: {total, used}."""
        m = {k: int(v) * 1024 for k, v in re.findall(r"^(\w+):\s+(\d+)", _text(f"{PROC}/meminfo"), re.M)}
        total = m.get("MemTotal", 0)
        return {"total": total, "used": total - m.get("MemAvailable", total)}

    def gpu(self, slot):
        """{load, temperature, vram_used}; None where the driver doesn't say (only amdgpu reports all of it)."""
        base, temp = self.gpus[slot]
        value = _number(temp) if temp else None
        return {"load": _number(f"{base}/gpu_busy_percent"), "temperature": value / 1000 if value else None,
                "vram_used": _number(f"{base}/mem_info_vram_used")}

    def awake(self, slot):
        """False while a laptop's graphics card is switched off; asking its driver would wake it up."""
        return _text(f"{self.gpus[slot][0]}/power/runtime_status").strip() != "suspended"

    @staticmethod
    def uptime():
        return int(float((_text(f"{PROC}/uptime").split() or ["0"])[0]))


def parse_nvidia(text):
    """Output of NVIDIA_QUERY -> {slot: the same dict as Live.gpu()}."""
    def value(s):
        return float(s) if re.fullmatch(r"\d+(\.\d+)?", s) else None  # "[N/A]"
    out = {}
    for line in text.splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) == 4:
            used = value(cols[3])
            out[cols[0].lower()[-12:]] = {"load": value(cols[1]), "temperature": value(cols[2]),
                                          "vram_used": used * 1024**2 if used is not None else None}
    return out


NVIDIA_QUERY = ["nvidia-smi", "--query-gpu=pci.bus_id,utilization.gpu,temperature.gpu,memory.used",
                "--format=csv,noheader,nounits"]


def current_session():
    """What only the app's own environment knows about the desktop."""
    return {"desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""), "session": os.environ.get("XDG_SESSION_TYPE", "")}
