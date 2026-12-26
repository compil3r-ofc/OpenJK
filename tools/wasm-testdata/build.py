#!/usr/bin/env python3
"""Builds the OpenJK WebAssembly stand-in test pack.

Everything in the pack is original: procedural textures, synthesised sounds,
generated fonts, generated Ghoul2 characters and a small hand-written map.
It exists so the SP engine can be exercised (and demoed) without the retail
Jedi Academy assets.

Usage:
    build.py --out DIR            # writes DIR/base/... and DIR/assets_wasmtest.pk3
"""
import argparse
import io
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ttd import characters, fonts, icarus, images, sounds  # noqa: E402


class Pack:
    def __init__(self):
        self.files = {}

    def add(self, path, data):
        if isinstance(data, str):
            data = data.encode("utf-8")
        assert path not in self.files, "duplicate " + path
        self.files[path] = data

    def add_image(self, path, img):
        buf = io.BytesIO()
        if path.endswith(".jpg"):
            img.convert("RGB").save(buf, "JPEG", quality=90)
        elif path.endswith(".tga"):
            img.save(buf, "TGA")
        else:
            img.save(buf, "PNG")
        self.add(path, buf.getvalue())

    def add_static(self, root):
        for dirpath, _dirs, names in os.walk(root):
            for name in sorted(names):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if rel.endswith(".map") or name.startswith("."):
                    continue  # map sources are compiled, not shipped
                with open(full, "rb") as f:
                    self.add(rel, f.read())

    def write(self, out_dir):
        base = os.path.join(out_dir, "base")
        for path, data in self.files.items():
            full = os.path.join(base, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(data)
        pk3 = os.path.join(out_dir, "assets_wasmtest.pk3")
        with zipfile.ZipFile(pk3, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for path in sorted(self.files):
                info = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, self.files[path])
        return pk3


def build_ui(pack):
    for name, (face, size) in fonts.ENGINE_FONTS.items():
        dat, atlas = fonts.make_font(face, size)
        pack.add("fonts/%s.fontdat" % name, dat)
        pack.add_image("fonts/%s.png" % name, atlas)
    pack.add_image("gfx/2d/charsgrid_med.png", fonts.make_console_charset())
    pack.add_image("gfx/wasmtest/console_bg.png", images.console_background())
    pack.add_image("gfx/wasmtest/menu_bg.jpg", images.menu_background())
    pack.add_image("gfx/wasmtest/cursor.png", images.cursor())
    pack.add_image("gfx/wasmtest/gradient.png", images.gradient())
    for c in "abcdefghi":
        pack.add_image("gfx/2d/crosshair%s.png" % c, images.crosshair())
    # generic widgets the UI code registers by fixed path
    pack.add_image("menu/new/crosshairb.png", images.crosshair())
    pack.add_image("menu/art/unknownmap.png", images.checker(64, (60, 40, 110), (30, 20, 60)))
    pack.add_image("menu/new/slider.png", images.hud_bar(128, 16, (60, 50, 110)))
    pack.add_image("menu/new/sliderthumb.png", images.hud_bar(16, 16, (240, 200, 90)))
    for n in ("scrollbar", "scrollbar_arrow_dwn_a", "scrollbar_arrow_up_a",
              "scrollbar_arrow_left", "scrollbar_arrow_right", "scrollbar_thumb"):
        pack.add_image("gfx/menus/%s.tga" % n, images.hud_bar(16, 16, (90, 80, 150)))

    pack.add("sound/null.wav", sounds.silence())
    pack.add("sound/wasmtest/ui_focus.wav", sounds.blip(880, 0.04, 0.25))
    pack.add("sound/wasmtest/ui_enter.wav", sounds.sweep(440, 880, 0.12, 0.4))
    pack.add("sound/wasmtest/ui_exit.wav", sounds.sweep(660, 330, 0.12, 0.4))
    pack.add("sound/wasmtest/ui_buzz.wav", sounds.blip(110, 0.15, 0.4))


def build_level(pack):
    """Textures for maps/wasm_test (the compiled .bsp itself is in static/)."""
    t = "textures/wasmtest/"
    pack.add_image(t + "stone.jpg", images.stone_blocks())
    pack.add_image(t + "floor.jpg", images.flagstones())
    pack.add_image(t + "wood.jpg", images.wood_planks())
    pack.add_image(t + "pillar.jpg", images.stone_blocks(seed=21, base=(120, 104, 84), mortar=(52, 44, 36), rows=8))
    pack.add_image(t + "arch.jpg", images.patchwork(size=128, seed=14, cells=4))
    pack.add_image(t + "sky.jpg", images.sky())
    pack.add_image(t + "clouds.jpg", images.tint(images.noise(256, 31, 0, 255, blur=6.0), (0, 0, 0), (70, 60, 110)))
    pack.add_image(t + "water.jpg", images.water())
    pack.add_image(t + "grate.tga", images.grate())  # TGA: q3map2 reads its alpha for shadows
    pack.add_image(t + "rune.jpg", images.rune_scroll())
    pack.add_image(t + "fog.jpg", images.solid(32, (150, 170, 210)))
    # editor images for q3map2's tool shaders
    for name, colour in (("caulk", (255, 0, 255)), ("nodraw", (255, 160, 0)), ("clip", (200, 40, 40)),
                         ("trigger", (240, 220, 40))):
        pack.add_image("textures/system/%s.jpg" % name, images.checker(32, colour, (20, 20, 20)))


def build_characters(pack):
    """The shared humanoid rig, the wizard with his flame sword and the
    skeleton with its steel one."""
    rig = characters.build_rig()
    clips = characters.Clips(rig)
    clips.build_basic()
    anims = characters.read_anim_names(os.path.join(HERE, "..", "..", "code", "game", "anims.h"))
    pack.add(characters.RIG_DIR + "/animation.cfg", characters.animation_cfg(clips, anims))
    pack.add(characters.RIG_NAME + ".gla", rig.write())

    wizard = characters.build_wizard(rig)
    d = characters.WIZARD_DIR
    pack.add(d + "/model.glm", wizard.write())
    pack.add(d + "/model_default.skin", wizard.skin())
    pack.add_image(d + "/robe.jpg", images.patchwork())
    pack.add_image(d + "/skin.jpg", images.skin())
    pack.add_image(d + "/beard.jpg", images.beard())
    pack.add_image(d + "/hat.jpg", images.wizard_hat())
    pack.add_image(d + "/shoe.jpg", images.leather())
    pack.add_image(d + "/eye.jpg", images.solid(16, (24, 20, 30), grain=2))

    d = characters.SKELETON_DIR
    skeleton = characters.build_skeleton(rig)
    pack.add(d + "/model.glm", skeleton.write())
    pack.add(d + "/model_default.skin", skeleton.skin())
    pack.add_image(d + "/bone.jpg", images.bone())
    pack.add_image(d + "/dark.jpg", images.solid(16, (14, 10, 12), grain=2))

    d = "models/weapons2/wtsteel"
    sword_rig, sword = characters.build_sword(d, blade_length=31.0, blade_width=1.1)
    pack.add(d + "/saber_w.gla", sword_rig.write())
    pack.add(d + "/saber_w.glm", sword.write())
    pack.add_image(d + "/hilt.jpg", images.sword_hilt(seed=23))
    pack.add_image(d + "/blade.jpg", images.steel())

    d = "models/weapons2/wtflame"
    sword_rig, sword = characters.build_sword(d)
    pack.add(d + "/saber_w.gla", sword_rig.write())
    pack.add(d + "/saber_w.glm", sword.write())
    pack.add_image(d + "/hilt.jpg", images.sword_hilt())
    pack.add_image(d + "/blade.jpg", images.hot_steel())
    pack.add_image("gfx/wasmtest/icon_sword.png", images.icon())
    pack.add_image("gfx/wasmtest/icon_sword_na.png", images.icon(colour=(110, 110, 110)))
    pack.add_image("gfx/wasmtest/flame.png", images.flame_sprite())
    pack.add_image("gfx/wasmtest/flare.jpg", images.clash_flare())

    pack.add("sound/wasmtest/sword_on.wav", sounds.sweep(180, 520, 0.35, 0.5))
    pack.add("sound/wasmtest/sword_off.wav", sounds.sweep(520, 160, 0.35, 0.5))
    pack.add("sound/wasmtest/sword_loop.wav", sounds.flame_loop())
    for i in (1, 2, 3):
        pack.add("sound/wasmtest/swing%d.wav" % i, sounds.whoosh(0.28 + 0.04 * i, seed=i))
        pack.add("sound/wasmtest/clash%d.wav" % i, sounds.clash(0.3 + 0.05 * i, seed=10 + i))
        pack.add("sound/wasmtest/hit%d.wav" % i, sounds.thud(0.16 + 0.03 * i, freq=60.0 + 12 * i))
    pack.add("sound/wasmtest/pickup.wav", sounds.blip(990, 0.1, 0.4))
    pack.add("sound/wasmtest/steel_draw.wav", sounds.sweep(900, 1900, 0.22, 0.35))
    pack.add("sound/wasmtest/silence.wav", sounds.silence(0.25))

    # The skeleton's spawn script. Retail levels drive their NPCs and set
    # pieces with such scripts, so the pack has one to run the interpreter;
    # the flag it sets is the default for a spawned NPC anyway. The extension
    # is upper case because that is the name the game asks for, which matters
    # when the pack is used as loose files.
    pack.add("scripts/wasmtest/skeleton.IBI", icarus.compile_script([
        icarus.wait(250.0),
        icarus.set_("SET_CHASE_ENEMIES", "true"),
    ]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    pack = Pack()
    pack.add_static(os.path.join(HERE, "static"))
    build_ui(pack)
    build_level(pack)
    build_characters(pack)

    os.makedirs(args.out, exist_ok=True)
    pk3 = pack.write(args.out)
    print("wrote %d files, %s (%d KiB)" % (len(pack.files), pk3, os.path.getsize(pk3) // 1024))


if __name__ == "__main__":
    main()
