"""Tiny archive preview input with removable metadata."""

import struct
import zlib


def chunk(kind, raw):
    return (
        len(raw).to_bytes(4, "big")
        + kind
        + raw
        + (zlib.crc32(kind + raw) & 0xFFFFFFFF).to_bytes(4, "big")
    )


def png():
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"tEXt", b"private path\0/Users/secret")
        + chunk(b"IDAT", zlib.compress(b"\0\0\0\0"))
        + chunk(b"IEND", b"")
    )
