"""Bounded inert PNG normalization shared by previews and frozen icons."""

from io import BytesIO
import struct
import zlib

from .owned_io import checkpoint

SIGNATURE = b"\x89PNG\r\n\x1a\n"
BLOCK = 64 * 1024
MAX_CHUNKS = 4096
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}


class Scanlines:
    """Validate a bounded zlib stream without retaining the decoded image."""

    def __init__(self, stride, expected):
        self.decoder = zlib.decompressobj()
        self.stride = stride
        self.expected = expected
        self.decoded = 0

    def feed(self, compressed):
        while True:
            checkpoint()
            try:
                pixels = self.decoder.decompress(compressed, BLOCK)
            except zlib.error as exc:
                raise ValueError("Invalid preview pixel compression.") from exc
            end = self.decoded + len(pixels)
            if end > self.expected or self.decoder.unused_data:
                raise ValueError("Preview pixel stream exceeds or differs from its dimensions.")
            first = (-self.decoded) % self.stride
            if any(pixels[i] > 4 for i in range(first, len(pixels), self.stride)):
                raise ValueError("Preview contains invalid scanline filters.")
            self.decoded = end
            tail = self.decoder.unconsumed_tail
            if tail and not pixels and len(tail) == len(compressed):
                raise ValueError("Invalid preview pixel compression.")
            if not tail and len(pixels) < BLOCK:
                break
            compressed = tail

    def finish(self):
        if self.decoded != self.expected or not self.decoder.eof:
            raise ValueError("Preview pixel stream exceeds or differs from its dimensions.")


def normalize_png_stream(source, target, *, byte_limit, dimension, pixels_limit, decode_limit):
    """Copy bounded validated chunks, stripping metadata. Publish target only on success."""
    remaining = byte_limit

    def read(size):
        nonlocal remaining
        checkpoint()
        if size > remaining:
            raise ValueError("Preview PNG exceeds the encoded byte limit.")
        data = source.read(size)
        if len(data) != size:
            raise ValueError("Truncated preview PNG.")
        remaining -= size
        return data

    if read(len(SIGNATURE)) != SIGNATURE:
        raise ValueError("Preview must be a bounded PNG.")
    target.write(SIGNATURE)
    seen_data = False
    data_ended = False
    palette = 0
    transparency = False
    for count in range(MAX_CHUNKS):
        header = read(8)
        size, kind = struct.unpack(">I4s", header)
        if size + 4 > remaining:
            raise ValueError("Preview PNG exceeds the encoded byte limit.")
        if count == 0:
            if kind != b"IHDR" or size != 13:
                raise ValueError("Missing preview dimensions.")
            width, height, depth, colour, compression, filtering, interlace = struct.unpack(
                ">II5B", data := read(size)
            )
            if (
                not 1 <= width <= dimension
                or not 1 <= height <= dimension
                or width * height > pixels_limit
            ):
                raise ValueError("Preview exceeds supported dimensions.")
            if (
                colour not in CHANNELS
                or depth not in DEPTHS[colour]
                or compression
                or filtering
                or interlace
            ):
                raise ValueError("Preview requires supported noninterlaced PNG pixels.")
            stride = (width * CHANNELS[colour] * depth + 7) // 8 + 1
            expected = stride * height
            if expected > decode_limit:
                raise ValueError("Preview pixels exceed the decoding bound.")
            scanlines = Scanlines(stride, expected)
        elif kind == b"IHDR":
            raise ValueError("Duplicate preview header.")
        elif kind == b"PLTE":
            if (
                palette
                or transparency
                or seen_data
                or colour in (0, 4)
                or not 3 <= size <= 768
                or size % 3
                or colour == 3
                and size // 3 > 2**depth
            ):
                raise ValueError("Invalid PNG palette presence, order or length.")
            data = read(size)
            palette = size // 3
        elif kind == b"tRNS":
            if transparency or seen_data or colour not in (0, 2, 3):
                raise ValueError("Invalid PNG transparency presence or order.")
            if colour == 3 and (not palette or not 1 <= size <= palette):
                raise ValueError("Indexed transparency requires a preceding matching palette.")
            if colour in (0, 2) and size != (2 if colour == 0 else 6):
                raise ValueError("Invalid PNG transparent sample.")
            data = read(size)
            if colour in (0, 2) and any(
                int.from_bytes(data[i : i + 2], "big") >= 2**depth for i in range(0, size, 2)
            ):
                raise ValueError("Invalid PNG transparent sample.")
            transparency = True
        elif kind == b"IEND":
            if size or not seen_data:
                raise ValueError("Invalid PNG ending.")
            data = b""
        else:
            if kind == b"IDAT":
                if colour == 3 and not palette:
                    raise ValueError("Indexed PNG requires a preceding palette.")
                if data_ended:
                    raise ValueError("Nonconsecutive PNG image data.")
                seen_data = True
            elif not kind[0] & 32:
                raise ValueError("Unsupported critical PNG chunk.")
            elif seen_data:
                data_ended = True

            if kind == b"IDAT":
                target.write(header)
            crc = zlib.crc32(kind)
            left = size
            while left:
                part = read(min(left, BLOCK))
                crc = zlib.crc32(part, crc)
                if kind == b"IDAT":
                    scanlines.feed(part)
                    target.write(part)
                left -= len(part)
            checksum = read(4)
            if crc != int.from_bytes(checksum, "big"):
                raise ValueError("Invalid preview PNG chunks.")
            if kind == b"IDAT":
                target.write(checksum)
            continue

        checksum = read(4)
        if zlib.crc32(data, zlib.crc32(kind)) != int.from_bytes(checksum, "big"):
            raise ValueError("Invalid preview PNG chunks.")
        target.writelines((header, data, checksum))
        if kind == b"IEND":
            if source.read(1):
                raise ValueError("Invalid PNG ending.")
            scanlines.finish()
            return width, height
    raise ValueError("Invalid preview PNG chunks.")


def normalize_png(raw, *, byte_limit, dimension, pixels_limit, decode_limit):
    """Normalize small in-memory PNGs using the same checks as disk-spooled previews."""
    if not 33 <= len(raw) <= byte_limit:
        raise ValueError("Preview must be a bounded PNG.")
    output = BytesIO()
    normalize_png_stream(
        BytesIO(raw),
        output,
        byte_limit=byte_limit,
        dimension=dimension,
        pixels_limit=pixels_limit,
        decode_limit=decode_limit,
    )
    return output.getvalue()
