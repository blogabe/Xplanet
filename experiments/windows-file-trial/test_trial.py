"""Native experiments use only disposable files and a separate process."""

from contextlib import contextmanager, nullcontext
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
from unittest.mock import patch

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

    def assert_reparse_refused(self, fs, operation):
        # Distinguish native no-reparse refusal from successfully opening
        # the reparse object and rejecting its attributes. An unrelated
        # access or unsupported-API error is not evidence for either layer.
        with patch.object(fs.api, "check_status", wraps=fs.api.check_status) as statuses:
            try:
                operation()
            except Refused as exc:
                self.assertEqual(str(exc), "Reparse points are outside the trial")
                print("REPARSE_REFUSAL: opened object attribute", flush=True)
            except OSError as exc:
                failed = [call.args[0] & 0xFFFFFFFF for call in statuses.call_args_list
                          if call.args[0] < 0]
                self.assertEqual(failed, [0xC000050B], "Expected native reparse refusal")
                print("REPARSE_REFUSAL: native status 0xC000050B", exc.winerror, flush=True)
            else:
                self.fail("Reparse path was not refused")

    def assert_publish_collision(self, relative):
        # The staging and validation path must actually reach the native
        # rename. A refusal earlier in the operation is not this witness.
        with patch.object(self.fs.api, "rename_in_place",
                          wraps=self.fs.api.rename_in_place) as rename:
            with self.assertRaises(OSError) as refused:
                self.fs.publish_new(relative, b"changed")
            self.assertEqual(rename.call_count, 1, "Did not reach the no-replace rename")
            self.assertIn(refused.exception.winerror, (80, 183, 5))
            print("NO_REPLACE_RENAME_REFUSAL:", refused.exception.winerror, flush=True)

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
            with self.subTest(alias=alias):
                self.assert_publish_collision("images/" + alias)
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
        # Bypass the lexical rejection of '~' to prove the native open
        # resolves this actual short alias, then require verified_open to
        # reject that alias's spelling rather than the opened long name.
        with self.fs.parent("images/" + original.name) as (
                parent, expected, volume, _, check):
            aliased = expected.rsplit("\\", 1)[0] + "\\" + alias
            with self.fs.api.open(alias, parent, GENERIC_READ, SHARE_READ) as handle:
                self.assertEqual(self.fs.api.name(handle), expected, "Not a native short alias")
                self.assertEqual(self.fs.api.read(handle, 16), b"original")
            with self.assertRaisesRegex(Refused, "exact canonical spelling"):
                with self.fs.verified_open(parent, aliased, volume, alias,
                                           GENERIC_READ, SHARE_READ):
                    self.fail("Verified open accepted a short alias")
            check()
        self.assertEqual(original.read_bytes(), b"original")

    def test_05_hardlink_refused(self):
        os.link(self.sentinel, self.root / "images" / "alias.txt")
        with self.assertRaises(Refused):
            self.fs.read("images/alias.txt")
        self.assert_publish_collision("images/alias.txt")
        self.assertTrue(os.path.samefile(self.root / "images" / "alias.txt", self.sentinel))
        self.assert_outside_unchanged()

    def test_06_existing_junction_and_root_ancestor(self):
        link = self.root / "images" / "junction"
        _junction(link, self.outside)
        self.addCleanup(os.rmdir, link)
        self.assertEqual((link / self.sentinel.name).read_bytes(), b"untouched")
        self.assert_reparse_refused(self.fs, lambda: self.fs.read("images/junction/sentinel.txt"))
        self.assert_reparse_refused(
            self.fs, lambda: self.fs.publish_new("images/junction/new.txt", b"changed"))
        # Isolate a linked root and a linked ancestor with a regular file
        # below them. No second linked component can mask a missed check.
        regular = self.root / "images" / "regular.txt"
        regular.write_bytes(b"regular")
        self.assertEqual(self.fs.read("images/regular.txt"), b"regular")
        alias = Path(self.temp.name) / "linked-root"
        _junction(alias, self.root)
        self.addCleanup(os.rmdir, alias)
        self.assertEqual((alias / "images" / regular.name).read_bytes(), b"regular")
        linked_root = FixtureFS(str(alias))
        linked_ancestor = FixtureFS(str(alias / "images"))
        self.assert_reparse_refused(linked_root, lambda: linked_root.read("images/regular.txt"))
        self.assert_reparse_refused(linked_ancestor, lambda: linked_ancestor.read("regular.txt"))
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
        self.assertEqual(file_link.read_bytes(), b"untouched")
        self.assertEqual((dir_link / self.sentinel.name).read_bytes(), b"untouched")
        self.assert_reparse_refused(self.fs, lambda: self.fs.read("images/linked.txt"))
        self.assert_reparse_refused(
            self.fs, lambda: self.fs.read("images/linked-dir/sentinel.txt"))
        # The final destination is not opened by publish_new; its protection
        # is the atomic no-replace rename, not the reparse-open checks.
        self.assert_publish_collision("images/linked.txt")
        self.assertTrue(file_link.is_symlink())
        self.assertEqual(file_link.read_bytes(), b"untouched")
        self.assert_reparse_refused(
            self.fs, lambda: self.fs.publish_new("images/linked-dir/new.txt", b"changed"))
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
        # Inject an actual junction conversion INSIDE publish_new at the
        # staging open, after its last pre-create ancestor check. An
        # absolute-path open must not be able to create a stage outside,
        # even transiently before the stage cleanup runs.
        images = self.root / "images"
        native_open = self.fs.api.open
        converted = False
        relative_call = False
        outcome = None

        @contextmanager
        def convert_at_create(name, root, access, share, disposition=1):
            nonlocal converted, relative_call, outcome
            if disposition != FILE_CREATE:
                with native_open(name, root, access, share, disposition) as handle:
                    yield handle
                return
            self.assertFalse(converted, "Unexpected second staging open")
            self.assertEqual(_make_junction_on_open_dir(images, self.outside), 0,
                             "Held-directory junction conversion was not witnessed")
            converted = True
            relative_call = root is not None and "/" not in name and "\\" not in name
            try:
                with native_open(name, root, access, share, disposition) as handle:
                    outcome = "opened in retained directory"
                    self.assert_outside_unchanged()  # before caller cleanup
                    yield handle
            except OSError as exc:
                if outcome is None:
                    outcome = f"native create refused ({exc.winerror})"
                raise

        try:
            with patch.object(self.fs.api, "open", convert_at_create):
                with self.assertRaises((Refused, OSError)):
                    self.fs.publish_new("images/new.txt", b"contained")
            self.assertTrue(converted, "Did not exercise publish_new staging open")
            self.assertTrue(relative_call, "Staging open was not relative to the retained handle")
            self.assertIsNotNone(outcome)
            print("PUBLISH_REPARSE_CONVERSION: succeeded;", outcome, flush=True)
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
        # Probe the same native operation without a reader, with a reader
        # that shares deletion, and with one that denies deletion.
        results = {}
        for label, share in (("no-reader", None), ("share-delete", SHARE_READ | 4),
                             ("deny-delete", SHARE_READ)):
            with self.subTest(reader=label):
                target_name = label + ".txt"
                candidate_name = label + "-candidate.txt"
                target = self.root / "images" / target_name
                staged = self.root / "images" / candidate_name
                target.write_bytes(b"old")
                staged.write_bytes(b"new")
                with self.fs.parent("images/" + target_name, write=True) as (
                        parent, expected, volume, name, check):
                    guard_context = (nullcontext(None) if share is None else
                                     self.fs.verified_open(parent, expected, volume, name,
                                                           GENERIC_READ, share))
                    with guard_context as guard:
                        candidate = expected.rsplit("\\", 1)[0] + "\\" + candidate_name
                        with self.fs.verified_open(parent, candidate, volume, candidate_name,
                                                   GENERIC_READ | DELETE, SHARE_READ) as source:
                            try:
                                self.fs.api.rename_in_place(source, name,
                                                           flags=REPLACE | POSIX_SEMANTICS)
                            except OSError as exc:
                                replaced = False
                                print("OPEN_TARGET_REPLACEMENT_PROBE:", label,
                                      "refused", exc.winerror, flush=True)
                            else:
                                replaced = True
                                print("OPEN_TARGET_REPLACEMENT_PROBE:", label,
                                      "replaced", flush=True)
                        # The old opened file must stay readable, including
                        # when its name was replaced. This is not a safe
                        # compare-and-swap write contract.
                        if guard is not None:
                            self.assertEqual(self.fs.api.read(guard, 8), b"old")
                        check()
                self.assertEqual(target.read_bytes(), b"new" if replaced else b"old")
                self.assertEqual(staged.exists(), not replaced)
                self.assert_outside_unchanged()
                results[label] = replaced

        # Do not silently interpret a generic failure as a denied-reader
        # result. If controls cannot establish replacement, keep the probe
        # inconclusive; this branch enables no existing-file writes.
        if results.get("no-reader") and results.get("share-delete"):
            print("REPLACEMENT_CONTROLS: both succeeded;", "guard bypassed" if
                  results.get("deny-delete") else "deny-delete reader refused", flush=True)
        else:
            print("REPLACEMENT_CONTROLS: inconclusive", flush=True)

    def test_13_pre_rename_ancestor_recheck(self):
        # NTFS refuses converting a populated directory into a junction.
        # Instead inject a deterministic ancestor-check refusal AFTER an
        # actual stage write and flush. The production trial must invoke
        # that check again before entering its native rename.
        native_parent = self.fs.parent
        native_write = self.fs.api.write
        wrote = False

        @contextmanager
        def parent_with_tripwire(relative, *, write=False):
            with native_parent(relative, write=write) as (
                    parent, expected, volume, name, check):
                def checked():
                    check()
                    if wrote:
                        raise Refused("Injected ancestor recheck refusal after stage write")
                yield parent, expected, volume, name, checked

        def write_and_arm(handle, data):
            nonlocal wrote
            native_write(handle, data)
            self.assertEqual(len(list((self.root / "images").iterdir())), 1)
            wrote = True

        with patch.object(self.fs, "parent", parent_with_tripwire), patch.object(
                self.fs.api, "write", write_and_arm), patch.object(
                self.fs.api, "rename_in_place", wraps=self.fs.api.rename_in_place) as rename:
            with self.assertRaisesRegex(Refused, "Injected ancestor recheck refusal"):
                self.fs.publish_new("images/new.txt", b"staged")
            self.assertTrue(wrote, "Did not witness a real stage write")
            rename.assert_not_called()
        self.assertEqual(list((self.root / "images").iterdir()), [])
        self.assert_outside_unchanged()

    def test_14_case_sensitive_directory_refused(self):
        directory = self.root / "images" / "case-sensitive"
        directory.mkdir()
        result = subprocess.run(["fsutil.exe", "file", "setCaseSensitiveInfo",
                                 str(directory), "enable"], capture_output=True, timeout=30)
        if result.returncode:
            self.skipTest("Native case-sensitive fixture unavailable; refusal not qualified")
        upper, lower = directory / "File.txt", directory / "file.txt"
        upper.write_bytes(b"upper")
        lower.write_bytes(b"lower")
        self.assertEqual(upper.read_bytes(), b"upper")
        self.assertEqual(lower.read_bytes(), b"lower")
        with self.assertRaisesRegex(Refused, "Case-sensitive directory"):
            self.fs.read("images/case-sensitive/File.txt")
        with self.assertRaisesRegex(Refused, "Case-sensitive directory"):
            self.fs.publish_new("images/case-sensitive/new.txt", b"changed")
        self.assertEqual({entry.name for entry in directory.iterdir()}, {"File.txt", "file.txt"})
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
