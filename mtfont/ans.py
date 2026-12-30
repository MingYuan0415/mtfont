"""Single-state byte rANS. One independent stream per glyph, shared CDFs."""

from bisect import bisect_right

SCALE = 12
TOTAL = 1 << SCALE
LIMIT = TOTAL << 8


def cdf(counts: list[int]) -> tuple[int, ...]:
    """Scale a histogram to TOTAL by the largest remainder method."""
    total = sum(counts)
    if not total or min(counts) < 0:
        raise ValueError("expected non-negative counts with positive total")
    freq = [max(1, c * TOTAL // total) if c else 0 for c in counts]
    diff = TOTAL - sum(freq)
    if diff > 0:
        order = sorted(
            range(len(counts)), key=lambda i: counts[i] * TOTAL - freq[i] * total, reverse=True
        )
        for i in order[:diff]:
            freq[i] += 1
    elif diff < 0:
        # A rare symbol costs one slot. Take those slots from the largest bins.
        for i in sorted(range(len(counts)), key=freq.__getitem__, reverse=True):
            take = min(-diff, max(0, freq[i] - 1))
            freq[i] -= take
            diff += take
            if diff == 0:
                break
        if diff:
            raise ValueError("too many symbols for CDF")
    out = [0]
    for n in freq:
        out.append(out[-1] + n)
    return tuple(out)


def guide(table):
    """First possible symbol for each 32-slot interval."""
    return bytes(bisect_right(table, i) - 1 for i in range(0, TOTAL, 32))


class Encoder:
    """Push fields in reverse reading order."""

    def __init__(self):
        self.state = TOTAL
        self.out = bytearray()

    def symbol(self, table, value):
        start = table[value]
        freq = table[value + 1] - start
        if freq <= 0 or freq > TOTAL:
            raise ValueError("symbol absent from CDF")
        x = self.state
        while x >= freq << 8:
            self.out.append(x & 255)
            x >>= 8
        self.state = (x // freq << SCALE) + x % freq + start

    def bits(self, width, value):
        if not 0 <= width <= SCALE or not 0 <= value < 1 << width:
            raise ValueError("invalid bit field")
        x = self.state
        while x >= LIMIT >> width:
            self.out.append(x & 255)
            x >>= 8
        self.state = (x << width) | value

    def finish(self, *, compact=False):
        if compact:
            # Values below TOTAL unambiguously require one more state byte.
            if self.state < 32768:
                return self.state.to_bytes(2, "little") + self.out[::-1]
            head = (self.state >> 8).to_bytes(2, "little") + bytes([self.state & 255])
            return head + self.out[::-1]
        return self.state.to_bytes(3, "little") + self.out[::-1]


class Decoder:
    def __init__(self, data, *, compact=False):
        self.data = data
        self.pos = 2 if compact else 3
        state = int.from_bytes(data[: self.pos], "little")
        low, high = (128, 32768) if compact else (TOTAL, LIMIT)
        if len(data) < self.pos or not low <= state < high:
            raise ValueError("invalid initial rANS state")
        self._fill(state)

    def _fill(self, state):
        while state < TOTAL:
            if self.pos >= len(self.data):
                raise ValueError("truncated rANS stream")
            state = (state << 8) | self.data[self.pos]
            self.pos += 1
        self.state = state

    def symbol(self, table):
        slot = self.state & (TOTAL - 1)
        i = bisect_right(table, slot) - 1
        self._fill((self.state >> SCALE) * (table[i + 1] - table[i]) + slot - table[i])
        return i

    def bits(self, width):
        if not 0 <= width <= SCALE:
            raise ValueError("invalid bit width")
        value = self.state & ((1 << width) - 1)
        self._fill(self.state >> width)
        return value

    def finish(self):
        if self.state != TOTAL or self.pos != len(self.data):
            raise ValueError("rANS stream did not end at its origin")
