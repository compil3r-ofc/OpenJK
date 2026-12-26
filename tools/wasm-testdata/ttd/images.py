"""Procedural textures for the wasm test pack (all original)."""
import colorsys
import math
import random

from PIL import Image, ImageDraw, ImageFilter


def _rng(seed):
    return random.Random(seed)


def noise(size, seed, lo=0, hi=255, blur=0.0):
    r = _rng(seed)
    img = Image.new("L", (size, size))
    img.putdata([r.randint(lo, hi) for _ in range(size * size)])
    if blur:
        # wrap-around blur so the texture tiles
        big = Image.new("L", (size * 3, size * 3))
        for ty in range(3):
            for tx in range(3):
                big.paste(img, (tx * size, ty * size))
        big = big.filter(ImageFilter.GaussianBlur(blur))
        img = big.crop((size, size, size * 2, size * 2))
    return img


def tint(gray, dark, light):
    """Map a grayscale image onto a two-colour ramp."""
    out = Image.new("RGB", gray.size)
    px = []
    for v in gray.getdata():
        t = v / 255.0
        px.append(tuple(int(dark[i] + (light[i] - dark[i]) * t) for i in range(3)))
    out.putdata(px)
    return out


def stone_blocks(size=256, seed=1, base=(88, 84, 96), mortar=(38, 36, 44), rows=4):
    """Castle wall: staggered stone blocks."""
    n = noise(size, seed, 90, 200, blur=1.2)
    img = tint(n, tuple(int(c * 0.7) for c in base), tuple(min(255, int(c * 1.25)) for c in base))
    d = ImageDraw.Draw(img)
    rh = size // rows
    r = _rng(seed + 7)
    for row in range(rows):
        y = row * rh
        d.rectangle([0, y, size, y + 2], fill=mortar)
        cols = 2 if row % 2 == 0 else 2
        off = 0 if row % 2 == 0 else size // 4
        for c in range(cols + 1):
            x = (off + c * size // cols) % size
            d.rectangle([x, y, x + 2, y + rh], fill=mortar)
        # a few chips
        for _ in range(6):
            cx, cy = r.randrange(size), y + r.randrange(4, rh - 4)
            d.ellipse([cx, cy, cx + 3, cy + 2], fill=mortar)
    return img


def flagstones(size=256, seed=2):
    n = noise(size, seed, 80, 190, blur=1.5)
    img = tint(n, (52, 48, 44), (120, 112, 100))
    d = ImageDraw.Draw(img)
    step = size // 4
    for i in range(0, size, step):
        d.rectangle([i, 0, i + 1, size], fill=(30, 28, 26))
        d.rectangle([0, i, size, i + 1], fill=(30, 28, 26))
    return img


def wood_planks(size=256, seed=3):
    r = _rng(seed)
    img = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(img)
    pw = size // 4
    for p in range(4):
        base = 80 + r.randint(-12, 12)
        for x in range(pw):
            for_y = None
            shade = base + int(10 * math.sin((x + p * 7) * 0.9))
            d.line([(p * pw + x, 0), (p * pw + x, size)], fill=(shade + 30, shade, shade - 30))
        d.line([(p * pw, 0), (p * pw, size)], fill=(30, 20, 12), width=2)
    grain = noise(size, seed + 1, 0, 60, blur=0.6)
    img = Image.composite(img, Image.new("RGB", img.size, (40, 26, 14)), grain.point(lambda v: 255 - v))
    return img


def patchwork(size=256, seed=4, cells=8):
    """The wizard's robe: a coat of many colours."""
    r = _rng(seed)
    img = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(img)
    cs = size // cells
    for cy in range(cells):
        for cx in range(cells):
            hue = ((cx * 3 + cy * 5) % 12) / 12.0 + r.uniform(-0.02, 0.02)
            sat = r.uniform(0.75, 1.0)
            val = r.uniform(0.75, 1.0)
            col = tuple(int(c * 255) for c in colorsys.hsv_to_rgb(hue % 1.0, sat, val))
            x0, y0 = cx * cs, cy * cs
            d.rectangle([x0, y0, x0 + cs, y0 + cs], fill=col)
            # stitched border
            d.rectangle([x0, y0, x0 + cs - 1, y0 + cs - 1], outline=(250, 240, 200))
            if (cx + cy) % 3 == 0:  # a star on some patches
                mx, my = x0 + cs // 2, y0 + cs // 2
                d.polygon(_star(mx, my, cs * 0.3, cs * 0.12), fill=(255, 250, 180))
    return img


def _star(cx, cy, ro, ri, points=5):
    pts = []
    for i in range(points * 2):
        ang = math.pi * i / points - math.pi / 2
        rad = ro if i % 2 == 0 else ri
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    return pts


def solid(size, colour, seed=0, grain=10):
    n = noise(size, seed, 128 - grain, 128 + grain, blur=0.8)
    dark = tuple(max(0, c - 18) for c in colour)
    light = tuple(min(255, c + 18) for c in colour)
    return tint(n, dark, light)


def bone(size=128, seed=5):
    n = noise(size, seed, 100, 200, blur=1.0)
    return tint(n, (176, 168, 140), (238, 232, 210))


def steel(size=128, seed=6):
    img = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(img)
    for x in range(size):
        v = int(150 + 70 * math.sin(x / size * math.pi))
        d.line([(x, 0), (x, size)], fill=(v, v, min(255, v + 10)))
    return img


def flame_sprite(size=64, seed=7):
    """Soft orange blob with alpha, for the flame sword particles."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = img.load()
    c = (size - 1) / 2
    for y in range(size):
        for x in range(size):
            dist = math.hypot(x - c, y - c) / c
            a = max(0.0, 1.0 - dist) ** 1.6
            px[x, y] = (255, int(120 + 135 * a), int(30 + 150 * a * a), int(255 * a))
    return img


def clash_flare(size=128, rays=12):
    """Flash with rays, black at the rim, for the additive burst the game
    draws over the screen where two swords clash."""
    img = Image.new("RGB", (size, size))
    px = img.load()
    c = (size - 1) / 2
    for y in range(size):
        for x in range(size):
            dist = math.hypot(x - c, y - c) / c
            if dist >= 1.0:
                continue
            ray = abs(math.cos(math.atan2(y - c, x - c) * rays / 2)) ** 6
            core = (1.0 - dist) ** 3
            a = min(1.0, core * 1.1 + 0.3 * ray * (1.0 - dist) ** 1.5)
            px[x, y] = (int(255 * a), int(240 * a), int(200 * a * a + 20 * a))
    return img


def glow_line(w=32, h=64):
    """Vertical soft line used for additive blade glow and sparks."""
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            a = max(0.0, 1.0 - abs(x - (w - 1) / 2) / (w / 2)) ** 2
            px[x, y] = (int(255 * a), int(190 * a), int(90 * a))
    return img


def sky(size=256, seed=8):
    """Night sky with stars and a soft horizon glow."""
    img = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(img)
    for y in range(size):
        t = y / size
        d.line([(0, y), (size, y)], fill=(int(12 + 40 * t), int(10 + 20 * t), int(40 + 50 * t)))
    r = _rng(seed)
    for _ in range(size):
        x, y = r.randrange(size), r.randrange(size)
        v = r.randint(140, 255)
        d.point((x, y), fill=(v, v, min(255, v + 20)))
    return img


def grate(size=128):
    """Alpha-tested iron grate."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    step = size // 4
    for i in range(0, size + 1, step):
        d.rectangle([i - 4, 0, i + 4, size], fill=(60, 58, 64, 255))
        d.rectangle([0, i - 4, size, i + 4], fill=(70, 68, 74, 255))
    return img


def rune_scroll(size=256, seed=9):
    """Scrolling glowing runes (additive overlay stage)."""
    img = Image.new("RGB", (size, size), (0, 0, 0))
    d = ImageDraw.Draw(img)
    r = _rng(seed)
    for gy in range(4):
        for gx in range(4):
            cx, cy = gx * 64 + 32, gy * 64 + 32
            pts = [(cx + r.randint(-20, 20), cy + r.randint(-20, 20)) for _ in range(5)]
            d.line(pts, fill=(60, 220, 255), width=3)
            d.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], outline=(160, 255, 255))
    return img.filter(ImageFilter.GaussianBlur(1.0))


def water(size=128, seed=10):
    n = noise(size, seed, 60, 220, blur=3.0)
    return tint(n, (10, 40, 70), (70, 150, 190))


def menu_background(w=1024, h=512, seed=11):
    """Deep purple gradient with stars and a patchwork ribbon."""
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=(int(18 + 30 * t), int(10 + 14 * t), int(46 + 40 * (1 - t))))
    r = _rng(seed)
    for _ in range(500):
        x, y = r.randrange(w), r.randrange(h)
        v = r.randint(120, 255)
        s = r.choice([0, 0, 0, 1])
        d.ellipse([x, y, x + s, y + s], fill=(v, v, v))
    ribbon = patchwork(256, seed=4, cells=8).resize((w, 256))
    band = ribbon.crop((0, 0, w, 28))
    img.paste(band, (0, int(h * 0.30)))
    img.paste(band.transpose(Image.FLIP_LEFT_RIGHT), (0, int(h * 0.84)))
    return img


def cursor(size=64):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 64.0
    pts = [(2, 2), (2, 44), (14, 34), (24, 54), (32, 50), (22, 30), (38, 30)]
    d.polygon([(x * s, y * s) for x, y in pts], fill=(255, 220, 90, 255), outline=(40, 20, 0, 255))
    return img


def gradient(w=64, h=16):
    img = Image.new("RGBA", (w, h))
    px = img.load()
    for x in range(w):
        for y in range(h):
            px[x, y] = (255, 255, 255, int(255 * (1 - x / w)))
    return img


def console_background(size=256, seed=12):
    n = noise(size, seed, 0, 60, blur=2.0)
    return tint(n, (8, 6, 20), (40, 24, 70))


def crosshair(size=32):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size // 2
    d.ellipse([c - 6, c - 6, c + 6, c + 6], outline=(255, 255, 255, 220))
    d.point((c, c), fill=(255, 255, 255, 255))
    return img


def hud_bar(w=128, h=16, colour=(220, 40, 40)):
    img = Image.new("RGBA", (w, h), colour + (255,))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w - 1, h - 1], outline=(255, 255, 255, 255))
    return img


def checker(size=64, a=(200, 0, 200), b=(20, 20, 20)):
    img = Image.new("RGB", (size, size), a)
    d = ImageDraw.Draw(img)
    h = size // 2
    d.rectangle([0, 0, h - 1, h - 1], fill=b)
    d.rectangle([h, h, size, size], fill=b)
    return img


def skin(size=64, seed=13):
    return solid(size, (222, 178, 150), seed, grain=6)


def beard(size=64, seed=14):
    """Long white whiskers: fine vertical strands."""
    r = _rng(seed)
    img = Image.new("RGB", (size, size), (226, 226, 232))
    d = ImageDraw.Draw(img)
    for x in range(size):
        v = r.randint(176, 250)
        d.line([(x, 0), (x + r.randint(-2, 2), size)], fill=(v, v, min(255, v + 6)))
    return img.filter(ImageFilter.GaussianBlur(0.4))


def wizard_hat(size=128, seed=15):
    """Midnight blue with gold stars and a gold band at the bottom."""
    r = _rng(seed)
    img = solid(size, (34, 30, 110), seed, grain=8)
    d = ImageDraw.Draw(img)
    for _ in range(14):
        cx, cy = r.randrange(8, size - 8), r.randrange(6, int(size * 0.72))
        d.polygon(_star(cx, cy, r.uniform(3.5, 6.5), r.uniform(1.5, 2.6)), fill=(250, 214, 90))
    d.rectangle([0, int(size * 0.80), size, int(size * 0.88)], fill=(232, 186, 60))
    return img


def leather(size=64, seed=16):
    return solid(size, (96, 60, 34), seed, grain=14)


def sword_hilt(size=64, seed=17):
    """Wrapped grip with a brass tint."""
    img = solid(size, (150, 112, 48), seed, grain=10)
    d = ImageDraw.Draw(img)
    for y in range(0, size, 8):
        d.line([(0, y), (size, y + 4)], fill=(70, 46, 22), width=2)
    return img


def hot_steel(size=64):
    """Blade of the flame sword: steel glowing from the edge inwards."""
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            edge = abs(x - (size - 1) / 2) / (size / 2)
            heat = 0.55 + 0.45 * edge
            px[x, y] = (255, int(150 + 90 * (1 - edge) * heat), int(40 + 120 * (1 - edge)))
    return img


def icon(size=64, colour=(255, 150, 40)):
    """HUD/inventory icon: a little sword."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.line([(14, size - 14), (size - 10, 10)], fill=colour + (255,), width=6)
    d.line([(10, size - 26), (26, size - 10)], fill=(230, 200, 90, 255), width=5)
    d.line([(8, size - 8), (16, size - 16)], fill=(140, 100, 50, 255), width=6)
    return img
