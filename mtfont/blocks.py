"""MTF2 glyph index. Only the first offset of each small block is absolute."""

from itertools import islice
from struct import pack, unpack_from

BLOCK_SIZE = 16


def indexed_blocks(records):
    """Emit one 24-bit offset per block and a terminal offset."""
    records = iter(records)
    index, data = bytearray(), bytearray()
    while block := list(islice(records, BLOCK_SIZE)):
        lengths = list(map(len, block))
        if not min(lengths) or max(lengths) > 65535:
            raise ValueError("invalid glyph record length")
        index.extend(len(data).to_bytes(3, "little"))
        if max(lengths) > 255:
            data.append(0)
            data.extend(pack(f"<{len(block)}H", *lengths))
        else:
            data.extend(lengths)
        for record in block:
            data.extend(record)
        if len(data) >= 1 << 24:
            raise ValueError("glyph blocks exceed 24-bit offsets")
    if not data:
        raise ValueError("empty glyph index")
    index.extend(len(data).to_bytes(3, "little"))
    return index, data


def block_spans(index, data, count):
    """Expand the validated index into [start,end) slices for the host reader."""
    blocks = (count + BLOCK_SIZE - 1) // BLOCK_SIZE
    if count <= 0 or len(index) != 3 * (blocks + 1) or any(index[:3]):
        raise ValueError("invalid block index")
    pos = 0
    spans = []
    for i in range(blocks):
        end = int.from_bytes(index[3 * i + 3 : 3 * i + 6], "little")
        n = min(BLOCK_SIZE, count - i * BLOCK_SIZE)
        if not pos < end <= len(data):
            raise ValueError("invalid block boundary")
        wide = data[pos] == 0
        pos += wide
        if pos + n * (1 + wide) > end:
            raise ValueError("truncated block lengths")
        lengths = unpack_from(f"<{n}H", data, pos) if wide else data[pos : pos + n]
        pos += n * (1 + wide)
        if not min(lengths) or pos + sum(lengths) != end:
            raise ValueError("inconsistent glyph lengths")
        for size in lengths:
            spans.append((pos, pos + size))
            pos += size
    if pos != len(data):
        raise ValueError("trailing glyph data")
    return spans
