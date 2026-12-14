import ctypes
import os
import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path

APP_EXECUTABLE = "/Applications/GlazeWM.app/Contents/MacOS/glazewm"
BUNDLE_ID = "io.glzr.glazewm"
CLI = "/opt/homebrew/bin/glazewm"
LOG = Path.home() / ".glzr/glazewm/watchdog.log"
LOG_LIMIT = 200_000
CHECK_INTERVAL = 5
STRIKES_BEFORE_RESTART = 2
GRACE_AFTER_RESTART = 20
KEYBOARD_EVENTS = (1 << 10) | (1 << 11)


class EventTap(ctypes.Structure):
    _fields_ = [
        ("event_tap_id", ctypes.c_uint32),
        ("tap_point", ctypes.c_uint32),
        ("options", ctypes.c_uint32),
        ("events_of_interest", ctypes.c_uint64),
        ("tapping_process", ctypes.c_int32),
        ("process_being_tapped", ctypes.c_int32),
        ("enabled", ctypes.c_bool),
        ("min_usec_latency", ctypes.c_float),
        ("avg_usec_latency", ctypes.c_float),
        ("max_usec_latency", ctypes.c_float),
    ]


core_graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
core_graphics.CGGetEventTapList.argtypes = [
    ctypes.c_uint32,
    ctypes.POINTER(EventTap),
    ctypes.POINTER(ctypes.c_uint32),
]
core_graphics.CGGetEventTapList.restype = ctypes.c_int32


def log(message):
    if LOG.exists() and LOG.stat().st_size > LOG_LIMIT:
        LOG.unlink()
    with LOG.open("a") as file:
        file.write(f"{datetime.now().isoformat(timespec='seconds')} {message}\n")


def glazewm_pid():
    result = subprocess.run(
        ["/usr/bin/pgrep", "-f", f"^{APP_EXECUTABLE}"],
        capture_output=True,
        text=True,
    )
    pids = result.stdout.split()
    return int(pids[0]) if pids else None


def keyboard_taps(pid):
    count = ctypes.c_uint32(0)
    if core_graphics.CGGetEventTapList(0, None, ctypes.byref(count)) != 0 or count.value == 0:
        return []
    taps = (EventTap * count.value)()
    if core_graphics.CGGetEventTapList(count.value, taps, ctypes.byref(count)) != 0:
        return []
    return [
        tap
        for tap in taps[: count.value]
        if tap.tapping_process == pid and tap.events_of_interest & KEYBOARD_EVENTS
    ]


def is_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_for_exit(pid, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not is_alive(pid):
            return True
        time.sleep(0.2)
    return not is_alive(pid)


def run(*command):
    try:
        subprocess.run(command, capture_output=True, timeout=5)
    except subprocess.TimeoutExpired:
        log(f"{' '.join(command)} timed out")


def restart(pid):
    log(f"keyboard tap of pid {pid} is disabled, restarting GlazeWM")
    run(CLI, "command", "wm-exit")
    if not wait_for_exit(pid, 5):
        log(f"pid {pid} ignored wm-exit, killing it")
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                break
            if wait_for_exit(pid, 5):
                break
    run("/usr/bin/open", "-b", BUNDLE_ID)


def main():
    log("started")
    strikes = 0
    quiet_until = 0.0
    while True:
        time.sleep(CHECK_INTERVAL)
        if time.monotonic() < quiet_until:
            continue
        pid = glazewm_pid()
        taps = keyboard_taps(pid) if pid else []
        if not taps or any(tap.enabled for tap in taps):
            strikes = 0
            continue
        strikes += 1
        if strikes >= STRIKES_BEFORE_RESTART:
            restart(pid)
            strikes = 0
            quiet_until = time.monotonic() + GRACE_AFTER_RESTART


if __name__ == "__main__":
    main()
