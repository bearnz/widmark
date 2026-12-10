"""Read the drink list edits made on the phone, over adb (USB, or Wi-Fi with wireless debugging).

The phone app keeps them in list_edits.json in its private data folder. adb can read that with
run-as because the app is a debug build (android.bat builds it with Briefcase, which makes debug
builds); the phone needs USB debugging on, as for installing it.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

from widmark import list_edits

APP_ID = "nz.bearnz.widmark_mobile"
EDITS = f"files/data/{list_edits.FILE}"  # Toga's paths.data on Android, where state.json is too


class PhoneError(Exception):
    """The phone couldn't be read; the message says why and what to try."""


def find_adb():
    """adb from ADB, Briefcase's Android SDK (BRIEFCASE_HOME, or DEV_ROOT's .briefcase), or PATH."""
    if os.environ.get("ADB"):
        return os.environ["ADB"]
    homes = [os.environ.get("BRIEFCASE_HOME")]
    if os.environ.get("DEV_ROOT"):
        homes.append(str(Path(os.environ["DEV_ROOT"]) / ".briefcase"))
    for home in filter(None, homes):
        for name in ("adb.exe", "adb"):
            adb = Path(home) / "tools" / "android_sdk" / "platform-tools" / name
            if adb.exists():
                return str(adb)
    adb = shutil.which("adb")
    if adb:
        return adb
    raise PhoneError("Can't find adb. It comes with Briefcase's Android SDK: run android apk once, "
                     "or set ADB to its path.")


def fetch(adb=None):
    """The phone's list edits ({} if it has none), or PhoneError."""
    adb = adb or find_adb()
    try:
        done = subprocess.run([adb, "shell", "run-as", APP_ID, "cat", EDITS], capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise PhoneError("The phone didn't answer. Unplug it and plug it in again, then try again.") from None
    err = done.stderr.decode("utf-8", "replace").strip()
    if done.returncode:
        if "No such file" in err:
            return {}
        if "no devices" in err or ("device" in err and "not found" in err):
            raise PhoneError("No phone found. Plug it in by USB with USB debugging on (or connect it "
                             "with wireless debugging), and allow this PC if the phone asks.")
        if "unauthorized" in err:
            raise PhoneError("The phone hasn't allowed this PC yet: unlock it and accept the USB debugging prompt.")
        if "more than one" in err:
            raise PhoneError("More than one phone or emulator is connected. Leave just one, "
                             "or set ANDROID_SERIAL to the one to read.")
        if "unknown package" in err:
            raise PhoneError("Widmark isn't installed on this phone.")
        if "not debuggable" in err:
            raise PhoneError("This phone's Widmark isn't a debug build, so its files can't be read. "
                             "Install it with android run.")
        raise PhoneError(f"adb couldn't read the phone's edits:\n{err}")
    try:
        edits = json.loads(done.stdout.decode("utf-8"))
    except ValueError as e:
        raise PhoneError(f"The phone's {list_edits.FILE} couldn't be read: {e}") from None
    if not isinstance(edits, dict):
        raise PhoneError(f"The phone's {list_edits.FILE} isn't a set of edits.")
    return edits
