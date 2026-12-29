# MTF1 Binary Format

MTF1 is a little-endian binary glyph container. Header offsets count bytes from the start of the file. The two index tables store offsets relative to their respective payloads. Bits within a byte are numbered from least significant bit 0.

## Header

The 64-byte header uses `struct <4sIIHHhhhH10I`.

| Offset | Size | Field | Meaning |
|---:|---:|---|---|
| 0 | 4 | magic | ASCII `MTF1` |
| 4 | 4 | size | Total file length in bytes |
| 8 | 4 | checksum | CRC-32 of bytes from offset 12 through `size - 1` |
| 12 | 2 | units | Source units per em, 16 to 16384 |
| 14 | 2 | grid | Outline grid units per em, 16 to 16384 |
| 16 | 2 | ascent | Signed vertical ascent in source units |
| 18 | 2 | descent | Signed vertical descent in source units |
| 20 | 2 | gap | Signed line gap in source units |
| 22 | 2 | default_advance | Unsigned default advance |
| 24 | 4 | count | Number of glyphs, 1 to 1114112 |
| 28 | 4 | nr | Number of character ranges, at least 1 |
| 32 | 4 | nt | Number of templates, at most 1048576 |
| 36 | 4 | ro | Range section offset, equal to 64 |
| 40 | 4 | co | Frequency model offset |
| 44 | 4 | pi | Template offset table offset |
| 48 | 4 | gi | Glyph offset table offset |
| 52 | 4 | shapes | Template data offset |
| 56 | 4 | records | Glyph data offset |
| 60 | 4 | meta | Metadata offset |

The checksum uses standard CRC-32 with initial and final XOR `0xFFFFFFFF`. It covers every byte after byte 11, including section tables, payloads and metadata. Bytes 0 through 11 are not covered.

Metrics must satisfy signed 16-bit ranges, `ascent > descent` and `ascent - descent + gap > 0`. `default_advance` is unsigned 16-bit. The reference encoder converts each signed source coordinate `v` to `floor((v * grid + floor(units / 2)) / units)`. Ties round toward positive infinity. Horizontal advances and vertical metrics remain in source units.

## Section Layout

| Section | Bytes | Contents |
|---|---|---|
| Ranges | `[ro, co)` | `nr` entries, 12 bytes each |
| Models | `[co, pi)` | 16 CDF tables, 130 bytes each |
| Template offsets | `[pi, gi)` | `nt + 1` offsets, 3 bytes each |
| Glyph offsets | `[gi, shapes)` | `count + 1` offsets, 3 bytes each |
| Templates | `[shapes, records)` | Concatenated template records |
| Glyph data | `[records, meta)` | Concatenated glyph streams |
| Metadata | `[meta, size)` | Optional UTF-8 text |

Required equalities are `ro = 64`, `co = ro + 12*nr`, `pi = co + 2080`, `gi = pi + 3*(nt + 1)` and `shapes = gi + 3*(count + 1)`. Also require `shapes <= records <= meta <= size`. Every 3-byte offset is unsigned little-endian. Offset tables must begin at 0, end at their section length and increase strictly. Each glyph stream is one slice between consecutive glyph offsets. Each template record is one slice between consecutive template offsets.

## Character Ranges

Each range entry is `start`, `end`, `base`, three unsigned 32-bit integers. Ranges are ordered and disjoint, with `start <= end <= 0x10FFFF`. No range may overlap surrogate code points `0xD800` through `0xDFFF`. The first `base` is 0. Each later `base` equals the previous `base` plus the previous range length `end - start + 1`. The final next glyph id must equal `count`.

Lookup finds the last range whose `start <= code point`, then requires `code point <= end`. The glyph id is `base + code point - start`. Omitted code points have no glyph. The glyph offset table maps each id `i` to bytes `[offset[i], offset[i + 1])`.

## Frequency Models

There are 16 CDF tables indexed 0 through 15. Each table is 65 unsigned 16-bit values. Entry 0 is 0, entry 64 is 4096 and entries are nondecreasing. A symbol `s` occupies `[table[s], table[s + 1])` with frequency `table[s + 1] - table[s]`. Zero frequency is allowed.

CDF construction scales a nonnegative histogram with positive sum to 4096. For each count `c`, the initial frequency is 0 when `c = 0`, otherwise `max(1, floor(c*4096/sum))`. If the sum is below 4096, add 1 to the first symbols in descending remainder order, breaking ties by original symbol index. If the sum exceeds 4096, remove surplus slots from the largest bins in descending frequency order, never reducing a nonzero frequency below 1. Failure to reach 4096 is an error.

Table 0 codes contour counts. Table 1 codes template ranks. Table `m + 1` codes residuals for coordinate mode `m` from 1 through 14. Tables 2 through 15 are therefore coordinate models.

## Byte rANS Coding

Each glyph uses one independent rANS stream. Constants are `SCALE = 12`, `TOTAL = 4096` and `LIMIT = 1048576`.

A stream begins with a 3-byte little-endian state in `[4096, 1048576)`. Later bytes are consumed forward. Renormalization reads bytes and updates `state = (state << 8) | byte` until `state >= 4096`.

Decode one symbol from `table` in three steps.

```text
slot = state & 4095
i = largest index with table[i] <= slot
state = (state >> 12) * (table[i + 1] - table[i]) + slot - table[i]
while state < 4096: state = (state << 8) | next_byte
```

Decode `width` raw bits by taking `state & ((1 << width) - 1)`, setting `state >>= width`, then applying the same renormalization loop. Width is 0 through 12. Low bits are returned first. A successful stream ends with `state = 4096` and no unread bytes.

For encoding, start at state 4096 and encode fields in reverse decoded order. For a symbol with `start = table[s]` and `freq = table[s + 1] - start`, emit low bytes while `state >= freq << 8`, shifting right 8 each time. Then set `state = ((state // freq) << 12) + state % freq + start`. For raw `width` bits, emit low bytes while `state >= LIMIT >> width`, then set `state = (state << width) | value`. Finish with the 3-byte little-endian state followed by emitted bytes in reverse emission order.

## Template Records

A template record starts with unsigned 16-bit `n`, at most 1024. This is followed by `ceil(n/4)` tag bytes and then mode data. Tag `i` is bits `2*(i%4)` through `2*(i%4)+1` of tag byte `i//4`. Valid tags are 0 for quadratic control, 1 for on-curve and 2 for cubic control. Tag 3 is invalid.

Mode data contains `n` mode pairs when `n > 0`, or 2 pairs when `n = 0`. Each pair is one byte. Its low nibble applies to the first value and its high nibble to the second value. For a mode nibble `m`, mode 0 consumes no prediction byte and starts with guess 0. Any nibble from 1 through 15 consumes one byte `b`. If `b < 128`, the signed prediction is `b`. If `b > 128`, it is `b - 256`. If `b = 128`, read a signed 16-bit little-endian value as the prediction. No bytes may remain after all pairs and modes are parsed.

## Glyph Streams

A glyph slice must contain at least 3 bytes. Bits 5 through 7 of byte 2 are reserved and must be zero. If bit `0x10` of byte 2 is set, clear that bit, read the final 2 bytes as an unsigned little-endian advance override and remove those two bytes before rANS decoding. Otherwise the advance is `default_advance`.

Decode `contour_count` from table 0. Value 62 or less is direct. Value 63 escapes to an 8-bit raw value. Require `contour_count <= 255`.

For each of these contours, decode a template rank from table 1 as follows.

```text
width = symbol(table1)
require width <= 20
rest = bits(min(width, 12))
if width > 12: rest |= bits(width - 12) << 12
rank = (1 << width) + rest - 1
require rank < nt
```

For a template with point count `n`, read `2*n` values, or 4 values for the rectangle template. Count 4 points for a rectangle and `len(tags)` points otherwise. A glyph may contain at most 255 contours and 1024 total points.

For each template mode and prediction guess, values with mode 1 through 14 decode a residual `z` from table `mode + 1`. If the CDF symbol is 63, read 9 bits then 8 bits and set `z = low9 | (high8 << 9)`. Otherwise, for mode greater than 6, read `mode - 6` extra bits and set `z = (z << (mode - 6)) | extra`. Apply zigzag decoding `delta = (z >> 1) ^ -(z & 1)` and add `delta` to the prediction guess. Modes 0 and 15 add no residual and keep the guess.

For a nonempty tag list, start both coordinate accumulators at 0 and decode point `j` as `x += value[2*j]` and `y += value[2*j + 1]`, preserving tag `j`. The first point pair is therefore absolute and later pairs are signed deltas. For an empty tag list, the four values `x, y, dx, dy` form a rectangle with points `(x, y)`, `(x + dx, y)`, `(x + dx, y + dy)` and `(x, y + dy)`. An empty tag list is a rectangle, never a zero-point contour. `dx` and `dy` are signed predictions relative to `x` and `y`.

A rectangle produces four on-curve points. Tagged contours may use quadratic control tag 0, on-curve tag 1 and cubic control tag 2. Cubic controls appear in pairs between on-curve points, and a contour containing a cubic control must begin on-curve. Coordinates must have absolute value at most 16383. Advance must be 0 through 65535. All contours are closed. Two successive quadratic controls have an implicit on-curve midpoint. When the first point is a quadratic control, the starting point is the final on-curve point or the midpoint of the first and final controls if both are off-curve.

The optional metadata section is UTF-8 text. The host reader validates its encoding. The C decoder checks the section bounds and checksum and leaves the bytes uninterpreted.
