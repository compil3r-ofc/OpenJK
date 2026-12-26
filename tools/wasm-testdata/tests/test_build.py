"""Tests of the pack builder (build.py) and of the pack it builds: that
everything the engine and the pack's own files ask for is in it."""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
import wave
import zipfile

from PIL import Image

import build
from ttd import characters, fonts

from .g2reader import Gla, Glm

IMAGE_TYPES = (".jpg", ".png", ".tga")
TEXT_TYPES = (".cfg", ".txt", ".menu", ".dat", ".npc", ".sab", ".efx", ".shader", ".skin", ".str")


def run_build(out):
    """build.py as run from the command line; returns what it printed."""
    printed = io.StringIO()
    argv = sys.argv
    sys.argv = ["build.py", "--out", out]
    try:
        with contextlib.redirect_stdout(printed):
            build.main()
    finally:
        sys.argv = argv
    return printed.getvalue()


class PackContainer(unittest.TestCase):
    def test_add(self):
        pack = build.Pack()
        pack.add("a/text.cfg", "caf\u00e9\n")
        pack.add("a/bytes.bin", b"\x00\x01")
        self.assertEqual(pack.files, {"a/text.cfg": "caf\u00e9\n".encode("utf-8"), "a/bytes.bin": b"\x00\x01"})
        with self.assertRaisesRegex(AssertionError, "duplicate a/text.cfg"):
            pack.add("a/text.cfg", "again")

    def test_images_are_stored_in_the_format_of_their_name(self):
        pack = build.Pack()
        image = Image.new("RGBA", (4, 2), (10, 200, 30, 128))
        pack.add_image("x/a.png", image)
        pack.add_image("x/a.tga", image)
        pack.add_image("x/a.jpg", image)
        formats = {name: Image.open(io.BytesIO(data)) for name, data in pack.files.items()}
        self.assertEqual({name: im.format for name, im in formats.items()},
                         {"x/a.png": "PNG", "x/a.tga": "TGA", "x/a.jpg": "JPEG"})
        self.assertEqual(formats["x/a.png"].convert("RGBA").getpixel((0, 0)), (10, 200, 30, 128))
        self.assertEqual(formats["x/a.tga"].convert("RGBA").getpixel((3, 1)), (10, 200, 30, 128))   # alpha kept
        self.assertEqual(formats["x/a.jpg"].mode, "RGB")                                           # no alpha in a JPEG
        r, g, b = formats["x/a.jpg"].getpixel((0, 0))
        self.assertTrue(abs(r - 10) < 12 and abs(g - 200) < 12 and abs(b - 30) < 12, (r, g, b))

    def test_static_files(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "maps"))
            os.makedirs(os.path.join(root, "ui", "deep"))
            for name, data in (("default.cfg", b"cfg"), ("maps/level.bsp", b"bsp"), ("maps/level.map", b"source"),
                               (".hidden", b"x"), ("ui/deep/.DS_Store", b"x"), ("ui/deep/a.menu", b"menu")):
                with open(os.path.join(root, name), "wb") as f:
                    f.write(data)
            pack = build.Pack()
            pack.add_static(root)
        # map sources and hidden files stay behind; paths use "/"
        self.assertEqual(pack.files, {"default.cfg": b"cfg", "maps/level.bsp": b"bsp", "ui/deep/a.menu": b"menu"})

    def test_write(self):
        pack = build.Pack()
        pack.add("z/last.txt", "z")
        pack.add("a/first.txt", "a" * 5000)
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            first = pack.write(one)
            second = pack.write(two)
            self.assertEqual(first, os.path.join(one, "assets_wasmtest.pk3"))
            with open(os.path.join(one, "base", "a", "first.txt"), "rb") as f:
                self.assertEqual(f.read(), b"a" * 5000)
            with zipfile.ZipFile(first) as z:
                self.assertEqual(z.namelist(), ["a/first.txt", "z/last.txt"])        # in order of name
                self.assertEqual(z.read("z/last.txt"), b"z")
                for info in z.infolist():
                    self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
                    self.assertEqual(info.date_time, (2026, 1, 1, 0, 0, 0))          # no time of building in it
                self.assertLess(z.getinfo("a/first.txt").compress_size, 100)
            with open(first, "rb") as a, open(second, "rb") as b:
                self.assertEqual(a.read(), b.read())


class WholePack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.out = cls.directory.name
        cls.printed = run_build(cls.out)
        cls.pk3 = os.path.join(cls.out, "assets_wasmtest.pk3")
        with zipfile.ZipFile(cls.pk3) as z:
            cls.files = {name: z.read(name) for name in z.namelist()}
        cls.lower = {name.lower() for name in cls.files}
        shader_text = "".join(cls.text(name) for name in cls.files if name.endswith(".shader"))
        cls.shaders = {name.lower() for name in re.findall(r"^([^\s{}/][^\s{}]*)\s*\n\{", shader_text, re.M)}

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    @classmethod
    def text(cls, name):
        """A text file of the pack without its comments."""
        return re.sub(r"//[^\n]*", "", cls.files[name].decode("utf-8"))

    def has_file(self, path):
        return path.lower() in self.lower

    def has_image(self, path):
        """Images are asked for with or without an extension, and any of the three types will do."""
        stem = os.path.splitext(path)[0].lower() if path.lower().endswith(IMAGE_TYPES) else path.lower()
        return any(stem + extension in self.lower for extension in IMAGE_TYPES)

    def resolves(self, path):
        path = path.rstrip("/")
        return (self.has_file(path) or self.has_image(path) or path.lower() in self.shaders
                or any(name.startswith(path.lower() + "/") for name in self.lower))

    # ---- the build itself

    def test_reports_what_it_wrote(self):
        match = re.fullmatch(r"wrote (\d+) files, (.+) \((\d+) KiB\)\n", self.printed)
        self.assertTrue(match, self.printed)
        self.assertEqual(int(match.group(1)), len(self.files))
        self.assertEqual(match.group(2), self.pk3)
        self.assertEqual(int(match.group(3)), os.path.getsize(self.pk3) // 1024)

    def test_loose_files_are_the_same_as_the_archive(self):
        loose = {}
        base = os.path.join(self.out, "base")
        for directory, _dirs, names in os.walk(base):
            for name in names:
                path = os.path.join(directory, name)
                with open(path, "rb") as f:
                    loose[os.path.relpath(path, base).replace(os.sep, "/")] = f.read()
        self.assertEqual(loose, self.files)

    def test_building_again_gives_the_same_bytes(self):
        with tempfile.TemporaryDirectory() as again:
            run_build(again)
            with open(os.path.join(again, "assets_wasmtest.pk3"), "rb") as a, open(self.pk3, "rb") as b:
                self.assertEqual(a.read(), b.read())

    def test_as_a_program(self):
        """How build.sh runs it; from another directory, as it does."""
        with tempfile.TemporaryDirectory() as again:
            result = subprocess.run([sys.executable, os.path.join(build.HERE, "build.py"), "--out", again],
                                    cwd=again, capture_output=True, text=True)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertTrue(result.stdout.startswith("wrote %d files, " % len(self.files)), result.stdout)
            with open(os.path.join(again, "assets_wasmtest.pk3"), "rb") as a, open(self.pk3, "rb") as b:
                self.assertEqual(a.read(), b.read())
        without = subprocess.run([sys.executable, os.path.join(build.HERE, "build.py")], capture_output=True, text=True)
        self.assertEqual(without.returncode, 2)                    # --out has to be given
        self.assertIn("--out", without.stderr)

    def test_holds_no_sources_or_strays(self):
        for name in self.files:
            self.assertFalse(name.endswith((".map", ".py", ".pyc", ".sh")), name)
            self.assertFalse(os.path.basename(name).startswith("."), name)
            self.assertNotIn("\\", name)
            self.assertEqual(name, name.lstrip("/"))
        # no two names that differ only in case: the engine does not tell them apart
        self.assertEqual(len(self.lower), len(self.files))

    # ---- what the engine cannot start or load a level without

    def test_has_what_the_engine_insists_on(self):
        needed = [
            "default.cfg",                                      # "Couldn't load default.cfg"
            "ui/menus.txt", "ui/ingame.txt", "ui/jahud.txt",    # the menus and the HUD
            "ext_data/weapons.dat", "ext_data/items.dat",
            "gfx/2d/charsgrid_med.png",                         # console characters
            "maps/wasm_test.bsp",
            characters.RIG_NAME + ".gla", characters.RIG_DIR + "/animation.cfg",
            characters.WIZARD_DIR + "/model.glm", characters.WIZARD_DIR + "/model_default.skin",
            characters.SKELETON_DIR + "/model.glm", characters.SKELETON_DIR + "/model_default.skin",
            "scripts/wasmtest/skeleton.IBI",
        ]
        for name in fonts.ENGINE_FONTS:
            needed += ["fonts/%s.fontdat" % name, "fonts/%s.png" % name]
        for path in needed:
            self.assertIn(path, self.files)

    def test_images_load_and_have_sizes_the_renderer_takes(self):
        images = [name for name in self.files if name.endswith(IMAGE_TYPES)]
        self.assertGreater(len(images), 50)
        for name in images:
            image = Image.open(io.BytesIO(self.files[name]))
            image.load()
            for side in image.size:
                # R_CreateImage stops the game on any other size
                self.assertTrue(side > 0 and side & (side - 1) == 0, "%s is %dx%d" % ((name,) + image.size))
            self.assertLessEqual(max(image.size), 1024, name)

    def test_sounds_are_in_the_mixers_format(self):
        sounds = [name for name in self.files if name.endswith(".wav")]
        self.assertGreater(len(sounds), 15)
        for name in sounds:
            with wave.open(io.BytesIO(self.files[name])) as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 22050), name)
                self.assertGreater(w.getnframes(), 0, name)

    def test_fonts_fit_their_pictures(self):
        for name in fonts.ENGINE_FONTS:
            self.assertEqual(len(self.files["fonts/%s.fontdat" % name]), 256 * 28 + 12)
            atlas = Image.open(io.BytesIO(self.files["fonts/%s.png" % name]))
            self.assertEqual((atlas.mode, atlas.size), ("RGBA", (512, 512)))

    # ---- that the pack's files find each other

    def test_everything_referred_to_is_there(self):
        tops = "gfx|sound|menu|models|fonts|textures|ui|effects|scripts|maps|ext_data|strings"
        reference = re.compile(r'(?<![\w/.])((?:%s)/[A-Za-z0-9_/.\-]+)' % tops)
        checked = 0
        for name in sorted(self.files):
            if not name.endswith(TEXT_TYPES):
                continue
            for path in reference.findall(self.text(name)):
                checked += 1
                self.assertTrue(self.resolves(path), "%s refers to %s, which is not in the pack" % (name, path))
        self.assertGreater(checked, 100)

    def test_menus_named_in_the_lists_are_there(self):
        for listing in ("ui/menus.txt", "ui/ingame.txt", "ui/jahud.txt"):
            menus = re.findall(r'"(ui/[^"]+)"', self.text(listing))
            self.assertTrue(menus, listing)
            for menu in menus:
                self.assertIn(menu, self.files)
                body = self.text(menu)
                self.assertEqual(body.count("{"), body.count("}"), menu)
                self.assertIn("menuDef", body)

    def test_shader_files_are_listed_and_balanced(self):
        listed = self.text("shaders/shaderlist.txt").split()
        self.assertEqual(sorted("shaders/%s.shader" % name for name in listed),
                         sorted(name for name in self.files if name.endswith(".shader")))
        for name in self.files:
            if name.endswith(".shader"):
                body = self.text(name)
                self.assertEqual(body.count("{"), body.count("}"), name)
        # the shaders the level's surfaces and the characters need
        for shader in ("textures/wasmtest/sky", "textures/wasmtest/water", "textures/wasmtest/grate",
                       "models/players/wtwizard/robe", "gfx/effects/saberflare"):
            self.assertIn(shader, self.shaders)

    def test_models_have_their_skeletons_skins_and_textures(self):
        models = [name for name in self.files if name.endswith(".glm")]
        self.assertEqual(len(models), 4)
        for name in models:
            glm = Glm(self.files[name])
            self.assertEqual(glm.name, name)
            self.assertIn(glm.anim_name + ".gla", self.files, name)
            gla = Gla(self.files[glm.anim_name + ".gla"])
            self.assertEqual(gla.name, glm.anim_name)
            self.assertEqual(glm.num_bones, gla.num_bones, name)
            for entry in glm.hierarchy:
                self.assertTrue(self.resolves(entry["shader"]), "%s: %s" % (name, entry["shader"]))
            for surface in glm.lods[0]:
                self.assertTrue(all(ref < gla.num_bones for ref in surface["refs"]))
        for name in (characters.WIZARD_DIR, characters.SKELETON_DIR):
            glm = Glm(self.files[name + "/model.glm"])
            skin = dict(line.split(",") for line in self.text(name + "/model_default.skin").split())
            self.assertEqual(skin, {entry["name"]: entry["shader"] for entry in glm.hierarchy})

    def test_animation_file_fits_the_skeleton(self):
        gla = Gla(self.files[characters.RIG_NAME + ".gla"])
        rows = [line.split("\t") for line in self.text(characters.RIG_DIR + "/animation.cfg").split("\n") if line.strip()]
        self.assertGreater(len(rows), 1500)
        used = set()
        for name, first, count, loop, fps in rows:
            first, count = int(first), int(count)
            self.assertLessEqual(first + count, gla.num_frames, name)
            used.update(range(first, first + count))
            self.assertIn(int(loop), (0, -1))
            self.assertGreater(int(fps), 0)
        self.assertEqual(used, set(range(gla.num_frames)))        # and no frame is there for nothing
        self.assertLess(len(self.files[characters.RIG_DIR + "/animation.cfg"]), 80000)
        for bone in ("model_root", "pelvis", "cranium", "*r_hand", "*head_eyes"):
            self.assertIn(bone, [b["name"] for b in gla.bones])

    def test_characters_and_their_swords_are_defined(self):
        config = self.text("default.cfg")
        npcs = self.text("ext_data/npcs/wasmtest.npc")
        sabers = self.text("ext_data/sabers/wasmtest.sab")
        defined = dict(re.findall(r"^(\w+)\s*\n\{(.*?)^\}", sabers, re.M | re.S))

        def setting(text, key):
            return re.search(r"\b%s\s+\"?([\w./]+)\"?" % key, text).group(1)

        player_model = setting(config, "g_char_model")
        self.assertEqual("models/players/" + player_model, characters.WIZARD_DIR)
        self.assertIn(setting(config, "g_saber"), defined)
        enemy_model = setting(npcs, "playerModel")
        self.assertEqual("models/players/" + enemy_model, characters.SKELETON_DIR)
        self.assertIn(setting(npcs, "saber"), defined)
        self.assertEqual(setting(npcs, "weapon"), "WP_SABER")
        self.assertEqual((setting(npcs, "playerTeam"), setting(npcs, "enemyTeam")), ("TEAM_ENEMY", "TEAM_PLAYER"))

        for name, body in defined.items():
            # a sword, not a light sabre: no glowing blade is drawn over the model
            self.assertEqual(setting(body, "noBlade"), "1", name)
            model = setting(body, "saberModel")
            glm = Glm(self.files[model])
            gla = Gla(self.files[glm.anim_name + ".gla"])
            bolt = gla.bones[gla.bone_index("*blade1")]["base"]
            tip = max(v["position"][2] for surface in glm.lods[0] for v in surface["verts"])
            # the game's idea of the blade's length is the model's
            self.assertAlmostEqual(tip - bolt[2][3], float(setting(body, "saberLength")), places=4, msg=name)
        self.assertEqual(len(defined), 2)
        flame = defined[setting(config, "g_saber")]
        self.assertTrue(self.has_file("effects/" + setting(flame, "bladeEffect") + ".efx"))
        self.assertNotIn("bladeEffect", defined[setting(npcs, "saber")])     # plain steel does not burn

    def test_spawn_script_is_where_the_level_looks_for_it(self):
        with open(os.path.join(os.path.dirname(build.HERE + "/"), "static", "maps", "wasm_test.map"), encoding="utf-8") as f:
            script = re.search(r'"spawnscript" "([^"]+)"', f.read()).group(1)
        # the game asks for this very name; loose files are found by exact case
        self.assertIn("scripts/%s.IBI" % script, self.files)
        self.assertEqual(self.files["scripts/%s.IBI" % script][:4], b"IBI\0")


if __name__ == "__main__":
    unittest.main()
