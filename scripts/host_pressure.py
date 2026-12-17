#!/usr/bin/env python3
"""Measure demand before local AI work. No model calls or machine changes."""

from __future__ import annotations

import argparse
import ctypes
from functools import lru_cache
import json
import os
from pathlib import Path
import subprocess
import sys
import time

MEMORY_FLOOR = 2 * 1024**3


def delta(first, second, width: int | None = None):
    """Compute the busy share, handling counter wrap without counting idle twice."""
    if first is None or second is None:
        return None
    busy, idle = (b - a for a, b in zip(first, second))
    if width:
        busy %= 1 << width
        idle %= 1 << width
    if min(busy, idle) < 0 or not busy + idle:
        return None
    return round(100 * busy / (busy + idle), 1)


@lru_cache(maxsize=1)
def _darwin():
    return ctypes.CDLL(None)


def _ticks():
    if sys.platform == "darwin":
        # HOST_CPU_LOAD_INFO can repeat a cached result across multiple calls.
        # Sum per-core PROCESSOR_CPU_LOAD_INFO counters (CPU_STATE_IDLE == 2).
        lib = _darwin()
        host = lib.mach_host_self()
        task = ctypes.c_uint32.in_dll(lib, "mach_task_self_")
        cores, count = ctypes.c_uint32(), ctypes.c_uint32()
        ticks = ctypes.POINTER(ctypes.c_uint32)()
        try:
            if lib.host_processor_info(
                host, 2, ctypes.byref(cores), ctypes.byref(ticks), ctypes.byref(count)
            ):
                return None
            if not ticks or not cores.value or count.value != cores.value * 4:
                return None
            idle = sum(ticks[2 : count.value : 4])
            return (sum(ticks[: count.value]) - idle) % 2**32, idle % 2**32
        finally:
            if ticks:
                lib.vm_deallocate(
                    task,
                    ctypes.cast(ticks, ctypes.c_void_p),
                    ctypes.c_size_t(count.value * ctypes.sizeof(ctypes.c_uint32)),
                )
            lib.mach_port_deallocate(task, host)
    if sys.platform == "win32":
        idle, kernel, user = (ctypes.c_uint64() for _ in range(3))
        if ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return kernel.value - idle.value + user.value, idle.value
    if sys.platform.startswith("linux"):
        cpu = Path("/proc/stat").read_text().splitlines()[0].split()
        fields = list(map(int, cpu[1:9]))
        if cpu[0] == "cpu" and len(fields) == 8:
            idle = sum(fields[3:5])
            return sum(fields) - idle, idle
    return None


def _memory():
    if sys.platform == "darwin":
        level = ctypes.c_int()
        size = ctypes.c_size_t(ctypes.sizeof(level))
        if not _darwin().sysctlbyname(
            b"kern.memorystatus_vm_pressure_level",
            ctypes.byref(level),
            ctypes.byref(size),
            None,
            0,
        ):
            return {1: "normal", 2: "warning", 4: "critical"}.get(
                level.value, "unknown"
            )
    if sys.platform.startswith("linux"):
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return (
                    "warning"
                    if int(line.split()[1]) * 1024 < MEMORY_FLOOR
                    else "normal"
                )
    if sys.platform == "win32":

        class Status(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_uint32),
                ("load", ctypes.c_uint32),
                ("total", ctypes.c_uint64),
                ("available", ctypes.c_uint64),
                ("other", ctypes.c_uint64 * 5),
            ]

        state = Status()
        state.length = ctypes.sizeof(state)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
            return "warning" if state.available < MEMORY_FLOOR else "normal"
    return "unknown"


def _thermal():
    if sys.platform != "darwin":
        return "unavailable"
    state = subprocess.check_output(
        [
            "/usr/bin/osascript",
            "-l",
            "JavaScript",
            "-e",
            'ObjC.import("Foundation"); $.NSProcessInfo.processInfo.thermalState',
        ],
        timeout=2,
        text=True,
        stderr=subprocess.DEVNULL,
    ).strip()
    return {"0": "nominal", "1": "fair", "2": "serious", "3": "critical"}.get(
        state, "unknown"
    )


def _safe(probe, default):
    try:
        return probe()
    except (
        OSError,
        ValueError,
        AttributeError,
        IndexError,
        subprocess.SubprocessError,
    ):
        return default


def decide(cpu, memory, thermal):
    """Return a recommendation, never move a task to a different host."""
    if thermal in {"serious", "critical"}:
        return "files", "The Mac is hot. Show sources while it cools."
    if memory in {"warning", "critical"}:
        return "files", "Memory is tight. Show sources without loading a model."
    if memory == "unknown" or thermal == "unknown" or cpu is None:
        return "light", "Some host readings are missing. Skip automatic model work."
    if cpu >= 75:
        return "light", "CPU use is high. Keep background work out of this lookup."
    if thermal == "fair" or cpu >= 50:
        return "light", "The computer is active. Keep background work small."
    return "normal", "There is room for a local lookup."


def snapshot(interval: float = 0.2):
    start = time.monotonic()
    first = _safe(_ticks, None)
    thermal = _safe(_thermal, "unknown")
    memory = _safe(_memory, "unknown")
    if first is not None:
        remaining = interval - (time.monotonic() - start)
        if remaining > 0:
            time.sleep(remaining)
    cpu = delta(first, _safe(_ticks, None), 32 if sys.platform == "darwin" else None)
    mode, reason = decide(cpu, memory, thermal)
    return dict(
        cpu_busy_percent=cpu, memory=memory, thermal=thermal, mode=mode, reason=reason
    )


def top_macos(limit=5):
    """Show process names and CPU only. Never print arguments or open files."""
    if sys.platform != "darwin":
        return []
    text = subprocess.check_output(
        ["/bin/ps", "-Aco", "pcpu=,comm="],
        text=True,
        timeout=4,
        env={**os.environ, "LC_ALL": "C"},
    )
    grouped = {}
    for line in text.splitlines():
        fields = line.split(None, 1)
        if len(fields) != 2 or fields[1] == "ps":
            continue
        name = fields[1]
        grouped[name] = grouped.get(name, 0) + float(fields[0])
    return [
        {"process": key, "cores": round(value / 100, 2)}
        for key, value in sorted(grouped.items(), key=lambda p: -p[1])[:limit]
        if value >= 1
    ]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--samples", type=int, default=1, choices=range(1, 31), metavar="1..30"
    )
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    for _ in range(args.samples):
        report = snapshot(1)
        top = _safe(top_macos, [])
        if args.json:
            print(json.dumps({**report, "top": top}), flush=True)
        else:
            busy = report["cpu_busy_percent"]
            print(
                "CPU",
                f"{busy}% busy" if busy is not None else "unavailable",
                "· memory",
                report["memory"],
                "· thermal",
                report["thermal"],
            )
            print(report["reason"])
            if top:
                print(
                    "  ".join(f"{r['process']} {r['cores']:.2f} cores" for r in top),
                    flush=True,
                )


if __name__ == "__main__":
    main()
