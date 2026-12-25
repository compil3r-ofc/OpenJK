"""Font generation for the wasm test pack.

Writes the engine's ``fonts/<name>.fontdat`` glyph table (see ``dfontdat_t`` in
``code/qcommon/qfiles.h``) plus a matching alpha atlas, and the 16x16 console
character grid used by ``SCR_DrawSmallChar``.

Glyphs are rasterised from the DejaVu fonts (Bitstream Vera licence, free to
redistribute in rendered form).
"""
import struct

from PIL import Image, ImageDraw, ImageFont

DEJAVU = "/usr/share/fonts/truetype/dejavu/"
FACES = {
    "sans": DEJAVU + "DejaVuSans.ttf",
    "sans-bold": DEJAVU + "DejaVuSans-Bold.ttf",
    "serif-bold": DEJAVU + "DejaVuSerif-Bold.ttf",
    "mono": DEJAVU + "DejaVuSansMono.ttf",
    "mono-bold": DEJAVU + "DejaVuSansMono-Bold.ttf",
}

GLYPH_COUNT = 256
FONTDAT_SIZE = GLYPH_COUNT * 28 + 12  # 5 shorts, padded to 4-byte alignment


def _char(code):
    """Windows-1252 code point -> unicode string, or None when undefined."""
    if code < 32 or code == 127:
        return None
    try:
        return bytes([code]).decode("cp1252")
    except UnicodeDecodeError:
        return None


def make_font(face, point_size, atlas_size=512, pad=2):
    """Returns (fontdat_bytes, atlas_image).

    The atlas is white with the glyph coverage in alpha, which is what the
    renderer's implicit 2D shader (src-alpha blend) wants.
    """
    font = ImageFont.truetype(FACES[face], point_size)
    ascent, descent = font.getmetrics()
    height = ascent + descent

    atlas = Image.new("L", (atlas_size, atlas_size), 0)
    draw = ImageDraw.Draw(atlas)

    glyphs = [(0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0)] * GLYPH_COUNT
    x = pad
    y = pad
    row_h = 0
    for code in range(GLYPH_COUNT):
        ch = _char(code)
        if ch is None:
            continue
        advance = int(round(font.getlength(ch)))
        # bbox relative to the pen position on the baseline
        x0, y0, x1, y1 = font.getbbox(ch, anchor="ls")
        w, h = x1 - x0, y1 - y0
        if w <= 0 or h <= 0:
            glyphs[code] = (0, 0, advance, 0, 0, 0.0, 0.0, 0.0, 0.0)
            continue
        if x + w + pad > atlas_size:
            x = pad
            y += row_h + pad
            row_h = 0
        if y + h + pad > atlas_size:
            raise RuntimeError("font atlas too small for %s %d" % (face, point_size))
        draw.text((x - x0, y - y0), ch, font=font, fill=255, anchor="ls")
        glyphs[code] = (
            w, h, advance, x0, -y0,
            x / atlas_size, y / atlas_size,
            (x + w) / atlas_size, (y + h) / atlas_size,
        )
        x += w + pad
        row_h = max(row_h, h)

    data = b"".join(struct.pack("<hhhhiffff", *g) for g in glyphs)
    data += struct.pack("<hhhhh", point_size, height, ascent, descent, 0)
    data += b"\0" * (FONTDAT_SIZE - len(data))
    assert len(data) == FONTDAT_SIZE

    rgba = Image.new("RGBA", atlas.size, (255, 255, 255, 0))
    rgba.putalpha(atlas)
    return data, rgba


def make_console_charset(size=512):
    """16x16 grid; each cell's left half holds one glyph (see SCR_DrawSmallChar)."""
    cell = size // 16
    gw, gh = cell // 2, cell
    font = ImageFont.truetype(FACES["mono-bold"], int(gh * 0.78))
    ascent, descent = font.getmetrics()
    alpha = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(alpha)
    for code in range(GLYPH_COUNT):
        ch = _char(code)
        if ch is None or ch == " ":
            continue
        cx = (code & 15) * cell
        cy = (code >> 4) * cell
        tile = Image.new("L", (gw, gh), 0)
        tdraw = ImageDraw.Draw(tile)
        adv = font.getlength(ch)
        tdraw.text(((gw - adv) / 2, (gh - (ascent + descent)) / 2 + ascent), ch,
                   font=font, fill=255, anchor="ls")
        alpha.paste(tile, (cx, cy))
    del draw
    rgba = Image.new("RGBA", alpha.size, (255, 255, 255, 0))
    rgba.putalpha(alpha)
    return rgba


# file name the engine asks for -> (face, point size)
ENGINE_FONTS = {
    "ocr_a": ("mono", 18),
    "ergoec": ("sans", 18),
    "anewhope": ("serif-bold", 20),
    "arialnb": ("sans-bold", 14),
    "aurabesh": ("mono-bold", 18),
}
