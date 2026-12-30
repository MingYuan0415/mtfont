# MTF2 binary format

MTF2 is a little-endian container for independently decodable glyphs. Both readers require the four-byte MTF2 signature. Header offsets count bytes from the start of the file. Bit 0 is the least significant bit.

## Header

The 64-byte header uses `struct <4sIIHHhhhH10I`.

| Offset | Size | Field | Meaning |
|---:|---:|---|---|
| 0 | 4 | magic | ASCII `MTF2` |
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
| 48 | 4 | gi | Glyph block index offset |
| 52 | 4 | shapes | Template data offset |
| 56 | 4 | records | Glyph data offset |
| 60 | 4 | meta | Metadata offset |

The checksum uses standard CRC-32 with initial and final XOR `0xFFFFFFFF`. It covers every byte after byte 11, including section tables, payloads and metadata. Bytes 0 through 11 are not covered.

Metrics must satisfy signed 16-bit ranges, `ascent > descent` and `ascent - descent + gap > 0`. `default_advance` is unsigned 16-bit. The reference encoder converts each signed source coordinate `v` to `floor((v * grid + floor(units / 2)) / units)`. Ties round toward positive infinity. Horizontal advances and vertical metrics remain in source units.

## Section Layout

| Section | Bytes | Contents |
|---|---|---|
| Ranges | `[ro, co)` | `nr` entries, 12 bytes each |
| Models | `[co, pi)` | 16 CDF tables of 130 bytes, then 16 guides of 128 bytes |
| Template offsets | `[pi, gi)` | `nt + 1` offsets, 3 bytes each |
| Block offsets | `[gi, shapes)` | `B + 1` offsets, 3 bytes each |
| Templates | `[shapes, records)` | Concatenated template records |
| Glyph data | `[records, meta)` | Blocks of lengths and glyph streams |
| Metadata | `[meta, size)` | Optional UTF-8 text |

The number of glyph blocks is `B = ceil(count/16)`. Required equalities are `ro = 64`, `co = ro + 12*nr`, `pi = co + 2080 + 2048`, `gi = pi + 3*(nt + 1)` and `shapes = gi + 3*(B + 1)`. Also require `shapes <= records <= meta <= size`.

The two offset tables contain unsigned 24-bit little-endian integers. Template offsets are relative to `shapes`. Block offsets are relative to `records`. Each table starts at zero, increases strictly and ends at its payload length. Consecutive offsets delimit one template or one block.

The optional metadata section is UTF-8 text. The host reader validates its encoding. The C decoder checks the section bounds and checksum and leaves the bytes uninterpreted.

## Character ranges and glyph blocks

Each range entry is `start`, `end`, `base`, three unsigned 32-bit integers. Ranges are ordered and disjoint, with `start <= end <= 0x10FFFF`. No range may overlap surrogate code points `0xD800` through `0xDFFF`. The first `base` is 0. Each later `base` equals the previous `base` plus the previous range length `end - start + 1`. The final next glyph id must equal `count`.

Lookup finds the last range whose `start <= code point`, then requires `code point <= end`. The glyph id is `base + code point - start`. Omitted code points have no glyph.

A block contains 16 consecutive glyphs, with a shorter final block when needed.

For a block of `k` glyphs, read `k` nonzero byte lengths. If the first byte is zero, skip that marker and read `k` nonzero unsigned 16-bit lengths instead. The lengths cover only the consecutive glyph records following the lengths. Their sum must consume the block exactly. To find glyph `i`, read block `i // 16` and sum the first `i % 16` lengths. No other glyph stream is decoded.

## Frequency Models

There are 16 CDF tables indexed 0 through 15. Each table is 65 unsigned 16-bit values. Entry 0 is 0, entry 64 is 4096 and entries are nondecreasing. A symbol `s` occupies `[table[s], table[s + 1])` with frequency `table[s + 1] - table[s]`. Zero frequency is allowed.

CDF construction scales a nonnegative histogram with positive sum to 4096. For each count `c`, the initial frequency is 0 when `c = 0`, otherwise `max(1, floor(c*4096/sum))`. If the sum is below 4096, add 1 to the first symbols in descending remainder order, breaking ties by original symbol index. If the sum exceeds 4096, remove surplus slots from the largest bins in descending frequency order, never reducing a nonzero frequency below 1. Failure to reach 4096 is an error.

Table 0 codes component counts. Table 1 codes template rank widths. Table `m + 1` codes residuals for coordinate mode `m` from 1 through 14. Tables 2 through 15 are therefore coordinate models.

The 16 CDFs are followed by 16 guides of 128 bytes in model order. For each bucket `b` from 0 through 127, the guide stores the symbol `s` satisfying `table[s] <= 32*b < table[s+1]`. A decoder can start at `guide[slot >> 5]` and advance while `table[s+1] <= slot`. The guides must agree with the CDFs, including across zero-frequency symbols.

## Glyph records

Each record starts with a 16-bit prefix. Bit 15 indicates a trailing unsigned 16-bit advance override. Without an override, use `default_advance`. If present, remove the override from the stream and clear that flag before interpreting the remaining prefix as `h`.

| Prefix | Initial rANS state |
|---|---|
| `0..127` | Invalid |
| `128..4095` | `(h << 8) + next_byte`, consuming one more byte |
| `4096..32767` | `h` |

The inverse writes a state below 32768 directly. Larger states use the high bits as the prefix and emit the low byte immediately after it. The encoder appends the emitted rANS bytes in reverse emission order, followed by the optional advance. A truncated prefix, missing byte, invalid end state or leftover data is an error.

### Byte rANS coding

Each glyph uses one independent rANS stream. Constants are `SCALE = 12`, `TOTAL = 4096` and `LIMIT = 1048576`.

Starting with the initial state above, consume bytes forward. Renormalization reads bytes and updates `state = (state << 8) | byte` until `state >= 4096`.

To decode a symbol, use the table for its model.

```text
slot = state & 4095
i = largest index with table[i] <= slot
state = (state >> 12) * (table[i + 1] - table[i]) + slot - table[i]
while state < 4096: state = (state << 8) | next_byte
```

Decode `width` raw bits by taking `state & ((1 << width) - 1)`, setting `state >>= width`, then applying the same renormalization loop. Width is 0 through 12. Low bits are returned first. A successful stream ends with `state = 4096` and no unread bytes.

For encoding, start at state 4096 and encode fields in reverse decoded order. For a symbol with `start = table[s]` and `freq = table[s + 1] - start`, emit low bytes while `state >= freq << 8`, shifting right 8 each time. Then set `state = ((state // freq) << 12) + state % freq + start`. For raw `width` bits, emit low bytes while `state >= LIMIT >> width`, then set `state = (state << width) | value`. Write the resulting state using the record prefix described above.

### Component count and template ranks

Decode the component count from table 0. Values 0 through 62 give the count directly. Symbol 63 escapes to an 8-bit raw count. Each component consists of one template rank followed by the residuals for that template. A template expands to one or more complete contours, in order. The expanded glyph can have at most 255 contours and 1024 points.

For each component, decode its template rank using table 1.

```text
width = symbol(table1)
require width <= 20
rest = bits(min(width, 12))
if width > 12: rest |= bits(width - 12) << 12
rank = (1 << width) + rest - 1
require rank < nt
```

## Component templates

Parse consecutive contours until the end of the template slice. Each contour starts with a point count `n`, encoded as a byte or as 255 followed by an unsigned 16-bit count. Zero denotes a rectangle with four on-curve points.

For `n > 0`, read `ceil(n/4)` tag bytes. Tag `i` occupies bits `2*(i%4)` through `2*(i%4)+1` of tag byte `i//4`. Tag 3 is invalid.

The contour then stores `n` mode pairs, or two pairs for a rectangle. Each pair begins with a byte whose low and high nibbles describe X and Y respectively. Read any prediction bytes for X before those for Y. Mode 0 consumes no prediction and adds zero to its usual base. Every other mode consumes a prediction.

Each axis normally uses its preceding coordinate within this contour, starting at zero. An optional byte `223..253` before a prediction replaces that base for this axis only. Subtract 223 to get the anchor. Anchor zero selects the origin. Anchor `j > 0` selects the same axis of physical point `j`, numbered from 1 within the current component. Only previously emitted points are eligible. A second anchor prefix is invalid.

| Prediction byte | Signed guess |
|---|---|
| `0..222` | Byte minus 64 |
| `254` | 159 plus the next unsigned byte |
| `255` | The following signed little-endian 16-bit value |

Mode 15 adds only the guess to the selected base. Modes 1 through 14 also add a zigzag-decoded residual. Decode its symbol from table `mode + 1`. For symbol 63 read 9 bits then 8 bits and set `z = low9 | (high8 << 9)`. For any other symbol use `shift = max(0, mode - 10)` and `z = (symbol << shift) + bits(shift)`. Decode the signed residual as `(z >> 1) ^ -(z & 1)`.

A rectangle first emits `(x, y)`. Its second pair computes the opposite corner `(u, v)` using the same base rules, with only the first corner available inside this rectangle. Append `(u, y)`, `(u, v)`, `(x, v)` in order. All four points are then available to subsequent contours in this component, subject to the anchor range. Start fresh at the next component.

Tagged contours may use quadratic control tag 0, on-curve tag 1 and cubic control tag 2. Cubic controls appear in pairs between on-curve points, and a contour containing a cubic control must begin on-curve. Coordinates must have absolute value at most 16383. Advance must be 0 through 65535. All contours are closed. Two successive quadratic controls have an implicit on-curve midpoint. When the first point is a quadratic control, the starting point is the final on-curve point or the midpoint of the first and final controls if both are off-curve.
