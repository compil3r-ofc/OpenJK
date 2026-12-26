"""Tests of the font generator (ttd/fonts.py)."""
import struct
import unittest

from ttd import fonts


def read_fontdat(data):
    """dfontdat_t from code/qcommon/qfiles.h: 256 glyphInfo_t, then five shorts."""
    glyphs = [dict(zip(("width", "height", "advance", "offset", "baseline", "s", "t", "s2", "t2"),
                       struct.unpack_from("<hhhhiffff", data, 28 * i))) for i in range(256)]
    point_size, height, ascender, descender, korean = struct.unpack_from("<hhhhh", data, 28 * 256)
    return glyphs, {"point_size": point_size, "height": height, "ascender": ascender, "descender": descender,
                    "korean": korean}


class Characters(unittest.TestCase):
    def test_code_page(self):
        self.assertEqual(fonts._char(65), "A")
        self.assertEqual(fonts._char(0xE9), "\u00e9")
        self.assertEqual(fonts._char(0x80), "\u20ac")       # Windows-1252, as the game's text is
        for code in (0, 10, 31, 127, 0x81, 0x8D):            # control codes and unassigned ones
            self.assertIsNone(fonts._char(code))


class Font(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.atlas = fonts.make_font("sans", 18)
        cls.glyphs, cls.info = read_fontdat(cls.data)

    def test_file_is_the_size_of_the_engines_struct(self):
        self.assertEqual(len(self.data), 256 * 28 + 12)
        self.assertEqual(self.data[256 * 28 + 10:], b"\0\0")

    def test_metrics(self):
        self.assertEqual(self.info["point_size"], 18)
        self.assertEqual(self.info["height"], self.info["ascender"] + self.info["descender"])
        self.assertGreater(self.info["ascender"], self.info["descender"])
        self.assertGreater(self.info["descender"], 0)
        self.assertEqual(self.info["korean"], 0)

    def test_atlas(self):
        self.assertEqual((self.atlas.mode, self.atlas.size), ("RGBA", (512, 512)))
        red, green, blue, alpha = self.atlas.split()
        for channel in (red, green, blue):
            self.assertEqual(channel.getextrema(), (255, 255))       # white, coverage in alpha
        self.assertEqual(alpha.getextrema(), (0, 255))

    def test_glyphs_are_where_the_table_says(self):
        alpha = self.atlas.getchannel("A")
        covered = alpha.copy()
        boxes = []
        for code, glyph in enumerate(self.glyphs):
            if not glyph["width"]:
                continue
            box = tuple(round(v * 512) for v in (glyph["s"], glyph["t"], glyph["s2"], glyph["t2"]))
            self.assertEqual((box[2] - box[0], box[3] - box[1]), (glyph["width"], glyph["height"]), code)
            self.assertTrue(0 <= box[0] < box[2] <= 512 and 0 <= box[1] < box[3] <= 512, code)
            self.assertIsNotNone(alpha.crop(box).getbbox(), "glyph %d has no ink" % code)
            covered.paste(0, box)
            boxes.append(box)
        # nothing is drawn outside the boxes of the table
        self.assertIsNone(covered.getbbox())
        # and no box touches another: neighbours would bleed when filtered
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                self.assertTrue(a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1], (a, b))

    def test_particular_glyphs(self):
        a, space, dot, g = (self.glyphs[ord(c)] for c in "A .g")
        self.assertGreater(a["advance"], 8)
        self.assertGreater(a["height"], 10)
        # the baseline value is the height of the glyph's top above the line
        self.assertEqual(a["baseline"], a["height"])
        self.assertLess(dot["baseline"], 5)
        self.assertLess(g["baseline"], g["height"])                  # hangs below the line
        self.assertEqual((space["width"], space["height"]), (0, 0))
        self.assertGreater(space["advance"], 3)
        for code in (0, 31, 127, 0x81):
            self.assertEqual(set(self.glyphs[code].values()), {0})

    def test_bigger_type_is_bigger(self):
        data, _atlas = fonts.make_font("sans", 36)
        glyphs, info = read_fontdat(data)
        self.assertGreater(glyphs[65]["height"], 1.8 * self.glyphs[65]["height"])
        self.assertEqual(info["point_size"], 36)

    def test_atlas_too_small(self):
        with self.assertRaisesRegex(RuntimeError, "font atlas too small for sans 40"):
            fonts.make_font("sans", 40, atlas_size=64)

    def test_every_font_the_engine_asks_for_has_a_face(self):
        self.assertEqual(set(fonts.ENGINE_FONTS), {"ocr_a", "ergoec", "anewhope", "arialnb", "aurabesh"})
        for face, size in fonts.ENGINE_FONTS.values():
            self.assertIn(face, fonts.FACES)
            self.assertGreater(size, 8)


class ConsoleCharacters(unittest.TestCase):
    def test_grid(self):
        image = fonts.make_console_charset()
        self.assertEqual((image.mode, image.size), ("RGBA", (512, 512)))
        alpha = image.getchannel("A")
        cell = 32
        for code in range(256):
            x, y = (code & 15) * cell, (code >> 4) * cell
            left = alpha.crop((x, y, x + cell // 2, y + cell))
            right = alpha.crop((x + cell // 2, y, x + cell, y + cell))
            # SCR_DrawSmallChar draws the left half of a cell
            self.assertIsNone(right.getbbox(), code)
            printable = fonts._char(code) not in (None, " ", "\u00a0", "\u00ad")
            self.assertEqual(left.getbbox() is not None, printable, code)

    def test_other_sizes(self):
        image = fonts.make_console_charset(256)
        self.assertEqual(image.size, (256, 256))
        self.assertIsNotNone(image.getchannel("A").crop((16, 64, 24, 80)).getbbox())    # "A"


if __name__ == "__main__":
    unittest.main()
