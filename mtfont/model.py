"""In-memory glyphs and the common MTFont wire limits."""

from dataclasses import dataclass
from struct import Struct

HEADER = Struct("<4sIIHHhhhH10I")
RANGE = Struct("<III")
CDF = Struct("<65H")
MODELS = 16
# Modes above this number carry additional raw bits per residual.
LEGACY_DIRECT = 6
COMPACT_DIRECT = 10

# MTF2 reserves 31 anchor prefixes and two escapes above the short guesses.
ANCHOR_FIRST = 223
MEDIUM = 254
WIDE = 255
SHORT_MIN = -64
MEDIUM_MIN = SHORT_MIN + ANCHOR_FIRST
MEDIUM_MAX = MEDIUM_MIN + 255
MAX_POINTS = 1024
MAX_CONTOURS = 255
MAX_TEMPLATES = 1 << 20
MAX_COORD = 16383

# Tag values agree with FreeType: quadratic control, on-curve, cubic control.
Point = tuple[int, int, int]
Contour = tuple[Point, ...]
Contours = tuple[Contour, ...]


@dataclass(frozen=True, slots=True)
class Metrics:
    units: int
    ascent: int
    descent: int
    line_gap: int

    def check(self):
        if not 16 <= self.units <= 16384:
            raise ValueError("invalid units per em")
        if not all(-32768 <= x <= 32767 for x in (self.ascent, self.descent, self.line_gap)):
            raise ValueError("font metrics exceed signed 16-bit range")
        if self.ascent <= self.descent or self.ascent - self.descent + self.line_gap <= 0:
            raise ValueError("invalid vertical metrics")


@dataclass(frozen=True, slots=True)
class Glyph:
    advance: int
    contours: Contours

    def check(self):
        if not 0 <= self.advance <= 65535 or len(self.contours) > MAX_CONTOURS:
            raise ValueError("advance or contour count exceeds MTFont limits")
        if sum(map(len, self.contours)) > MAX_POINTS:
            raise ValueError("glyph exceeds MTFont point limit")
        for contour in self.contours:
            if not contour:
                raise ValueError("empty contour")
            for x, y, tag in contour:
                if abs(x) > MAX_COORD or abs(y) > MAX_COORD or tag not in (0, 1, 2):
                    raise ValueError("invalid outline point")
            # Cubic control points always come in pairs between on-curve points.
            tags = [p[2] for p in contour]
            if 2 in tags:
                if tags[0] != 1:
                    raise ValueError("cubic contour must begin on-curve")
                i = 1
                while i < len(tags):
                    if tags[i] != 2:
                        i += 1
                        continue
                    if (
                        tags[i - 1] != 1
                        or i + 1 == len(tags)
                        or tags[i + 1] != 2
                        or tags[(i + 2) % len(tags)] != 1
                    ):
                        raise ValueError("unpaired cubic control")
                    i += 2


def quantize(glyph: Glyph, units: int, grid: int) -> Glyph:
    """Scale geometry to grid coordinates. Advances stay in source units."""
    if units == grid:
        return glyph
    half = units // 2
    return Glyph(
        glyph.advance,
        tuple(
            tuple(
                ((x * grid + half) // units, (y * grid + half) // units, t) for x, y, t in contour
            )
            for contour in glyph.contours
        ),
    )
