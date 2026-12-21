"""Decode a PNG icon into the ARGB32 pixmap format used by StatusNotifierItem."""

from __future__ import annotations

import logging
import struct
import zlib
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
COLOR_TYPE_RGB = 2
COLOR_TYPE_RGBA = 6

log = logging.getLogger("pokadot.tray")


def _read_chunks(data: bytes) -> tuple[int, int, int, int, int, bytes]:
    width = height = bit_depth = color_type = interlace = 0
    compressed = bytearray()
    position = len(PNG_SIGNATURE)
    while position + 8 <= len(data):
        length = struct.unpack(">I", data[position : position + 4])[0]
        kind = data[position + 4 : position + 8]
        body = data[position + 8 : position + 8 + length]
        position += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            compressed.extend(body)
        elif kind == b"IEND":
            break
    return width, height, bit_depth, color_type, interlace, bytes(compressed)


def _unfilter_row(kind: int, row: bytearray, previous: bytes, channels: int) -> None:
    stride = len(row)
    if kind == 0:
        return
    if kind == 1:
        for index in range(channels, stride):
            row[index] = (row[index] + row[index - channels]) & 0xFF
        return
    if kind == 2:
        for index in range(stride):
            row[index] = (row[index] + previous[index]) & 0xFF
        return
    if kind == 3:
        for index in range(stride):
            left = row[index - channels] if index >= channels else 0
            row[index] = (row[index] + ((left + previous[index]) >> 1)) & 0xFF
        return
    if kind == 4:
        for index in range(stride):
            left = row[index - channels] if index >= channels else 0
            above = previous[index]
            upper_left = previous[index - channels] if index >= channels else 0
            estimate = left + above - upper_left
            distance_left = abs(estimate - left)
            distance_above = abs(estimate - above)
            distance_upper_left = abs(estimate - upper_left)
            if distance_left <= distance_above and distance_left <= distance_upper_left:
                predictor = left
            elif distance_above <= distance_upper_left:
                predictor = above
            else:
                predictor = upper_left
            row[index] = (row[index] + predictor) & 0xFF
        return
    raise ValueError(f"unsupported PNG filter {kind}")


def load_argb_pixmap(path: Path) -> tuple[int, int, bytes] | None:
    try:
        data = path.read_bytes()
        if not data.startswith(PNG_SIGNATURE):
            raise ValueError("not a PNG file")
        width, height, bit_depth, color_type, interlace, compressed = _read_chunks(data)
        if bit_depth != 8 or color_type not in (COLOR_TYPE_RGB, COLOR_TYPE_RGBA) or interlace != 0:
            raise ValueError("expected a non-interlaced 8-bit RGB or RGBA PNG")
        channels = 4 if color_type == COLOR_TYPE_RGBA else 3
        stride = width * channels
        raw = zlib.decompress(compressed)
        if len(raw) != height * (stride + 1):
            raise ValueError("unexpected PNG data length")
        pixels = bytearray(width * height * 4)
        previous = bytes(stride)
        position = 0
        for row_index in range(height):
            filter_kind = raw[position]
            position += 1
            row = bytearray(raw[position : position + stride])
            position += stride
            _unfilter_row(filter_kind, row, previous, channels)
            base = row_index * width * 4
            if channels == 4:
                for column in range(width):
                    red, green, blue, alpha = row[column * 4 : column * 4 + 4]
                    pixels[base + column * 4 : base + column * 4 + 4] = bytes((alpha, red, green, blue))
            else:
                for column in range(width):
                    red, green, blue = row[column * 3 : column * 3 + 3]
                    pixels[base + column * 4 : base + column * 4 + 4] = bytes((255, red, green, blue))
            previous = bytes(row)
        return width, height, bytes(pixels)
    except (OSError, ValueError, IndexError, struct.error, zlib.error) as error:
        log.warning("cannot load tray icon %s: %s", path, error)
        return None
