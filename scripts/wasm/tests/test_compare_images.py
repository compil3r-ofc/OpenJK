"""Tests of the screenshot comparison (scripts/wasm/compare-images.py).

    python3 -m unittest discover -s scripts/wasm/tests
"""
import contextlib
import importlib.util
import io
import os
import random
import subprocess
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "compare-images.py")
spec = importlib.util.spec_from_file_location("compare_images", SCRIPT)
compare_images = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare_images)


def scene(width=400, height=300):
    """Something like a frame of the game: a floor, a wall, a figure."""
    image = Image.new("RGB", (width, height), (40, 44, 70))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, height * 2 // 3, width, height], fill=(90, 80, 70))
    draw.rectangle([width // 2 - 30, height // 3, width // 2 + 30, height * 2 // 3], fill=(200, 60, 160))
    draw.ellipse([width // 2 - 20, height // 3 - 40, width // 2 + 20, height // 3], fill=(230, 190, 160))
    return image


class Compare(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def save(self, name, image):
        path = os.path.join(self.directory.name, name)
        image.save(path)
        return path

    def run_main(self, *arguments):
        printed = io.StringIO()
        argv = sys.argv
        sys.argv = ["compare-images.py", *arguments]
        try:
            with contextlib.redirect_stdout(printed):
                status = compare_images.main()
        finally:
            sys.argv = argv
        return status, printed.getvalue()

    def test_same_picture_passes(self):
        reference = self.save("a.png", scene())
        candidate = self.save("b.png", scene())
        status, printed = self.run_main(reference, candidate)
        self.assertEqual(status, 0)
        self.assertTrue(printed.startswith("PASS  mean difference 0.00 (limit 6.0), worst cell 0 (limit 60.0)"), printed)
        self.assertIn("%s vs %s" % (candidate, reference), printed)

    def test_different_sizes_fail(self):
        status, printed = self.run_main(self.save("a.png", scene(400, 300)), self.save("b.png", scene(800, 600)))
        self.assertEqual(status, 1)
        self.assertEqual(printed, "FAIL  sizes differ: (400, 300) vs (800, 600)\n")

    def test_differences_of_filtering_do_not_count(self):
        """Two GL implementations do not agree pixel for pixel on a textured surface."""
        random.seed(7)
        noisy = scene()
        pixels = noisy.load()
        for y in range(noisy.height):
            for x in range(noisy.width):
                pixels[x, y] = tuple(max(0, min(255, c + random.randint(-12, 12))) for c in pixels[x, y])
        status, _printed = self.run_main(self.save("a.png", scene()), self.save("b.png", noisy))
        self.assertEqual(status, 0)

        # a fine pattern drawn one pixel off: every pixel differs, the picture does not
        def stripes(offset):
            image = Image.new("RGB", (400, 300))
            draw = ImageDraw.Draw(image)
            for x in range(0, 400, 2):
                draw.line([(x + offset, 0), (x + offset, 300)], fill=(255, 255, 255))
            return image

        status, printed = self.run_main(self.save("c.png", stripes(0)), self.save("d.png", stripes(1)))
        self.assertEqual(status, 0, printed)

    def test_a_blank_frame_fails(self):
        status, printed = self.run_main(self.save("a.png", scene()), self.save("b.png", Image.new("RGB", (400, 300))))
        self.assertEqual(status, 1)
        self.assertTrue(printed.startswith("FAIL  mean difference"), printed)

    def test_a_missing_element_fails_though_the_mean_is_small(self):
        without = scene()
        ImageDraw.Draw(without).rectangle([170, 100, 230, 200], fill=(40, 44, 70))     # no figure
        status, printed = self.run_main(self.save("a.png", scene()), self.save("b.png", without))
        self.assertEqual(status, 1)
        mean = float(printed.split("mean difference ")[1].split()[0])
        worst = int(printed.split("worst cell ")[1].split()[0])
        self.assertLess(mean, 6.0)
        self.assertGreater(worst, 60)

    def test_wrong_colours_fail_though_no_cell_is_far_off(self):
        tinted = Image.eval(scene(), lambda value: min(255, value + 12))
        status, printed = self.run_main(self.save("a.png", scene()), self.save("b.png", tinted))
        self.assertEqual(status, 1)
        self.assertIn("mean difference 12.00", printed)
        self.assertIn("worst cell 12 ", printed)

    def test_limits_can_be_set(self):
        tinted = Image.eval(scene(), lambda value: min(255, value + 12))
        reference, candidate = self.save("a.png", scene()), self.save("b.png", tinted)
        self.assertEqual(self.run_main(reference, candidate, "--max-mean", "12.5")[0], 0)
        self.assertEqual(self.run_main(reference, candidate, "--max-mean", "12.5", "--max-cell", "11")[0], 1)
        printed = self.run_main(reference, candidate, "--max-mean", "20", "--max-cell", "30")[1]
        self.assertIn("(limit 20.0)", printed)
        self.assertIn("(limit 30.0)", printed)

    def test_a_finer_grid_sees_smaller_things(self):
        dotted = scene()
        ImageDraw.Draw(dotted).rectangle([100, 50, 103, 53], fill=(255, 255, 255))     # 4 by 4 pixels
        reference, candidate = self.save("a.png", scene()), self.save("b.png", dotted)
        self.assertEqual(self.run_main(reference, candidate)[0], 0)                    # lost in a 10 pixel cell
        self.assertEqual(self.run_main(reference, candidate, "--grid", "200")[0], 1)

    def test_other_pixel_formats_are_compared_as_colours(self):
        reference = self.save("a.png", scene())
        with_alpha = scene().convert("RGBA")
        with_alpha.putalpha(10)                                                        # what a canvas capture has
        self.assertEqual(self.run_main(reference, self.save("b.png", with_alpha))[0], 0)
        self.assertEqual(self.run_main(reference, self.save("c.png", scene().convert("P", palette=Image.ADAPTIVE)))[0], 0)

    def test_a_very_wide_picture_still_has_a_grid(self):
        wide = Image.new("RGB", (800, 4), (10, 20, 30))
        status, _printed = self.run_main(self.save("a.png", wide), self.save("b.png", wide))
        self.assertEqual(status, 0)

    def test_exit_status_as_a_program(self):
        reference = self.save("a.png", scene())
        blank = self.save("b.png", Image.new("RGB", (400, 300)))
        same = subprocess.run([sys.executable, SCRIPT, reference, reference], capture_output=True, text=True)
        different = subprocess.run([sys.executable, SCRIPT, reference, blank], capture_output=True, text=True)
        self.assertEqual((same.returncode, different.returncode), (0, 1))
        self.assertTrue(same.stdout.startswith("PASS"))
        self.assertTrue(different.stdout.startswith("FAIL"))


if __name__ == "__main__":
    unittest.main()
