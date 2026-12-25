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

from ttd import fonts, images, sounds  # noqa: E402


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    pack = Pack()
    pack.add_static(os.path.join(HERE, "static"))
    build_ui(pack)

    os.makedirs(args.out, exist_ok=True)
    pk3 = pack.write(args.out)
    print("wrote %d files, %s (%d KiB)" % (len(pack.files), pk3, os.path.getsize(pk3) // 1024))


if __name__ == "__main__":
    main()
