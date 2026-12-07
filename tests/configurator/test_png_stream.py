"""PNG preview validation retains neither the compressed chunk nor decoded frame."""

from io import BytesIO
import struct
import unittest
import zlib

from configurator.declarative import PNG_LIMIT, PREVIEW_DECODE_LIMIT, PREVIEW_PIXELS, PREVIEW_SIDE
from configurator.png import BLOCK, SIGNATURE, normalize_png_stream


def chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def image(width, height, *, colour=6, invalid_row=None):
    channels = 4 if colour == 6 else 3
    header = struct.pack(">IIBBBBB", width, height, 8, colour, 0, 0, 0)
    compressor = zlib.compressobj(1)
    row = bytes(1 + width * channels)
    bad_row = bytes((5,)) + row[1:]
    encoded = [
        compressor.compress(bad_row if index == invalid_row else row) for index in range(height)
    ]
    encoded.append(compressor.flush())
    return (
        SIGNATURE
        + chunk(b"IHDR", header)
        + chunk(b"tEXt", b"comment" + bytes(100 * 1024))
        + chunk(b"IDAT", b"".join(encoded))
        + chunk(b"IEND", b"")
    )


class SmallReads(BytesIO):
    def read(self, size=-1):
        assert 0 <= size <= BLOCK, f"unbounded PNG read: {size}"
        return super().read(size)


class StreamPreviewTest(unittest.TestCase):
    def normalize(self, raw, **options):
        destination = BytesIO()
        limits = {
            "byte_limit": PNG_LIMIT,
            "dimension": PREVIEW_SIDE,
            "pixels_limit": PREVIEW_PIXELS,
            "decode_limit": PREVIEW_DECODE_LIMIT,
        }
        dims = normalize_png_stream(SmallReads(raw), destination, **(limits | options))
        return dims, destination.getvalue()

    def test_exact_8k_rgba_accepts_large_previews_and_strips_metadata(self):
        source = image(7680, 4320)
        dims, output = self.normalize(source)
        self.assertEqual(dims, (7680, 4320))
        self.assertNotIn(b"comment", output)
        self.assertEqual(self.normalize(output), (dims, output))

    def test_preview_rejects_past_the_pixel_encoded_and_decode_budgets(self):
        source = image(8, 8, colour=2)
        for overrides, message in (
            ({"pixels_limit": 63}, "supported dimensions"),
            ({"byte_limit": len(source) - 1}, "encoded byte limit"),
            ({"decode_limit": 199}, "decoding bound"),
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaisesRegex(ValueError, message):
                    self.normalize(source, **overrides)

    def test_filter_is_checked_after_more_than_one_inflate_block(self):
        with self.assertRaisesRegex(ValueError, "invalid scanline filters"):
            self.normalize(image(7680, 4, invalid_row=3))

    def test_invalid_checksums_and_trailing_data_are_rejected(self):
        source = image(32, 16)
        with self.assertRaisesRegex(ValueError, "Invalid preview PNG chunks"):
            self.normalize(source[:-1] + bytes((source[-1] ^ 1,)))
        with self.assertRaisesRegex(ValueError, "Invalid PNG ending"):
            self.normalize(source + b"extra")
