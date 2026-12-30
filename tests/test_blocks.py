import unittest

from mtfont.blocks import block_spans, indexed_blocks


class BlockTests(unittest.TestCase):
    def test_literal(self):
        index, data = indexed_blocks(iter([b"a", b"bc"]))
        self.assertEqual(index, bytes.fromhex("00 00 00 05 00 00"))
        self.assertEqual(data, b"\x01\x02abc")
        self.assertEqual(block_spans(index, data, 2), [(2, 3), (3, 5)])

    def test_boundaries(self):
        for n in [1, 15, 16, 17, 31, 32, 33]:
            records = [bytes([i]) * (255 + (i // 16) % 2) for i in range(n)]
            index, data = indexed_blocks(iter(records))
            self.assertEqual(data[0], 255)
            if n > 16:
                self.assertEqual(data[4096:4099], b"\0\0\1")
            spans = block_spans(memoryview(index), memoryview(data), n)
            self.assertEqual([data[a:b] for a, b in spans], records)
        _, data = indexed_blocks([b"abc", b"x" * 65535])
        self.assertEqual(data[:5], b"\0\3\0\xff\xff")

    def test_invalid(self):
        for records in ([], [b""], [b"1" * 65536], [b"x" * 65535] * 256):
            with self.assertRaises(ValueError):
                indexed_blocks(records)
        index, data = indexed_blocks([b"a", b"b"])
        for wrong, payload, count in (
            (index, data, 0),
            (index, data, 17),
            (index[:-1], data, 2),
            (b"\1" + index[1:], data, 2),
            (bytes(6), data, 2),
            (index, data[:-1], 2),
            (index, data + b"!", 2),
            (index, b"\1\0ab", 2),
            (index, b"\1\2ab", 2),
            (index, b"\0\0ab", 2),
        ):
            with self.subTest(wrong=wrong, data=payload), self.assertRaises(ValueError):
                block_spans(wrong, payload, count)
