"""Tests of the procedural textures (ttd/images.py)."""
import colorsys
import unittest

from ttd import images


def power_of_two(n):
    return n > 0 and n & (n - 1) == 0


def pixels(image):
    """The image's pixels as (r, g, b), row after row."""
    data = image.convert("RGB").tobytes()
    return [tuple(data[i:i + 3]) for i in range(0, len(data), 3)]


def mean(image):
    data = pixels(image)
    return tuple(sum(p[i] for p in data) / len(data) for i in range(3))


class Building(unittest.TestCase):
    def test_noise(self):
        n = images.noise(32, seed=1, lo=40, hi=90)
        self.assertEqual((n.mode, n.size), ("L", (32, 32)))
        low, high = n.getextrema()
        self.assertTrue(40 <= low < high <= 90, (low, high))
        self.assertEqual(n.tobytes(), images.noise(32, seed=1, lo=40, hi=90).tobytes())
        self.assertNotEqual(n.tobytes(), images.noise(32, seed=2, lo=40, hi=90).tobytes())

    def test_blurred_noise_tiles(self):
        n = images.noise(64, seed=3, blur=2.0)
        px = n.load()

        def step(x0, x1):
            return sum(abs(px[x0, y] - px[x1, y]) for y in range(64)) / 64.0

        inside = sum(step(x, x + 1) for x in range(63)) / 63.0
        # going off one edge and on at the other is as smooth as anywhere else
        self.assertLess(step(63, 0), 1.5 * inside)
        self.assertLess(sum(abs(px[x, 63] - px[x, 0]) for x in range(64)) / 64.0, 1.5 * inside)
        # which unblurred noise is not: its neighbours have nothing in common
        raw = images.noise(64, seed=3).load()
        self.assertGreater(sum(abs(raw[x, 0] - raw[x + 1, 0]) for x in range(63)) / 63.0, 5 * inside)

    def test_tint(self):
        gray = images.Image.new("L", (3, 1))
        gray.putdata([0, 255, 128])
        out = images.tint(gray, (10, 20, 30), (110, 220, 130))
        self.assertEqual(pixels(out), [(10, 20, 30), (110, 220, 130), (60, 120, 80)])

    def test_solid_stays_near_its_colour(self):
        image = images.solid(32, (200, 100, 10), grain=10)
        for r, g, b in pixels(image):
            self.assertTrue(abs(r - 200) <= 18 and abs(g - 100) <= 18 and 0 <= b <= 28, (r, g, b))
        self.assertGreater(len(set(pixels(image))), 1)

    def test_star(self):
        points = images._star(10.0, 20.0, 6.0, 2.0, points=5)
        self.assertEqual(len(points), 10)
        radii = [round(((x - 10) ** 2 + (y - 20) ** 2) ** 0.5, 6) for x, y in points]
        self.assertEqual(radii, [6.0, 2.0] * 5)
        self.assertAlmostEqual(points[0][0], 10.0)
        self.assertAlmostEqual(points[0][1], 14.0)       # the first point is straight up


class Textures(unittest.TestCase):
    # generator, mode, size, takes a seed
    OPAQUE = [
        (images.stone_blocks, (256, 256)), (images.flagstones, (256, 256)), (images.wood_planks, (256, 256)),
        (images.patchwork, (256, 256)), (images.bone, (128, 128)),
        (images.sky, (256, 256)), (images.rune_scroll, (256, 256)), (images.water, (128, 128)),
        (images.menu_background, (1024, 512)), (images.console_background, (256, 256)),
        (images.skin, (64, 64)), (images.beard, (64, 64)), (images.wizard_hat, (128, 128)),
        (images.leather, (64, 64)), (images.sword_hilt, (64, 64)),
    ]
    PLAIN = [(images.clash_flare, "RGB", (128, 128)), (images.hot_steel, "RGB", (64, 64)),
             (images.steel, "RGB", (128, 128)),
             (images.flame_sprite, "RGBA", (64, 64)), (images.grate, "RGBA", (128, 128)),
             (images.cursor, "RGBA", (64, 64)), (images.gradient, "RGBA", (64, 16)),
             (images.crosshair, "RGBA", (32, 32)), (images.hud_bar, "RGBA", (128, 16)),
             (images.checker, "RGB", (64, 64)), (images.icon, "RGBA", (64, 64))]

    def test_seeded_textures(self):
        for make, size in self.OPAQUE:
            image = make()
            name = make.__name__
            self.assertEqual((image.mode, image.size), ("RGB", size), name)
            # the renderer refuses textures whose sides are not powers of two
            self.assertTrue(power_of_two(image.width) and power_of_two(image.height), name)
            self.assertEqual(image.tobytes(), make().tobytes(), name + " is not the same twice")
            self.assertNotEqual(image.tobytes(), make(seed=99).tobytes(), name + " ignores its seed")
            self.assertGreater(len(image.getcolors(maxcolors=1 << 24)), 1, name + " is one flat colour")

    def test_plain_textures(self):
        for make, mode, size in self.PLAIN:
            image = make()
            name = make.__name__
            self.assertEqual((image.mode, image.size), (mode, size), name)
            self.assertTrue(power_of_two(image.width) and power_of_two(image.height), name)
            self.assertEqual(image.tobytes(), make().tobytes(), name)

    def test_sizes_follow_the_argument(self):
        self.assertEqual(images.stone_blocks(size=128, rows=2).size, (128, 128))
        self.assertEqual(images.patchwork(size=128, cells=4).size, (128, 128))
        self.assertEqual(images.hud_bar(16, 16).size, (16, 16))
        self.assertEqual(images.menu_background(512, 256).size, (512, 256))

    def test_robe_is_a_coat_of_many_colours(self):
        image = images.patchwork()
        hues = set()
        for cy in range(8):
            for cx in range(8):
                r, g, b = image.getpixel((cx * 32 + 5, cy * 32 + 5))      # inside the patch, clear of its star
                h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
                self.assertGreater(s, 0.7)
                self.assertGreater(v, 0.7)
                hues.add(round(h * 12) % 12)
        self.assertEqual(len(hues), 12)                                  # all round the colour wheel
        # neighbouring patches differ
        self.assertNotEqual(image.getpixel((5, 5)), image.getpixel((37, 5)))
        # some patches carry a pale star in the middle
        self.assertEqual(image.getpixel((16, 16)), (255, 250, 180))
        self.assertNotEqual(image.getpixel((48, 16)), (255, 250, 180))

    def test_stone_blocks_use_their_colours(self):
        image = images.stone_blocks(base=(120, 104, 84), mortar=(52, 44, 36), rows=8, seed=21)
        self.assertEqual(image.getpixel((100, 1)), (52, 44, 36))         # a mortar line along the top of each row
        self.assertEqual(image.getpixel((100, 33)), (52, 44, 36))
        r, g, b = mean(image)
        self.assertTrue(r > g > b, (r, g, b))                            # a warm stone

    def test_sky_is_lighter_towards_the_horizon(self):
        image = images.sky()
        top = mean(image.crop((0, 0, 256, 32)))
        bottom = mean(image.crop((0, 224, 256, 256)))
        self.assertGreater(sum(bottom), sum(top) + 60)

    def test_checker(self):
        image = images.checker(64, (1, 2, 3), (9, 8, 7))
        self.assertEqual(sorted(image.getcolors()), [(2048, (1, 2, 3)), (2048, (9, 8, 7))])
        self.assertEqual([image.getpixel(p) for p in ((0, 0), (63, 0), (0, 63), (63, 63))],
                         [(9, 8, 7), (1, 2, 3), (1, 2, 3), (9, 8, 7)])

    def test_hud_bar(self):
        image = images.hud_bar(32, 8, (10, 200, 30))
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255, 255))
        self.assertEqual(image.getpixel((31, 7)), (255, 255, 255, 255))
        self.assertEqual(image.getpixel((5, 3)), (10, 200, 30, 255))


class Transparency(unittest.TestCase):
    def test_grate_is_cut_out_cleanly(self):
        """Alpha-tested: a texel is there or it is not."""
        image = images.grate()
        alpha = image.getchannel("A")
        self.assertEqual(sorted(a for _count, a in alpha.getcolors()), [0, 255])
        self.assertEqual(image.getpixel((16, 16))[3], 0)       # a hole
        self.assertEqual(image.getpixel((32, 16))[3], 255)     # a bar
        self.assertEqual(image.getpixel((16, 64))[3], 255)
        # it tiles: bars lie on the edges on all sides
        self.assertEqual({image.getpixel((0, y))[3] for y in range(128)}, {255})
        self.assertEqual({image.getpixel((127, y))[3] for y in range(128)}, {255})

    def test_flame_sprite_fades_out_from_the_middle(self):
        image = images.flame_sprite()
        self.assertGreater(image.getpixel((32, 32))[3], 240)
        for corner in ((0, 0), (63, 0), (0, 63), (63, 63)):
            self.assertEqual(image.getpixel(corner)[3], 0)
        row = [image.getpixel((x, 32))[3] for x in range(32)]
        self.assertEqual(row, sorted(row))
        r, g, b, _a = image.getpixel((32, 32))
        self.assertTrue(r >= g > b, (r, g, b))                 # fire, not smoke

    def test_clash_flare_is_black_at_the_rim(self):
        """Drawn additively over the screen: anything but black at the edge
        would show as a square."""
        image = images.clash_flare()
        for x in range(128):
            for point in ((x, 0), (x, 127), (0, x), (127, x)):
                self.assertEqual(image.getpixel(point), (0, 0, 0))
        self.assertGreater(min(image.getpixel((64, 64))), 150)

    def test_cursor_points_at_its_top_left(self):
        image = images.cursor()
        self.assertEqual(image.getpixel((3, 3))[3], 255)
        self.assertEqual(image.getpixel((5, 20)), (255, 220, 90, 255))
        self.assertEqual(image.getpixel((60, 60))[3], 0)
        self.assertEqual(image.getpixel((60, 4))[3], 0)
        self.assertEqual(images.cursor(32).getpixel((2, 10)), (255, 220, 90, 255))

    def test_gradient_fades_left_to_right(self):
        image = images.gradient()
        row = [image.getpixel((x, 5)) for x in range(64)]
        self.assertEqual({p[:3] for p in row}, {(255, 255, 255)})
        self.assertEqual(row[0][3], 255)
        self.assertLess(row[63][3], 8)
        self.assertEqual([p[3] for p in row], sorted((p[3] for p in row), reverse=True))

    def test_crosshair(self):
        image = images.crosshair()
        self.assertEqual(image.getpixel((16, 16)), (255, 255, 255, 255))
        self.assertEqual(image.getpixel((0, 0))[3], 0)
        self.assertEqual(image.getpixel((16, 13))[3], 0)       # open between the dot and the ring
        self.assertEqual(image.getpixel((16, 10)), (255, 255, 255, 220))

    def test_icon_takes_its_colour(self):
        lit = images.icon()
        dull = images.icon(colour=(110, 110, 110))
        self.assertEqual(lit.getpixel((40, 24)), (255, 150, 40, 255))      # on the blade
        self.assertEqual(dull.getpixel((40, 24)), (110, 110, 110, 255))
        self.assertEqual(lit.getpixel((60, 60))[3], 0)
        # the grip is the same on both
        self.assertEqual(lit.getpixel((12, 52)), dull.getpixel((12, 52)))

    def test_steel_shines_down_the_middle(self):
        image = images.steel()
        row = [image.getpixel((x, 7)) for x in range(128)]
        self.assertEqual(row, [image.getpixel((x, 100)) for x in range(128)])
        brightness = [p[0] for p in row]
        self.assertEqual(brightness.index(max(brightness)), 64)
        self.assertGreater(max(brightness), brightness[0] + 60)
        self.assertTrue(all(p[2] >= p[0] == p[1] for p in row))            # a cold tint

    def test_hot_steel_glows_from_the_edges(self):
        image = images.hot_steel()
        self.assertEqual({p[0] for p in pixels(image)}, {255})
        edge, middle = image.getpixel((0, 10)), image.getpixel((32, 10))
        self.assertGreater(middle[2], edge[2] + 80)            # white hot in the middle, orange at the edge
        self.assertEqual(image.getpixel((5, 0)), image.getpixel((5, 63)))


if __name__ == "__main__":
    unittest.main()
