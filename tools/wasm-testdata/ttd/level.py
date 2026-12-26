"""Generates the source (.map) of the stand-in test level.

The level is described here as boxes and a few entities and written out in
the Quake 3 .map text format, which q3map2 compiles to maps/wasm_test.bsp
(see compile-map.sh). It is deliberately small, but it is laid out to touch
the renderer and game paths a real level uses:

  room A      spawn point, lightmapped walls, an additive glowing banner,
              a curved (patch) canopy over the exit
  corridor    a door (brush entity) and a fog volume
  room B      the arena: pillars, steps up to a dais, an alpha-tested fence,
              a pool of water, and a skylight that lets sunlight in

Units are Quake units; x is east, y is north, z is up.
"""

T = 16  # wall thickness

TEX = "wasmtest/"
STONE = TEX + "stone"
FLOOR = TEX + "floor"
WOOD = TEX + "wood"
PILLAR = TEX + "pillar"
SKY = TEX + "sky"
WATER = TEX + "water"
GRATE = TEX + "grate"
RUNE = TEX + "rune"
FOG = TEX + "fog"
ARCH = TEX + "arch"
NODRAW = "system/nodraw"

CONTENTS_DETAIL = 0x8000000

# For each face of an axis-aligned box: the fixed axis, which end of the box
# it is on, and two edge directions u, v with u x v pointing out of the box.
_FACES = (
    ("east", 0, 1, (0, 1, 0), (0, 0, 1)),
    ("west", 0, 0, (0, 0, 1), (0, 1, 0)),
    ("north", 1, 1, (0, 0, 1), (1, 0, 0)),
    ("south", 1, 0, (1, 0, 0), (0, 0, 1)),
    ("top", 2, 1, (1, 0, 0), (0, 1, 0)),
    ("bottom", 2, 0, (0, 1, 0), (1, 0, 0)),
)


def _fmt(value):
    return ("%.3f" % value).rstrip("0").rstrip(".")


def box(mins, maxs, texture, faces=None, scale=0.5, detail=False):
    """One brush. `faces` overrides the texture of individual sides."""
    assert all(a < b for a, b in zip(mins, maxs)), (mins, maxs)
    faces = faces or {}
    lines = ["{"]
    for name, axis, high, u, v in _FACES:
        p0 = list(mins)
        p0[axis] = maxs[axis] if high else mins[axis]
        # a .map plane is three points; its normal is (p2 - p0) x (p1 - p0)
        p1 = [p0[i] + v[i] * 64 for i in range(3)]
        p2 = [p0[i] + u[i] * 64 for i in range(3)]
        points = " ".join("( %s )" % " ".join(_fmt(c) for c in p) for p in (p0, p1, p2))
        flags = "%d 0 0" % (CONTENTS_DETAIL if detail else 0)
        lines.append("%s %s 0 0 0 %s %s %s" % (points, faces.get(name, texture), _fmt(scale), _fmt(scale), flags))
    lines.append("}")
    return "\n".join(lines)


def patch(texture, rows):
    """A biquadratic patch from a grid of (x, y, z, s, t) control points."""
    lines = ["{", "patchDef2", "{", texture, "( %d %d 0 0 0 )" % (len(rows), len(rows[0])), "("]
    for row in rows:
        lines.append("( " + " ".join("( %s )" % " ".join(_fmt(c) for c in point) for point in row) + " )")
    lines += [")", "}", "}"]
    return "\n".join(lines)


def entity(classname, brushes=(), **keys):
    lines = ["{", '"classname" "%s"' % classname]
    for key, value in keys.items():
        if isinstance(value, (tuple, list)):
            value = " ".join(_fmt(c) for c in value)
        lines.append('"%s" "%s"' % (key, value))
    lines.extend(brushes)
    lines.append("}")
    return "\n".join(lines)


def room_shell(mins, maxs, wall, floor, ceiling, skip=()):
    """Six slabs around an interior volume, minus the sides named in `skip`."""
    (x0, y0, z0), (x1, y1, z1) = mins, maxs
    slabs = {
        "floor": box((x0 - T, y0 - T, z0 - T), (x1 + T, y1 + T, z0), floor),
        "ceiling": box((x0 - T, y0 - T, z1), (x1 + T, y1 + T, z1 + T), ceiling),
        "west": box((x0 - T, y0 - T, z0), (x0, y1 + T, z1), wall),
        "east": box((x1, y0 - T, z0), (x1 + T, y1 + T, z1), wall),
        "south": box((x0, y0 - T, z0), (x1, y0, z1), wall),
        "north": box((x0, y1, z0), (x1, y1 + T, z1), wall),
    }
    return [brush for side, brush in slabs.items() if side not in skip]


def wall_with_doorway(x0, x1, y0, y1, z0, z1, door_half, door_top, texture):
    """A wall running east-west with a doorway centred on x = 0."""
    return [
        box((x0, y0, z0), (-door_half, y1, z1), texture),
        box((door_half, y0, z0), (x1, y1, z1), texture),
        box((-door_half, y0, door_top), (door_half, y1, z1), texture),
    ]


def build():
    world = []

    # ---- room A: 512 x 512 x 256, the corridor leaves through its north wall
    world += room_shell((-256, -256, 0), (256, 256, 256), STONE, FLOOR, WOOD, skip=("north",))
    world += wall_with_doorway(-256, 256, 256, 272, 0, 256, 64, 144, STONE)

    # glowing banner on the south wall: only the face looking into the room is drawn
    world.append(box((-64, -256, 64), (64, -254, 192), NODRAW, faces={"north": RUNE}, scale=0.5, detail=True))

    # a curved canopy over the doorway, made from a patch
    canopy = []
    for row, y in enumerate((208, 232, 256)):
        canopy.append([(x, y, z, column * 0.5, row * 0.5)
                       for column, (x, z) in enumerate(((-96, 112), (0, 240), (96, 112)))])
    world.append(patch(ARCH, canopy))

    # ---- corridor: 128 wide, 144 high, between the two rooms
    world += [
        box((-80, 272, 0), (-64, 496, 144), STONE),
        box((64, 272, 0), (80, 496, 144), STONE),
        box((-80, 272, -T), (80, 496, 0), FLOOR),
        box((-80, 272, 144), (80, 496, 160), WOOD),
    ]
    # mist filling the corridor
    world.append(box((-64, 272, 0), (64, 496, 144), FOG))

    # ---- room B: 768 x 768 x 320
    world += room_shell((-384, 512, 0), (384, 1280, 320), STONE, FLOOR, WOOD, skip=("south", "ceiling"))
    world += wall_with_doorway(-384, 384, 496, 512, 0, 320, 64, 144, STONE)

    # ceiling with a skylight: a hole, a short shaft above it, sky on top
    hole = (-128, 768, 128, 1024)
    world += [
        box((-400, 496, 320), (400, hole[1], 336), WOOD),
        box((-400, hole[3], 320), (400, 1296, 336), WOOD),
        box((-400, hole[1], 320), (hole[0], hole[3], 336), WOOD),
        box((hole[2], hole[1], 320), (400, hole[3], 336), WOOD),
        box((hole[0] - T, hole[1] - T, 336), (hole[0], hole[3] + T, 432), STONE),
        box((hole[2], hole[1] - T, 336), (hole[2] + T, hole[3] + T, 432), STONE),
        box((hole[0], hole[1] - T, 336), (hole[2], hole[1], 432), STONE),
        box((hole[0], hole[3], 336), (hole[2], hole[3] + T, 432), STONE),
        box((hole[0] - T, hole[1] - T, 432), (hole[2] + T, hole[3] + T, 448), SKY),
    ]

    # four pillars
    for px in (-224, 224):
        for py in (704, 1024):
            world.append(box((px - 24, py - 24, 0), (px + 24, py + 24, 320), PILLAR))

    # steps up to a dais along the north wall
    for step in range(3):
        y = 1088 + step * 32
        world.append(box((-384, y, 0), (384, y + 32 if step < 2 else 1280, 16 * (step + 1)), FLOOR))

    # alpha-tested fence on both ends of the dais edge
    for x0, x1 in ((-384, -160), (160, 384)):
        world.append(box((x0, 1152, 48), (x1, 1156, 112), GRATE, scale=0.5, detail=True))

    # a raised pool in the south-east corner
    pool = (176, 560, 336, 720)
    rim = 24
    world += [
        box((pool[0], pool[1], 0), (pool[2], pool[1] + T, rim), PILLAR),
        box((pool[0], pool[3] - T, 0), (pool[2], pool[3], rim), PILLAR),
        box((pool[0], pool[1] + T, 0), (pool[0] + T, pool[3] - T, rim), PILLAR),
        box((pool[2] - T, pool[1] + T, 0), (pool[2], pool[3] - T, rim), PILLAR),
        box((pool[0] + T, pool[1] + T, 0), (pool[2] - T, pool[3] - T, 18), NODRAW, faces={"top": WATER}),
    ]

    entities = [
        entity("worldspawn", world, message="OpenJK WebAssembly test level",
               _ambient="16", gridsize=(128, 128, 256)),
        entity("info_player_start", origin=(0, -160, 32), angle=90),
        # the enemy waits under the skylight of the second room, facing the door
        # "nodelay": it attacks on sight. Without the key a duelist only watches
        # the player until he comes within 220 units.
        entity("NPC_spawner", origin=(0, 900, 32), angle=270, NPC_type="wtskeleton", spawnflags=16,
               spawnscript="wasmtest/skeleton", nodelay=1),

        # the door between the rooms slides up into the ceiling
        entity("func_door", [box((-64, 376, 0), (64, 392, 144), WOOD)],
               angle=-1, speed=120, wait=3, lip=16),

        # lights: warm in room A, cold in the corridor, torches in the arena
        entity("light", origin=(0, 0, 208), light=900, _color=(1.0, 0.86, 0.66)),
        entity("light", origin=(-192, -192, 96), light=300, _color=(0.6, 0.7, 1.0)),
        entity("light", origin=(0, 330, 112), light=260, _color=(0.55, 0.7, 1.0)),
        entity("light", origin=(0, 450, 112), light=260, _color=(0.55, 0.7, 1.0)),
        entity("light", origin=(-300, 600, 224), light=800, _color=(1.0, 0.72, 0.45)),
        entity("light", origin=(300, 600, 224), light=800, _color=(1.0, 0.72, 0.45)),
        entity("light", origin=(-300, 1180, 224), light=800, _color=(1.0, 0.72, 0.45)),
        entity("light", origin=(300, 1180, 224), light=800, _color=(1.0, 0.72, 0.45)),
        entity("light", origin=(256, 640, 64), light=220, _color=(0.4, 0.8, 1.0)),
    ]
    # Navigation waypoints. NPCs can only walk where the waypoint graph says
    # they can: straight at a goal inside a waypoint's clear radius, along the
    # links otherwise. Links are made by hand, as in the retail levels: a
    # waypoint names the neighbours it is joined to ("target" .. "target4"),
    # and a link works in both directions.
    waypoints = {
        # room A
        "a0": ((0, 0, 32), ("a1", "a2", "a3", "a4")),
        "a1": ((0, 200, 32), ("a2", "a3", "c0")),
        "a2": ((-170, 170, 32), ("a4",)),
        "a3": ((170, 170, 32), ("a5",)),
        "a4": ((-170, -170, 32), ("a5",)),
        "a5": ((170, -170, 32), ("a0",)),
        # corridor, either side of the door
        "c0": ((0, 330, 32), ("c1",)),
        "c1": ((0, 450, 32), ("b0",)),
        # room B
        "b0": ((0, 570, 32), ("b1", "b4", "b9")),
        "b1": ((0, 740, 32), ("b2", "b5", "b7", "b9")),
        "b2": ((0, 900, 32), ("b3", "b5", "b7")),
        "b3": ((0, 1040, 32), ("d1",)),
        "b4": ((-300, 600, 32), ("b5",)),
        "b5": ((-300, 860, 32), ("b6",)),
        # the corners behind the far pillars: reached along the walls only,
        # the straight line from b3 goes through a pillar
        "b6": ((-300, 1040, 32), ()),
        "b7": ((300, 860, 32), ("b8",)),
        "b8": ((300, 1040, 32), ()),
        "b9": ((96, 640, 32), ()),
        # the dais, reached up the steps between the fences
        "d0": ((-240, 1216, 80), ("d1",)),
        "d1": ((0, 1216, 80), ("d2",)),
        "d2": ((240, 1216, 80), ()),
    }
    for name, (origin, links) in waypoints.items():
        keys = {"target" if i == 0 else "target%d" % (i + 1): "wp_" + link for i, link in enumerate(links)}
        entities.append(entity("waypoint", origin=origin, targetname="wp_" + name, **keys))
    return "\n".join("// entity %d\n%s" % (i, e) for i, e in enumerate(entities)) + "\n"


if __name__ == "__main__":
    import sys
    sys.stdout.write(build())
