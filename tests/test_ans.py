import random
import unittest

from mtfont.ans import Decoder, Encoder, cdf


class AnsTests(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(cdf([1, 0, 3]), (0, 1024, 1024, 4096))
        self.assertEqual(cdf([50000, 1, 0, 1]), (0, 4094, 4095, 4095, 4096))
        for values in ([], [0], [0, -1], [1] * 4097):
            with self.assertRaises(ValueError):
                cdf(values)

    def test_known_stream(self):
        # Two low-frequency symbols plus a raw bit. State changes in push order:
        # 4096 -> 8193 -> 131072 (emits 01) -> 8192 (emits 00 and 00).
        table = cdf([1, 4095])
        enc = Encoder()
        enc.bits(1, 1)
        enc.symbol(table, 0)
        enc.symbol(table, 0)
        self.assertEqual(enc.finish(), bytes.fromhex("00 20 00 00 00 01"))
        dec = Decoder(enc.finish())
        self.assertEqual([dec.symbol(table), dec.symbol(table), dec.bits(1)], [0, 0, 1])
        dec.finish()

    def test_compact_state_boundaries(self):
        for state, hex_bytes in [
            (4096, "00 10"),
            (32767, "ff 7f"),
            (32768, "80 00 00"),
            (1048575, "ff 0f ff"),
        ]:
            enc = Encoder()
            enc.state = state
            raw = enc.finish(compact=True)
            self.assertEqual(raw, bytes.fromhex(hex_bytes))
            dec = Decoder(raw, compact=True)
            self.assertEqual(dec.state, state)
            self.assertEqual(dec.pos, len(raw))
        for hex_bytes in ["", "80", "7f 00 00", "80 00", "00 80"]:
            with self.assertRaises(ValueError):
                Decoder(bytes.fromhex(hex_bytes), compact=True)

    def test_invalid(self):
        for raw in ("", "00 10", "ff 0f 00", "00 00 10", "00 10 00 ff", "01 10 00"):
            with self.assertRaises(ValueError):
                Decoder(bytes.fromhex(raw)).finish()
        with self.assertRaises(ValueError):
            Encoder().symbol(cdf([0, 1]), 0)
        with self.assertRaises(ValueError):
            Encoder().symbol((2, 1), 0)
        with self.assertRaises(ValueError):
            Decoder(bytes.fromhex("00 10 00")).bits(12)

    def test_mixed_fields(self):
        rng = random.Random(7)
        for counts in ([1, 0, 3], [1, 1024, 1], [1] * 64):
            t = cdf(counts)
            fields = [
                (n, rng.randrange(1 << n), rng.choices(range(len(counts)), counts)[0])
                for n in list(range(13)) * 200
            ]
            enc = Encoder()
            for n, value, symbol in reversed(fields):
                enc.symbol(t, symbol)
                enc.bits(n, value)
            dec = Decoder(enc.finish())
            for n, value, symbol in fields:
                self.assertEqual(dec.bits(n), value)
                self.assertEqual(dec.symbol(t), symbol)
            dec.finish()
