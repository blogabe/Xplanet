"""Native experiments use only disposable files and a separate process."""

import ctypes
import os
from pathlib import Path
import platform
import queue
import struct
import subprocess
import sys
import sysconfig
import tempfile
import threading
import unittest

from trial import (ByHandleInfo, DELETE, FILE_CREATE, GENERIC_READ, GENERIC_WRITE,
                   HANDLE, IOStatusBlock, ObjectAttributes, POSIX_SEMANTICS,
                   REPLACE, Refused, RenameInfo, SHARE_READ, UnicodeString,
                   FixtureFS, components)


class LexicalTests(unittest.TestCase):
    def test_literal_names(self):
        self.assertEqual(components("images/frame-1.0.png", write=True),
                         ("images", "frame-1.0.png"))
        self.assertEqual(components(".state/totalmarker/update.lock", write=True),
                         (".state", "totalmarker", "update.lock"))
        self.assertEqual(components("config/scene.toml"), ("config", "scene.toml"))

    def test_unsafe_names(self):
        for name in (
            "", "../outside", "images/../outside", "images/./file", "/images/file",
            "C:/images/file", r"C:\images\file", "C:images/file",
            r"\\server\share\file", r"\\?\C:\images\file", "images//file",
            "images/file/", "images/x:stream", "images/x::$DATA", "images/x.",
            "images/x ", "images/NUL.txt", "images/CON .txt", "images/PRN",
            "images/AuX.txt", "images/COM1.bin", "images/LPT9.log",
            "images/COM\u00b9", "images/CONIN$", "images/fi~1.txt",
            "images/a\x00b", "images/a\x7fb", "images/a\nb", "images/a*b",
            "images/e\u0301", "images/\u00e9", "images/" + "x" * 256,
        ):
            with self.subTest(name=name), self.assertRaises(Refused):
                components(name)

    def test_write_scope(self):
        for name in ("config/scene.toml", "maps/map.png", "images", "Images/x",
                     "logs/x", "logs/TotalMarker/x", ".state/x"):
            with self.subTest(name=name), self.assertRaises(Refused):
                components(name, write=True)

    def test_struct_layout(self):
        if ctypes.sizeof(HANDLE) != 8:
            self.skipTest("64-bit ABI only")
        self.assertEqual(ctypes.sizeof(UnicodeString), 16)
        self.assertEqual(ctypes.sizeof(ObjectAttributes), 48)
        self.assertEqual(ctypes.sizeof(IOStatusBlock), 16)
        self.assertEqual(ctypes.sizeof(ByHandleInfo), 52)
        self.assertEqual(ctypes.sizeof(RenameInfo), 24)
        self.assertEqual(RenameInfo.name.offset, 20)


def _junction(link, target):
    proc = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True, timeout=30)
    if proc.returncode:
        raise RuntimeError("Unable to create native junction fixture")


def _make_junction_on_open_dir(directory, target):
    """Adversary probe: set mount-point data on an EXISTING empty directory.

    Only used in a test-owned empty directory. A metadata-only write handle
    is deliberate: denying delete sharing does not freeze all attributes.
    """
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = k.CreateFileW
    open_file.restype = HANDLE
    open_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                          ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, HANDLE]
    close = k.CloseHandle
    close.argtypes = [HANDLE]
    close.restype = wintypes.BOOL
    ioctl = k.DeviceIoControl
    ioctl.argtypes = [HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                      ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                      ctypes.c_void_p]
    ioctl.restype = wintypes.BOOL
    handle = open_file(str(directory), 0x100, 7, None, 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error()
    try:
        substitute = ("\\??\\" + str(target)).encode("utf-16-le")
        display = str(target).encode("utf-16-le")
        data = substitute + b"\0\0" + display + b"\0\0"
        payload = struct.pack("<IHHHHHH", 0xA0000003, len(data) + 8, 0,
                              0, len(substitute), len(substitute) + 2, len(display)) + data
        buf = ctypes.create_string_buffer(payload)
        returned = wintypes.DWORD()
        if not ioctl(handle, 0x000900A4, buf, len(payload),
                     None, 0, ctypes.byref(returned), None):
            return ctypes.get_last_error()
        return 0
    finally:
        close(handle)


@unittest.skipUnless(os.name == "nt", "native NTFS experiment")
class NativeTests(unittest.TestCase):
    def setUp(self):
        # Resolve ONLY the trusted test harness's temporary-directory location.
        # The trial's own opens must still reject any linked input components.
        base = Path(tempfile.gettempdir()).resolve(strict=True)
        self.temp = tempfile.TemporaryDirectory(prefix="xp-file-trial-", dir=base)
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        self.root = home / "project"
        self.root.mkdir()
        (self.root / "images").mkdir()
        (self.root / "config").mkdir()
        (self.root / ".state" / "totalmarker").mkdir(parents=True)
        self.outside = home / "outside"
        self.outside.mkdir()
        self.sentinel = self.outside / "sentinel.txt"
        self.sentinel.write_bytes(b"untouched")
        self.fs = FixtureFS(str(self.root))

    def assert_outside_unchanged(self):
        self.assertEqual(list(self.outside.iterdir()), [self.sentinel])
        self.assertEqual(self.sentinel.read_bytes(), b"untouched")

    def test_01_native_regular_read_and_publish(self):
        self.assertIsNone(self.fs.read("images/frame.bin"))
        self.assertIsNone(self.fs.read("missing/frame.bin"))
        data = bytes(range(256)) * 300
        self.fs.publish_new("images/frame.bin", data)
        self.assertEqual(self.fs.read("images/frame.bin"), data)
        self.assertEqual(self.fs.read("images/frame.bin", len(data)), data)
        with self.assertRaises(Refused):
            self.fs.read("images/frame.bin", 16)
        self.assertEqual(list((self.root / "images").iterdir()),
                         [self.root / "images" / "frame.bin"])

    def test_02_collision_never_overwrites(self):
        path = self.root / "images" / "Frame.bin"
        path.write_bytes(b"old")
        for alias in ("Frame.bin", "frame.bin", "FRAME.BIN"):
            with self.subTest(alias=alias), self.assertRaises((Refused, OSError)):
                self.fs.publish_new("images/" + alias, b"new")
            self.assertEqual(path.read_bytes(), b"old")
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_03_case_alias_and_nonregular(self):
        (self.root / "images" / "Frame.bin").write_bytes(b"frame")
        self.assertEqual(self.fs.read("images/Frame.bin"), b"frame")
        with self.assertRaises((Refused, OSError)):
            self.fs.read("images/frame.bin")
        with self.assertRaises((Refused, OSError)):
            self.fs.read("images")
        with self.assertRaises((Refused, OSError)):
            self.fs.read("IMAGES/Frame.bin")

    def test_04_existing_short_alias(self):
        from ctypes import wintypes
        original = self.root / "images" / "Long fixture filename.txt"
        original.write_bytes(b"original")
        short_name = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
        short_name.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        short_name.restype = wintypes.DWORD
        buf = ctypes.create_unicode_buffer(32768)
        size = short_name(str(original), buf, len(buf))
        self.assertGreater(size, 0, "Could not query short-name fixture")
        self.assertLess(size, len(buf))
        alias = Path(buf.value).name
        if alias == original.name:
            self.skipTest("8.3 aliases disabled on fixture volume; native alias not qualified")
        with self.assertRaises((Refused, OSError)):
            self.fs.read("images/" + alias)
        with self.assertRaises((Refused, OSError)):
            self.fs.publish_new("images/" + alias, b"replacement")
        self.assertEqual(original.read_bytes(), b"original")

    def test_05_hardlink_refused(self):
        os.link(self.sentinel, self.root / "images" / "alias.txt")
        with self.assertRaises(Refused):
            self.fs.read("images/alias.txt")
        with self.assertRaises((Refused, OSError)):
            self.fs.publish_new("images/alias.txt", b"changed")
        self.assert_outside_unchanged()

    def test_06_existing_junction_and_root_ancestor(self):
        link = self.root / "images" / "junction"
        _junction(link, self.outside)
        self.addCleanup(os.rmdir, link)
        with self.assertRaises((Refused, OSError)):
            self.fs.read("images/junction/sentinel.txt")
        with self.assertRaises((Refused, OSError)):
            self.fs.publish_new("images/junction/new.txt", b"changed")
        # A linked root or root ancestor is not a trusted anchor.
        alias = Path(self.temp.name) / "linked-root"
        _junction(alias, self.root)
        self.addCleanup(os.rmdir, alias)
        with self.assertRaises((Refused, OSError)):
            FixtureFS(str(alias)).read("images/junction/sentinel.txt")
        with self.assertRaises((Refused, OSError)):
            FixtureFS(str(alias / "images")).read("junction/sentinel.txt")
        self.assert_outside_unchanged()

    def test_07_existing_file_and_directory_symlinks(self):
        file_link = self.root / "images" / "linked.txt"
        dir_link = self.root / "images" / "linked-dir"
        try:
            os.symlink(self.sentinel, file_link)
            self.addCleanup(os.unlink, file_link)
            os.symlink(self.outside, dir_link, target_is_directory=True)
            self.addCleanup(os.rmdir, dir_link)
        except OSError:
            self.fail("Native symlink fixture unavailable; qualification remains blocked")
        with self.assertRaises((Refused, OSError)):
            self.fs.read("images/linked.txt")
        with self.assertRaises((Refused, OSError)):
            self.fs.read("images/linked-dir/sentinel.txt")
        with self.assertRaises((Refused, OSError)):
            self.fs.publish_new("images/linked.txt", b"changed")
        with self.assertRaises((Refused, OSError)):
            self.fs.publish_new("images/linked-dir/new.txt", b"changed")
        self.assert_outside_unchanged()

    def test_08_competing_directory_rename_and_swap(self):
        # A different process tries to relocate a retained ancestor; if it
        # succeeds it would make a junction at the old name. No mocked API.
        code = ("import os,sys,subprocess; "
                "p,moved,target=sys.argv[1:];\n"
                "try: os.rename(p,moved)\n"
                "except OSError: sys.exit(0)\n"
                "subprocess.run(['cmd.exe','/d','/c','mklink','/J',p,target],check=True)\n"
                "sys.exit(9)\n")
        images = self.root / "images"
        moved = self.root / "moved-images"
        with self.fs.parent("images/new.txt", write=True):
            result = subprocess.run([sys.executable, "-c", code, str(images), str(moved),
                                     str(self.outside)], capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, "Retained ancestor was moved")
            self.assertTrue(images.is_dir())
            self.assertFalse(moved.exists())
            self.fs.publish_new("images/new.txt", b"contained")
        self.assertEqual((images / "new.txt").read_bytes(), b"contained")
        # Positive control: normal rename works once the retained handles close.
        os.rename(images, moved)
        os.rename(moved, images)
        self.assert_outside_unchanged()

    def test_09_existing_directory_reparse_conversion_window(self):
        # Test fixture can actually set reparse data without renaming the
        # directory. Pause immediately after validation, try conversion, then
        # open a SINGLE child relative to the retained handle.
        images = self.root / "images"
        converted = False
        try:
            with self.fs.parent("images/new.txt", write=True) as (parent, expected, volume,
                                                                  name, check):
                err = _make_junction_on_open_dir(images, self.outside)
                if err:
                    # Positive control: conversion must work without the
                    # retained handle before we claim it was blocked.
                    print("REPARSE_CONVERSION_WITH_HELD_HANDLE: refused", err, flush=True)
                else:
                    converted = True
                    print("REPARSE_CONVERSION_WITH_HELD_HANDLE: succeeded", flush=True)
                    with self.assertRaises((Refused, OSError)):
                        check()
                    # No path operation; if the kernel permits the relative
                    # create, it must be on the original object, not target.
                    try:
                        with self.fs.api.open(name, parent, GENERIC_READ | GENERIC_WRITE | DELETE,
                                              SHARE_READ, FILE_CREATE) as handle:
                            try:
                                self.assert_outside_unchanged()
                            finally:
                                self.fs.api.dispose(handle)
                    except OSError:
                        pass
                    self.assert_outside_unchanged()
            if not converted:
                self.assertEqual(_make_junction_on_open_dir(images, self.outside), 0,
                                 "Reparse conversion positive control failed")
                converted = True
                self.assert_outside_unchanged()
        finally:
            if converted:
                os.rmdir(images)

    def test_10_lock_contends_across_processes(self):
        code = ("from trial import FixtureFS,Refused; import sys\n"
                "try:\n"
                " with FixtureFS(sys.argv[1]).lock('.state/totalmarker/fixture.lock',0.15):\n"
                "  sys.exit(9)\n"
                "except Refused: sys.exit(0)\n")
        lock = ".state/totalmarker/fixture.lock"
        with self.fs.lock(lock):
            result = subprocess.run([sys.executable, "-c", code, str(self.root)],
                                    cwd=Path(__file__).parent, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, "Second process got the fixture lock")
            with self.assertRaises(OSError):
                os.rename(self.root / lock, self.root / (lock + ".moved"))
        with self.fs.lock(lock) as handle:
            self.assertEqual(self.fs.api.info(handle).links, 1)
        self.assertTrue((self.root / lock).is_file())

    def test_11_lock_releases_on_process_death(self):
        code = ("from trial import FixtureFS; import sys,time\n"
                "with FixtureFS(sys.argv[1]).lock('.state/totalmarker/death.lock'):\n"
                " print('LOCKED',flush=True)\n"
                " time.sleep(60)\n")
        lock = ".state/totalmarker/death.lock"
        process = subprocess.Popen([sys.executable, "-c", code, str(self.root)],
                                   cwd=Path(__file__).parent, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True)
        received = queue.Queue()
        thread = threading.Thread(target=lambda: received.put(process.stdout.readline().strip()),
                                  daemon=True)
        thread.start()
        try:
            self.assertEqual(received.get(timeout=15), "LOCKED")
            with self.assertRaises(Refused):
                with self.fs.lock(lock, timeout=0.1):
                    self.fail("Competing process lock was acquired")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=15)
            thread.join(timeout=2)
            process.stdout.close()
        with self.fs.lock(lock, timeout=1) as handle:
            self.assertEqual(self.fs.api.info(handle).links, 1)
        self.assertTrue((self.root / lock).is_file())

    def test_12_locked_destination_has_no_replace_qualification(self):
        # Feasibility only, NOT a FixtureFS replacement implementation.
        # Extended rename can overwrite an opened destination. If it does,
        # the same operation by another process can beat a retained target
        # guard; a positive result is not proof of compare-and-swap.
        target = self.root / "images" / "destination.txt"
        staged = self.root / "images" / "candidate.txt"
        target.write_bytes(b"old")
        staged.write_bytes(b"new")
        with self.fs.parent("images/destination.txt", write=True) as (
                parent, expected, volume, name, check):
            with self.fs.verified_open(parent, expected, volume, name, GENERIC_READ,
                                       SHARE_READ) as guard:
                with self.fs.verified_open(parent, expected.rsplit("\\", 1)[0] + "\\candidate.txt",
                                           volume, "candidate.txt", GENERIC_READ | DELETE,
                                           SHARE_READ) as source:
                    try:
                        self.fs.api.rename_in_place(source, name, flags=REPLACE | POSIX_SEMANTICS)
                    except OSError as exc:
                        replaced = False
                        print("OPEN_TARGET_REPLACEMENT_PROBE: refused", exc.winerror, flush=True)
                    else:
                        replaced = True
                        print("OPEN_TARGET_REPLACEMENT_PROBE: guard bypassed", flush=True)
                # The old opened file must stay readable, including when
                # its name was replaced. This is not a safe write contract.
                self.assertEqual(self.fs.api.read(guard, 8), b"old")
                check()
        self.assertEqual(target.read_bytes(), b"new" if replaced else b"old")
        self.assertEqual(staged.exists(), not replaced)
        self.assert_outside_unchanged()


if __name__ == "__main__":
    expected = os.environ.get("XP_TRIAL_EXPECTED_ARCH")
    if expected:
        actual = sysconfig.get_platform()
        if os.name != "nt" or actual != expected or struct.calcsize("P") != 8:
            raise SystemExit("Native architecture mismatch; no emulated qualification")
        # Inspect the actual process, not CPU labels inherited from a parent
        # shell (which could itself be emulated on an ARM host).
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        current = k.GetCurrentProcess
        current.argtypes = []
        current.restype = HANDLE
        wow = k.IsWow64Process2
        wow.argtypes = [HANDLE, ctypes.POINTER(ctypes.c_uint16),
                        ctypes.POINTER(ctypes.c_uint16)]
        wow.restype = ctypes.c_int32
        process_machine, native_machine = ctypes.c_uint16(), ctypes.c_uint16()
        if not wow(current(), ctypes.byref(process_machine), ctypes.byref(native_machine)):
            raise ctypes.WinError(ctypes.get_last_error())
        print("Native trial platform:", actual, hex(process_machine.value),
              hex(native_machine.value), platform.version(), flush=True)
        if (process_machine.value != 0
                or native_machine.value != {"win-amd64": 0x8664, "win-arm64": 0xAA64}[expected]):
            raise SystemExit("Native architecture mismatch; no emulated qualification")
    unittest.main(verbosity=2)
