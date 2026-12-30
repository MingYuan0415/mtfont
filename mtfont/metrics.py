"""Compare rasterized glyph bitmaps on a common baseline."""

from dataclasses import dataclass

MAX_SIDE = 4096
MAX_PIXELS = 4_194_304


@dataclass(frozen=True)
class Bitmap:
    """Tightly packed 8-bit grayscale bitmap; the first row is at y=top-1."""

    left: int
    top: int
    width: int
    height: int
    pixels: bytes

    def __post_init__(self) -> None:
        if self.width < 0 or self.height < 0:
            raise ValueError("bitmap dimensions must be non-negative")
        if len(self.pixels) != self.width * self.height:
            raise ValueError("pixel buffer length must equal width * height")


@dataclass(frozen=True)
class Difference:
    """Aligned bitmap buffers and their difference metrics."""

    left: int
    top: int
    width: int
    height: int
    reference: bytes
    candidate: bytes
    delta: bytes
    ink_error: float
    peak: int


def _place(
    destination: bytearray,
    source: Bitmap,
    left: int,
    top: int,
    stride: int,
) -> None:
    if source.width == 0 or source.height == 0:
        return
    x = source.left - left
    y = top - source.top
    for row in range(source.height):
        source_offset = row * source.width
        destination_offset = (y + row) * stride + x
        destination[destination_offset : destination_offset + source.width] = source.pixels[
            source_offset : source_offset + source.width
        ]


def align_bitmaps(a: Bitmap, b: Bitmap) -> tuple[int, int, int, int, bytes, bytes]:
    """Return the union box and two tightly packed A8 buffers."""
    boxes = [bitmap for bitmap in (a, b) if bitmap.width and bitmap.height]
    if not boxes:
        return 0, 0, 0, 0, b"", b""

    left = min(box.left for box in boxes)
    right = max(box.left + box.width for box in boxes)
    top = max(box.top for box in boxes)
    bottom = min(box.top - box.height for box in boxes)
    width = right - left
    height = top - bottom

    if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
        raise ValueError("aligned bitmap exceeds size limits")

    same_bounds = (
        a.left == b.left and a.top == b.top and a.width == b.width and a.height == b.height
    )
    if same_bounds:
        reference = a.pixels
        candidate = b.pixels
    else:
        reference_buffer = bytearray(width * height)
        candidate_buffer = bytearray(width * height)
        _place(reference_buffer, a, left, top, width)
        _place(candidate_buffer, b, left, top, width)
        reference = bytes(reference_buffer)
        candidate = bytes(candidate_buffer)

    return left, top, width, height, reference, candidate


def compare_bitmaps(a: Bitmap, b: Bitmap) -> Difference:
    """Align two bitmaps to their union bounds and compute pixel differences."""
    left, top, width, height, reference, candidate = align_bitmaps(a, b)
    delta_buffer = bytearray(len(reference))
    total_delta = 0
    total_ink = 0
    peak = 0
    for index, (ref_value, cand_value) in enumerate(zip(reference, candidate)):
        difference = abs(ref_value - cand_value)
        delta_buffer[index] = difference
        total_delta += difference
        total_ink += ref_value if ref_value >= cand_value else cand_value
        if difference > peak:
            peak = difference

    ink_error = total_delta / total_ink if total_ink else 0.0
    return Difference(
        left,
        top,
        width,
        height,
        reference,
        candidate,
        bytes(delta_buffer),
        ink_error,
        peak,
    )
