import subprocess
import unittest
from unittest import mock

from widmark_desktop import phone


def adb(returncode=0, stdout=b"", stderr=b""):
    return mock.patch.object(phone.subprocess, "run", return_value=subprocess.CompletedProcess(
        [], returncode, stdout, stderr))


class FetchTest(unittest.TestCase):
    def test_reads_the_apps_edits_with_run_as(self):
        with adb(stdout=b'{\r\n "Test Lager": {"abv": 5.2}\r\n}') as run:
            self.assertEqual(phone.fetch("adb"), {"Test Lager": {"abv": 5.2}})
        self.assertEqual(run.call_args[0][0], ["adb", "shell", "run-as", phone.APP_ID, "cat", phone.EDITS])

    def test_no_file_is_no_edits(self):
        with adb(1, stderr=b"cat: files/data/list_edits.json: No such file or directory"):
            self.assertEqual(phone.fetch("adb"), {})

    def test_failures_say_what_to_do(self):
        for err, expected in ((b"adb.exe: no devices/emulators found", "No phone found"),
                              (b"adb.exe: device unauthorized.", "hasn't allowed this PC"),
                              (b"adb.exe: more than one device/emulator", "More than one phone"),
                              (b"run-as: unknown package: nz.bearnz.widmark_mobile", "isn't installed"),
                              (b"run-as: package not debuggable: nz.bearnz.widmark_mobile", "isn't a debug build"),
                              (b"something else", "something else")):
            with adb(1, stderr=err), self.assertRaises(phone.PhoneError) as ctx:
                phone.fetch("adb")
            self.assertIn(expected, str(ctx.exception))
        with adb(stdout=b"not json"), self.assertRaises(phone.PhoneError):
            phone.fetch("adb")

    def test_adb_is_found_in_briefcase_home(self):
        with mock.patch.dict(phone.os.environ, {"ADB": "C:/x/adb.exe"}):
            self.assertEqual(phone.find_adb(), "C:/x/adb.exe")
        with mock.patch.dict(phone.os.environ, {"ADB": "", "BRIEFCASE_HOME": "", "DEV_ROOT": ""}), \
                mock.patch.object(phone.shutil, "which", return_value=None), self.assertRaises(phone.PhoneError):
            phone.find_adb()
