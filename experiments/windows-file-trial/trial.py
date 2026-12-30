"""Experimental, fixture-only NTFS operations. Not a launcher filesystem backend."""

from contextlib import ExitStack, contextmanager
import ctypes
import os
import re
import time
import uuid

# Narrower than the eventual pathname contract: reject aliases instead of
# implementing Windows path normalization or internal symlink semantics.
_COMPONENT = re.compile(r"[A-Za-z0-9._ -]+\Z")
_RESERVED = re.compile(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", re.I)
_OUTPUTS = (("images",), ("markers",), ("arcs",), ("satellites",),
            ("logs", "totalmarker"), (".state", "totalmarker"))


class Refused(ValueError):
    """The trial cannot establish a contained regular file operation."""


def components(relative, *, write=False):
    """Accept literal slash-separated names only; never normalize them."""
    if not isinstance(relative, str):
        raise Refused("Expected a relative string")
    parts = tuple(relative.split("/"))
    for name in parts:
        if (not name or len(name) > 255 or not _COMPONENT.fullmatch(name) or name in (".", "..")
                or name.endswith((".", " "))
                or _RESERVED.fullmatch(name.split(".", 1)[0].rstrip(" "))):
            raise Refused("Unsupported literal path component")
    if write and not any(len(parts) > len(prefix) and parts[:len(prefix)] == prefix
                         for prefix in _OUTPUTS):
        raise Refused("Write outside permitted fixture output trees")
    return parts


# Fixed-width ABI fields (64-bit Windows on both target architectures).
DWORD = ctypes.c_uint32
HANDLE = ctypes.c_void_p
USHORT = ctypes.c_uint16
PVOID = ctypes.c_void_p
BOOL = ctypes.c_int32
STATUS = ctypes.c_int32

FILE_LIST_DIRECTORY = 1
FILE_TRAVERSE = 0x20
FILE_READ_ATTRIBUTES = 0x80
DELETE = 0x10000
SYNCHRONIZE = 0x100000
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
DIR_ACCESS = FILE_LIST_DIRECTORY | FILE_TRAVERSE | FILE_READ_ATTRIBUTES
SHARE_READ = 1
SHARE_WRITE = 2
FILE_OPEN = 1
FILE_CREATE = 2
FILE_OPEN_IF = 3
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_NORMAL = 0x80
FILE_OPEN_REPARSE_POINT = 0x00200000
FILE_SYNCHRONOUS_IO_NONALERT = 0x20
OBJ_CASE_INSENSITIVE = 0x40
OBJ_DONT_REPARSE = 0x1000
FILE_RENAME_INFORMATION = 10
FILE_DISPOSITION_INFORMATION = 13
FILE_RENAME_INFORMATION_EX = 65
FILE_CASE_SENSITIVE_INFORMATION = 71
REPLACE = 1
POSIX_SEMANTICS = 2
ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_SHARING_VIOLATION = 32


class UnicodeString(ctypes.Structure):
    _fields_ = [("length", USHORT), ("maximum_length", USHORT),
                ("buffer", PVOID)]


class ObjectAttributes(ctypes.Structure):
    _fields_ = [("length", DWORD), ("root", HANDLE),
                ("name", ctypes.POINTER(UnicodeString)), ("attributes", DWORD),
                ("security", PVOID), ("qos", PVOID)]


class IOStatusBlock(ctypes.Structure):
    _fields_ = [("status_or_pointer", PVOID), ("information", ctypes.c_size_t)]


class ByHandleInfo(ctypes.Structure):
    _fields_ = [(name, DWORD) for name in (
        "attributes", "creation_low", "creation_high", "access_low", "access_high",
        "write_low", "write_high", "volume", "size_high", "size_low", "links",
        "index_high", "index_low")]


class RenameInfo(ctypes.Structure):
    _fields_ = [("flags", DWORD), ("root", HANDLE), ("name_length", DWORD),
                ("name", USHORT * 1)]


class Native:
    """Only initialized by a native Windows fixture, never at import time."""

    def __init__(self):
        if os.name != "nt" or ctypes.sizeof(HANDLE) != 8:
            raise Refused("Trial needs native 64-bit Windows")
        nt = ctypes.WinDLL("ntdll")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)

        def bind(dll, name, result, *args):
            fn = getattr(dll, name)
            fn.restype = result
            fn.argtypes = args
            return fn

        self.nt_create = bind(
            nt, "NtCreateFile", STATUS, ctypes.POINTER(HANDLE), DWORD,
            ctypes.POINTER(ObjectAttributes), ctypes.POINTER(IOStatusBlock),
            PVOID, DWORD, DWORD, DWORD, DWORD, PVOID, DWORD)
        self.nt_set = bind(nt, "NtSetInformationFile", STATUS, HANDLE,
                           ctypes.POINTER(IOStatusBlock), PVOID, DWORD, DWORD)
        self.nt_query = bind(nt, "NtQueryInformationFile", STATUS, HANDLE,
                             ctypes.POINTER(IOStatusBlock), PVOID, DWORD, DWORD)
        self.nt_error = bind(nt, "RtlNtStatusToDosError", DWORD, STATUS)
        self.close_handle = bind(kernel, "CloseHandle", BOOL, HANDLE)
        self.file_type = bind(kernel, "GetFileType", DWORD, HANDLE)
        self.file_info = bind(kernel, "GetFileInformationByHandle", BOOL, HANDLE,
                              ctypes.POINTER(ByHandleInfo))
        self.final_name = bind(kernel, "GetFinalPathNameByHandleW", DWORD, HANDLE,
                               ctypes.POINTER(ctypes.c_wchar), DWORD, DWORD)
        self.volume_info = bind(kernel, "GetVolumeInformationByHandleW", BOOL,
                                HANDLE, PVOID, DWORD, PVOID, PVOID, PVOID,
                                ctypes.POINTER(ctypes.c_wchar), DWORD)
        self.drive_type = bind(kernel, "GetDriveTypeW", DWORD, ctypes.c_wchar_p)
        self.read_file = bind(kernel, "ReadFile", BOOL, HANDLE, PVOID, DWORD,
                              ctypes.POINTER(DWORD), PVOID)
        self.write_file = bind(kernel, "WriteFile", BOOL, HANDLE, PVOID, DWORD,
                               ctypes.POINTER(DWORD), PVOID)
        self.flush_file = bind(kernel, "FlushFileBuffers", BOOL, HANDLE)

    def check_status(self, status):
        if status < 0:
            raise ctypes.WinError(self.nt_error(status))

    @staticmethod
    def check(result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())

    @contextmanager
    def open(self, name, root, access, share, disposition=FILE_OPEN):
        # One component relative to a retained directory object, except for
        # the initial drive-root anchor. FILE_OPEN_REPARSE_POINT is type
        # neutral; check the opened object before using it. DONT_REPARSE is
        # part of the trial: there is no fallback if the native OS refuses it.
        encoded = name.encode("utf-16-le")
        buf = ctypes.create_string_buffer(encoded + b"\0\0")
        string = UnicodeString(len(encoded), len(encoded) + 2, ctypes.addressof(buf))
        attrs = ObjectAttributes(ctypes.sizeof(ObjectAttributes), root,
                                 ctypes.pointer(string),
                                 OBJ_CASE_INSENSITIVE | (OBJ_DONT_REPARSE if root else 0),
                                 None, None)
        iosb, handle = IOStatusBlock(), HANDLE()
        self.check_status(self.nt_create(
            ctypes.byref(handle), access | SYNCHRONIZE, ctypes.byref(attrs),
            ctypes.byref(iosb), None, FILE_ATTRIBUTE_NORMAL, share, disposition,
            FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT, None, 0))
        try:
            yield handle
        finally:
            self.check(self.close_handle(handle))

    def info(self, handle):
        info = ByHandleInfo()
        if self.file_type(handle) != 1:  # FILE_TYPE_DISK
            raise Refused("Not a disk object")
        self.check(self.file_info(handle, ctypes.byref(info)))
        return info

    def name(self, handle):
        buf = ctypes.create_unicode_buffer(32768)
        size = self.final_name(handle, buf, len(buf), 0)  # normalized DOS path
        if not size or size >= len(buf):
            raise Refused("Cannot inspect canonical name of opened object")
        return buf.value

    def check_object(self, handle, expected, *, directory, volume=None):
        info = self.info(handle)
        if bool(info.attributes & FILE_ATTRIBUTE_DIRECTORY) != directory:
            raise Refused("Unexpected object type")
        if info.attributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise Refused("Reparse points are outside the trial")
        if directory:
            iosb, flags = IOStatusBlock(), DWORD()
            self.check_status(self.nt_query(handle, ctypes.byref(iosb), ctypes.byref(flags),
                                            ctypes.sizeof(flags), FILE_CASE_SENSITIVE_INFORMATION))
            if flags.value:
                raise Refused("Case-sensitive directory is outside the trial")
        if not directory and info.links != 1:
            raise Refused("Hard-linked file is outside the trial")
        if volume is not None and info.volume != volume:
            raise Refused("Unexpected volume")
        if self.name(handle) != expected:
            raise Refused("Opened name is not the exact canonical spelling")
        return info.volume

    def read(self, handle, limit):
        if not isinstance(limit, int) or limit < 0:
            raise Refused("Invalid fixture read limit")
        result = bytearray()
        while len(result) <= limit:
            size = min(65536, limit + 1 - len(result))
            buf = ctypes.create_string_buffer(size)
            count = DWORD()
            self.check(self.read_file(handle, buf, size, ctypes.byref(count), None))
            if not count.value:
                return bytes(result)
            result += buf.raw[:count.value]
        raise Refused("File exceeds fixture read limit")

    def write(self, handle, data):
        for offset in range(0, len(data), 65536):
            piece = data[offset:offset + 65536]
            buf = ctypes.create_string_buffer(piece)
            count = DWORD()
            self.check(self.write_file(handle, buf, len(piece), ctypes.byref(count), None))
            if count.value != len(piece):
                raise Refused("Short write")
        self.check(self.flush_file(handle))

    def rename_in_place(self, handle, name, *, flags=0):
        """Rename this opened object in its own directory, never a pathname."""
        if len(components(name)) != 1:
            raise Refused("Rename requires one component")
        encoded = name.encode("utf-16-le")
        length = ctypes.sizeof(RenameInfo) + len(encoded)
        buf = ctypes.create_string_buffer(length)
        info = RenameInfo.from_buffer(buf)
        info.flags = flags
        info.root = None  # native FileRenameInformation: simple name, same directory
        info.name_length = len(encoded)
        ctypes.memmove(ctypes.addressof(buf) + RenameInfo.name.offset, encoded, len(encoded))
        iosb = IOStatusBlock()
        klass = FILE_RENAME_INFORMATION_EX if flags else FILE_RENAME_INFORMATION
        self.check_status(self.nt_set(handle, ctypes.byref(iosb), buf, length, klass))

    def dispose(self, handle):
        iosb = IOStatusBlock()
        delete = ctypes.c_ubyte(1)
        self.check_status(self.nt_set(handle, ctypes.byref(iosb), ctypes.byref(delete),
                                      ctypes.sizeof(delete), FILE_DISPOSITION_INFORMATION))


class FixtureFS:
    """Probe a narrowly scoped local fixture. No parent creation or overwrite."""

    def __init__(self, root):
        self.api = Native()
        root = os.fspath(root)
        if not re.fullmatch(r"[A-Z]:\\[^\\]+(?:\\[^\\]+)*", root):
            raise Refused("Expected a literal absolute drive-letter directory")
        self.drive = root[:3]
        self.parts = components(root[3:].replace("\\", "/"))
        if self.api.drive_type(self.drive) != 3:  # DRIVE_FIXED
            raise Refused("Only a fixed local drive is eligible")

    @contextmanager
    def parent(self, relative, *, write=False):
        parts = components(relative, write=write)
        with ExitStack() as stack:
            # The only absolute open is the drive root. Do not trust a SUBST
            # mapping, volume junction, or a redirect to another drive.
            handle = stack.enter_context(self.api.open(
                "\\??\\" + self.drive, None, DIR_ACCESS, SHARE_READ | SHARE_WRITE))
            expected = "\\\\?\\" + self.drive
            volume = self.api.check_object(handle, expected, directory=True)
            fs = ctypes.create_unicode_buffer(32)
            self.api.check(self.api.volume_info(handle, None, 0, None, None, None, fs, len(fs)))
            if fs.value != "NTFS":
                raise Refused("Only NTFS is eligible")
            ancestors = [(handle, expected)]
            for part in self.parts + parts[:-1]:
                handle = stack.enter_context(self.api.open(
                    part, handle, DIR_ACCESS, SHARE_READ | SHARE_WRITE))
                expected = expected.rstrip("\\") + "\\" + part
                self.api.check_object(handle, expected, directory=True, volume=volume)
                ancestors.append((handle, expected))

            def check_ancestors():
                for directory, spelling in ancestors:
                    self.api.check_object(directory, spelling, directory=True, volume=volume)

            check_ancestors()
            yield handle, expected + "\\" + parts[-1], volume, parts[-1], check_ancestors

    @contextmanager
    def verified_open(self, parent, expected, volume, name, access, share,
                      disposition=FILE_OPEN):
        with self.api.open(name, parent, access, share, disposition) as handle:
            self.api.check_object(handle, expected, directory=False, volume=volume)
            yield handle

    def read(self, relative, limit=1024 * 1024):
        try:
            with self.parent(relative) as (parent, expected, volume, name, check):
                with self.verified_open(parent, expected, volume, name, GENERIC_READ,
                                        SHARE_READ) as handle:
                    check()
                    return self.api.read(handle, limit)
        except OSError as exc:
            if exc.winerror in (ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND):
                return None
            raise

    def publish_new(self, relative, data):
        """Stage, flush, and atomically publish a name that must not exist."""
        with self.parent(relative, write=True) as (parent, expected, volume, name, check):
            temporary = ".trial-" + uuid.uuid4().hex + ".tmp"
            stage_name = expected.rsplit("\\", 1)[0] + "\\" + temporary
            check()
            with self.api.open(temporary, parent, GENERIC_READ | GENERIC_WRITE | DELETE,
                               SHARE_READ, FILE_CREATE) as handle:
                published = False
                try:
                    self.api.check_object(handle, stage_name, directory=False, volume=volume)
                    check()
                    self.api.write(handle, data)
                    check()
                    self.api.check_object(handle, stage_name, directory=False, volume=volume)
                    self.api.rename_in_place(handle, name)
                    published = True
                    self.api.check_object(handle, expected, directory=False, volume=volume)
                finally:
                    if not published:
                        # Delete only the handle we just created, never a
                        # potentially substituted staging pathname.
                        self.api.dispose(handle)

    @contextmanager
    def lock(self, relative, timeout=1.0):
        """Exclusive kernel handle; lock file persists across owners."""
        with self.parent(relative, write=True) as (parent, expected, volume, name, check):
            deadline = time.monotonic() + timeout
            with ExitStack() as stack:
                while True:
                    try:
                        check()
                        handle = stack.enter_context(self.verified_open(
                            parent, expected, volume, name, GENERIC_READ | GENERIC_WRITE,
                            0, FILE_OPEN_IF))
                        break
                    except OSError as exc:
                        if exc.winerror != ERROR_SHARING_VIOLATION:
                            raise
                        if time.monotonic() >= deadline:
                            raise Refused("Fixture lock already held") from None
                        time.sleep(0.02)
                check()
                yield handle
