"""Bounded archive and image primitives used by authored scene packs."""

import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import zipfile

from .png import normalize_png
from .fileio import fingerprint

LIMIT = 20 * 1024 * 1024
PREVIEW_LIMIT = 16 * 1024 * 1024
PREVIEW_MAX_SIDE = 4096
PREVIEW_MAX_PIXELS = 8_388_608
MAX_FILES = 14


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + "\n"
    ).encode()


def read_file(source, limit):
    path = Path(source).expanduser()
    if (
        not path.is_absolute()
        or path != path.resolve()
        or any(not c.isprintable() for c in str(path))
    ):
        raise ValueError("Choose an absolute regular file without symlink components.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ValueError("Exchange input is not a bounded regular file.")
        chunks = []
        count = 0
        while chunk := os.read(fd, min(65536, limit + 1 - count)):
            count += len(chunk)
            if count > limit:
                raise ValueError("Exchange input exceeds its size bound.")
            chunks.append(chunk)
        if (
            fingerprint(before) != fingerprint(os.fstat(fd))
            or fingerprint(before) != fingerprint(os.stat(path, follow_symlinks=False))
            or path != path.resolve()
        ):
            raise ValueError("Exchange input changed while reading.")
        return b"".join(chunks)
    finally:
        os.close(fd)


def preview_bytes(raw):
    return normalize_png(
        raw,
        byte_limit=PREVIEW_LIMIT,
        dimension=PREVIEW_MAX_SIDE,
        pixels_limit=PREVIEW_MAX_PIXELS,
        decode_limit=40 * 1024 * 1024,
    )


def write_stored_archive(files):
    """Encode deterministic, regular-file-only exchange members."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, raw in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(info, raw)
    raw = stream.getvalue()
    if len(raw) > LIMIT:
        raise ValueError("Exchange exceeds 20 MiB.")
    return raw


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate exchange metadata key.")
        result[key] = value
    return result


def read_stored_archive(raw, *, min_files=3, max_files=MAX_FILES, member_limit=PREVIEW_LIMIT):
    """Verify bounded flat ZIP members without extracting any paths."""
    # Bound central-directory allocation before ZipFile builds its index.
    # Our format uses no ZIP64, multi-disk records, prefix or ZIP comments.
    if len(raw) < 22 or raw[:4] != b"PK\x03\x04":
        raise ValueError("Not a supported scene archive.")
    signature, disk, directory_disk, local_count, count, size, offset, comment = struct.unpack(
        "<4s4H2IH", raw[-22:]
    )
    if (
        signature != b"PK\x05\x06"
        or disk
        or directory_disk
        or comment
        or local_count != count
        or not min_files <= count <= max_files
        or size > count * 110
        or offset + size != len(raw) - 22
    ):
        raise ValueError("Unsupported or oversized archive directory.")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        if not min_files <= len(infos) <= max_files or len({row.filename for row in infos}) != len(
            infos
        ):
            raise ValueError("Invalid exchange member count or duplicate names.")
        files = {}
        total = 0
        for row in infos:
            name = row.filename
            mode = row.external_attr >> 16
            if (
                Path(name).name != name
                or name in ("", ".", "..")
                or "\\" in name
                or any(not c.isprintable() for c in name)
                or row.is_dir()
                or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                or row.flag_bits & 1
                or row.compress_type != zipfile.ZIP_STORED
                or row.file_size > member_limit
            ):
                raise ValueError("Unsupported exchange member, path, type or compression.")
            total += row.file_size
            if total > LIMIT:
                raise ValueError("Exchange expands beyond 20 MiB.")
            files[name] = archive.read(row)
    return files
