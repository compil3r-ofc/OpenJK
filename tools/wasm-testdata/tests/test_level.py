"""Tests of the level generator (ttd/level.py) and of the level it describes."""
import os
import re
import struct
import subprocess
import sys
import unittest

from ttd import level

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "..", "static")


def read_map(text):
    """Entities of a .map: (keys, brushes), a brush being its face lines or a patch."""
    entities, keys, brushes, brush, depth = [], None, None, None, 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        if line == "{":
            depth += 1
            if depth == 1:
                keys, brushes = {}, []
            elif depth == 2:
                brush = []
        elif line == "}":
            if depth == 2:
                brushes.append(brush)
            elif depth == 1:
                entities.append((keys, brushes))
            depth -= 1
        elif depth == 1:
            key, value = re.match(r'^"([^"]*)" "([^"]*)"$', line).groups()
            keys[key] = value
        else:
            brush.append(line)
    assert depth == 0
    return entities


def faces(brush):
    """(three points, texture, the rest) for each face line of a box brush."""
    out = []
    for line in brush:
        match = re.match(r"^\( (\S+) (\S+) (\S+) \) \( (\S+) (\S+) (\S+) \) \( (\S+) (\S+) (\S+) \) (\S+) (.*)$", line)
        numbers = [float(v) for v in match.groups()[:9]]
        out.append(((numbers[0:3], numbers[3:6], numbers[6:9]), match.group(10), match.group(11).split()))
    return out


def extent(brush):
    """Bounds of an axis-aligned box brush, from the planes of its faces."""
    mins, maxs = [None] * 3, [None] * 3
    for (p0, p1, p2), _texture, _rest in faces(brush):
        u = [p2[i] - p0[i] for i in range(3)]
        v = [p1[i] - p0[i] for i in range(3)]
        normal = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        axis = max(range(3), key=lambda i: abs(normal[i]))
        (maxs if normal[axis] > 0 else mins)[axis] = p0[axis]
    return tuple(mins), tuple(maxs)


def crosses(a, b, box, margin=0.0):
    """Does the segment a-b pass through the box (shrunk by `margin`)?"""
    t0, t1 = 0.0, 1.0
    for i in range(3):
        low, high = box[0][i] + margin, box[1][i] - margin
        d = b[i] - a[i]
        if abs(d) < 1e-9:
            if not low < a[i] < high:
                return False
            continue
        near, far = sorted(((low - a[i]) / d, (high - a[i]) / d))
        t0, t1 = max(t0, near), min(t1, far)
        if t0 >= t1:
            return False
    return True


class Writing(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual([level._fmt(v) for v in (1.0, 0.5, -0.125, 100.0, 1 / 3, 0.0, -16)],
                         ["1", "0.5", "-0.125", "100", "0.333", "0", "-16"])

    def test_box(self):
        brush = level.box((0, 16, -32), (64, 48, 8), "wasmtest/stone").splitlines()
        self.assertEqual((brush[0], brush[-1]), ("{", "}"))
        sides = faces(brush[1:-1])
        self.assertEqual(len(sides), 6)
        self.assertEqual(extent(brush[1:-1]), ((0.0, 16.0, -32.0), (64.0, 48.0, 8.0)))
        outward = set()
        for (p0, p1, p2), texture, rest in sides:
            self.assertEqual(texture, "wasmtest/stone")
            self.assertEqual(rest, ["0", "0", "0", "0.5", "0.5", "0", "0", "0"])
            u = [p2[i] - p0[i] for i in range(3)]
            v = [p1[i] - p0[i] for i in range(3)]
            normal = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
            axis = max(range(3), key=lambda i: abs(normal[i]))
            self.assertEqual(sorted(abs(n) for n in normal)[:2], [0.0, 0.0])      # square to an axis
            # the three points are on the side of the box the plane faces away from
            expected = (64, 48, 8)[axis] if normal[axis] > 0 else (0, 16, -32)[axis]
            self.assertEqual({p[axis] for p in (p0, p1, p2)}, {float(expected)})
            outward.add((axis, normal[axis] > 0))
        self.assertEqual(len(outward), 6)                                         # one face a side

    def test_box_options(self):
        brush = level.box((0, 0, 0), (8, 8, 8), "wasmtest/wood", faces={"top": "wasmtest/water", "north": "a/b"},
                          scale=0.25, detail=True).splitlines()[1:-1]
        by_side = {}
        for (p0, p1, p2), texture, rest in faces(brush):
            self.assertEqual(rest[3:5], ["0.25", "0.25"])
            self.assertEqual(rest[5], str(0x8000000))                             # detail: no part in visibility
            by_side[texture] = by_side.get(texture, 0) + 1
            if texture == "wasmtest/water":
                self.assertEqual({p0[2], p1[2], p2[2]}, {8.0})
            if texture == "a/b":
                self.assertEqual({p0[1], p1[1], p2[1]}, {8.0})
        self.assertEqual(by_side, {"wasmtest/wood": 4, "wasmtest/water": 1, "a/b": 1})

    def test_box_has_to_have_a_size(self):
        for mins, maxs in (((0, 0, 0), (0, 8, 8)), ((0, 0, 8), (8, 8, 0))):
            with self.assertRaises(AssertionError):
                level.box(mins, maxs, "wasmtest/stone")

    def test_patch(self):
        rows = [[(0, 0, 0, 0, 0), (8, 0, 4, 0.5, 0), (16, 0, 0, 1, 0)],
                [(0, 8, 0, 0, 0.5), (8, 8, 4, 0.5, 0.5), (16, 8, 0, 1, 0.5)],
                [(0, 16, 0, 0, 1), (8, 16, 4, 0.5, 1), (16, 16, 0, 1, 1)]]
        text = level.patch("wasmtest/arch", rows).splitlines()
        self.assertEqual(text[:6], ["{", "patchDef2", "{", "wasmtest/arch", "( 3 3 0 0 0 )", "("])
        self.assertEqual(text[6], "( ( 0 0 0 0 0 ) ( 8 0 4 0.5 0 ) ( 16 0 0 1 0 ) )")
        self.assertEqual(text[9:], [")", "}", "}"])

    def test_entity(self):
        text = level.entity("light", origin=(1, 2.5, -3), light=300, _color=[1.0, 0.5, 0.25], targetname="t")
        self.assertEqual(text.splitlines(), ["{", '"classname" "light"', '"origin" "1 2.5 -3"', '"light" "300"',
                                             '"_color" "1 0.5 0.25"', '"targetname" "t"', "}"])
        with_brush = level.entity("func_door", [level.box((0, 0, 0), (1, 1, 1), "x")], speed=120).splitlines()
        self.assertEqual(with_brush[:3], ["{", '"classname" "func_door"', '"speed" "120"'])
        self.assertEqual(len(with_brush), 3 + 8 + 1)

    def test_room_shell_closes_a_room(self):
        mins, maxs = (-64, -32, 0), (64, 32, 128)
        slabs = [extent(b.splitlines()[1:-1]) for b in level.room_shell(mins, maxs, "w", "f", "c")]
        self.assertEqual(len(slabs), 6)
        # every slab lies against the inside without reaching into it
        for low, high in slabs:
            self.assertFalse(all(low[i] < maxs[i] and high[i] > mins[i] for i in range(3)), (low, high))
        # and from the middle no straight line gets out
        centre = (0.0, 0.0, 64.0)
        for direction in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1),
                          (1, 1, 1), (-1, 0.5, 0.2), (0.3, -1, -0.9), (0.99, 0.49, 0.99)):
            far = tuple(centre[i] + direction[i] * 400 for i in range(3))
            self.assertTrue(any(crosses(centre, far, slab) for slab in slabs), direction)
        textures = [faces(b.splitlines()[1:-1])[0][1] for b in level.room_shell(mins, maxs, "w", "f", "c")]
        self.assertEqual(sorted(textures), ["c", "f", "w", "w", "w", "w"])

    def test_room_shell_leaves_sides_out(self):
        slabs = level.room_shell((0, 0, 0), (64, 64, 64), "w", "f", "c", skip=("north", "ceiling"))
        self.assertEqual(len(slabs), 4)
        for low, high in (extent(b.splitlines()[1:-1]) for b in slabs):
            self.assertLessEqual(low[1], 64)
            self.assertFalse(low[1] >= 64)          # nothing north of the room
            self.assertFalse(low[2] >= 64)          # nothing above it

    def test_wall_with_doorway(self):
        parts = [extent(b.splitlines()[1:-1]) for b in level.wall_with_doorway(-256, 256, 256, 272, 0, 256, 64, 144, "w")]
        self.assertEqual(len(parts), 3)
        # through the doorway, not through the wall beside or above it
        self.assertFalse(any(crosses((0, 200, 72), (0, 300, 72), part) for part in parts))
        self.assertFalse(any(crosses((60, 200, 140), (-60, 300, 4), part) for part in parts))
        for start in ((100, 200, 72), (-100, 200, 72), (0, 200, 160)):
            end = (start[0], 300, start[2])
            self.assertTrue(any(crosses(start, end, part) for part in parts), start)


class TheLevel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = level.build()
        cls.entities = read_map(cls.text)
        cls.world = cls.entities[0][1]
        cls.boxes = [b for b in cls.world if b[0] != "patchDef2"]

    def by_class(self, classname):
        return [keys for keys, _brushes in self.entities if keys["classname"] == classname]

    def test_committed_source_is_what_the_generator_writes(self):
        with open(os.path.join(STATIC, "maps", "wasm_test.map"), encoding="utf-8") as f:
            self.assertEqual(f.read(), self.text, "run tools/wasm-testdata/compile-map.sh")

    def test_as_a_program_it_writes_the_source(self):
        """How compile-map.sh gets the .map."""
        result = subprocess.run([sys.executable, "-m", "ttd.level"], cwd=os.path.join(HERE, ".."),
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout, self.text)

    def test_compiled_level_is_of_this_source(self):
        """The entities are in the compiled level as text (lights are used up by the compiler)."""
        with open(os.path.join(STATIC, "maps", "wasm_test.bsp"), "rb") as f:
            data = f.read()
        self.assertEqual(data[:4], b"RBSP")
        offset, length = struct.unpack_from("<2i", data, 8)
        compiled = [keys for keys, _brushes in read_map(data[offset:offset + length].split(b"\0")[0].decode("ascii"))]
        source = [dict(keys) for keys, _brushes in self.entities if keys["classname"] != "light"]
        for keys in compiled:
            keys.pop("model", None)                 # the compiler numbers brush entities
        self.assertEqual(compiled, source, "run tools/wasm-testdata/compile-map.sh")

    def test_entities(self):
        self.assertEqual(self.entities[0][0]["classname"], "worldspawn")
        self.assertEqual(len(self.by_class("worldspawn")), 1)
        self.assertEqual(self.text.count("// entity "), len(self.entities))
        for index in range(len(self.entities)):
            self.assertIn("// entity %d\n{" % index, self.text)
        (start,) = self.by_class("info_player_start")
        self.assertEqual((start["origin"], start["angle"]), ("0 -160 32", "90"))
        (door,) = [e for e in self.entities if e[0]["classname"] == "func_door"]
        self.assertEqual(len(door[1]), 1)
        self.assertEqual(len(self.by_class("light")), 9)
        for keys, brushes in self.entities[1:]:
            if keys["classname"] != "func_door":
                self.assertEqual(brushes, [])
                self.assertEqual(len(keys["origin"].split()), 3)

    def test_enemy(self):
        (npc,) = self.by_class("NPC_spawner")
        with open(os.path.join(STATIC, "ext_data", "npcs", "wasmtest.npc"), encoding="utf-8") as f:
            definitions = re.findall(r"^(\w+)\s*\n\{", f.read(), re.M)
        self.assertIn(npc["NPC_type"], definitions)
        self.assertEqual(npc["spawnscript"], "wasmtest/skeleton")
        # attacks on sight, and faces the door the player comes through
        self.assertEqual((npc["nodelay"], npc["angle"]), ("1", "270"))
        start = [float(v) for v in self.by_class("info_player_start")[0]["origin"].split()]
        enemy = [float(v) for v in npc["origin"].split()]
        self.assertGreater(enemy[1] - start[1], 1000)        # in the far room

    def test_textures_have_images_or_shaders(self):
        with open(os.path.join(STATIC, "shaders", "wasmtest.shader"), encoding="utf-8") as f:
            shaders = set(re.findall(r"^(textures/\S+)\s*$", f.read(), re.M))
        used = set()
        for brush in self.boxes + self.entities[3][1]:
            used.update(texture for _points, texture, _rest in faces(brush))
        used.update(b[1] for b in self.world if b[0] == "patchDef2")
        self.assertEqual(used, {"wasmtest/" + n for n in ("stone", "floor", "wood", "pillar", "sky", "water", "grate",
                                                         "rune", "fog", "arch")} | {"system/nodraw"})
        import build
        from build import Pack
        pack = Pack()
        build.build_level(pack)
        images = {os.path.splitext(path)[0] for path in pack.files}
        for texture in used:
            self.assertTrue("textures/" + texture in images or "textures/" + texture in shaders, texture)
        for special in ("sky", "water", "grate", "rune", "fog", "arch"):
            self.assertIn("textures/wasmtest/" + special, shaders)

    def test_rooms_are_sealed(self):
        """From the player's start no straight line leaves the level: a leak
        would stop the compiler from working out what is visible."""
        solid = [extent(b) for b in self.boxes
                 if faces(b)[0][1] in ("wasmtest/stone", "wasmtest/floor", "wasmtest/wood", "wasmtest/sky")]
        low = tuple(min(box[0][i] for box in solid) for i in range(3))
        high = tuple(max(box[1][i] for box in solid) for i in range(3))
        self.assertEqual((low, high), ((-400.0, -272.0, -16.0), (400.0, 1296.0, 448.0)))
        starts = [(0.0, -160.0, 32.0), (0.0, 900.0, 32.0), (0.0, 400.0, 72.0), (0.0, 896.0, 400.0)]
        steps = [-1.0, -0.6, -0.2, 0.0, 0.2, 0.6, 1.0]
        for start in starts:
            for dx in steps:
                for dy in steps:
                    for dz in steps:
                        if dx == dy == dz == 0.0:
                            continue
                        length = (dx * dx + dy * dy + dz * dz) ** 0.5
                        far = tuple(start[i] + d / length * 5000 for i, d in enumerate((dx, dy, dz)))
                        self.assertTrue(any(crosses(start, far, box) for box in solid), (start, dx, dy, dz))

    def test_spawn_points_are_in_the_open(self):
        solid = [extent(b) for b in self.boxes if not faces(b)[0][1].endswith(("fog", "nodraw"))]
        for classname in ("info_player_start", "NPC_spawner"):
            (keys,) = self.by_class(classname)
            x, y, z = (float(v) for v in keys["origin"].split())
            # a standing character: 30 wide, from 24 below its origin to 40 above
            body = ((x - 15, y - 15, z - 24), (x + 15, y + 15, z + 40))
            for box in solid:
                self.assertFalse(all(box[0][i] < body[1][i] and box[1][i] > body[0][i] for i in range(3)), (classname, box))
            # and the floor is right under its feet
            self.assertTrue(any(box[1][2] == z - 32 and box[0][0] <= x <= box[1][0] and box[0][1] <= y <= box[1][1]
                                for box in solid), classname)


class Waypoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        entities = read_map(level.build())
        cls.world = [b for b in entities[0][1] if b[0] != "patchDef2"]
        cls.points, cls.links = {}, set()
        for keys, _brushes in entities:
            if keys["classname"] == "waypoint":
                cls.points[keys["targetname"]] = tuple(float(v) for v in keys["origin"].split())
        for keys, _brushes in entities:
            if keys["classname"] == "waypoint":
                targets = [value for key, value in keys.items() if key.startswith("target") and key != "targetname"]
                # the game reads "target" to "target4"
                assert set(key for key in keys if key.startswith("target")) <= {
                    "targetname", "target", "target2", "target3", "target4"}
                for target in targets:
                    cls.links.add(frozenset((keys["targetname"], target)))

    def test_names_and_links(self):
        self.assertEqual(len(self.points), 21)
        for link in self.links:
            self.assertEqual(len(link), 2)                       # not to itself
            self.assertTrue(link <= set(self.points), link)      # only to waypoints that exist

    def test_every_waypoint_can_be_reached_from_every_other(self):
        reached, todo = set(), ["wp_a0"]
        while todo:
            name = todo.pop()
            if name in reached:
                continue
            reached.add(name)
            todo += [other for link in self.links if name in link for other in link if other != name]
        self.assertEqual(reached, set(self.points))

    def test_links_can_be_walked(self):
        """The game tries every link when it loads a level, by moving a box
        the size of a character along it (NAV::TestEdge: 30 wide, 40 high,
        standing on the waypoints), and drops the links that hit the world.
        None of the level's links may be dropped. The door between the rooms
        is not part of the world: it opens."""
        solid = [extent(b) for b in self.world if not faces(b)[0][1].endswith(("fog", "nodraw"))]
        for link in self.links:
            a, b = (self.points[name] for name in link)
            for low, high in solid:
                # a box moved along a line meets another box where the line
                # meets that box grown by the moving one
                grown = ((low[0] - 15, low[1] - 15, low[2] - 40), (high[0] + 15, high[1] + 15, high[2]))
                self.assertFalse(crosses(a, b, grown), "%s goes through %r" % (sorted(link), (low, high)))

    def test_the_check_notices_a_pillar_in_the_way(self):
        """The corners behind the far pillars are not linked straight to the
        middle of the room: that line goes through a pillar."""
        self.assertNotIn(frozenset(("wp_b3", "wp_b6")), self.links)
        self.assertNotIn(frozenset(("wp_b3", "wp_b8")), self.links)
        pillars = [extent(b) for b in self.world if faces(b)[0][1] == "wasmtest/pillar" and extent(b)[1][2] == 320.0]
        self.assertEqual(len(pillars), 4)
        for corner in ("wp_b6", "wp_b8"):
            self.assertTrue(any(crosses(self.points["wp_b3"], self.points[corner], pillar) for pillar in pillars), corner)

    def test_waypoints_stand_on_a_floor(self):
        floors = [extent(b) for b in self.world if faces(b)[0][1] == "wasmtest/floor"]
        for name, (x, y, z) in self.points.items():
            under = [box for box in floors if box[0][0] <= x <= box[1][0] and box[0][1] <= y <= box[1][1]
                     and box[1][2] <= z]
            self.assertTrue(under, name)
            self.assertEqual(z - max(box[1][2] for box in under), 32.0, name)   # the height the game's own use

    def test_both_rooms_and_the_way_between_are_covered(self):
        ys = sorted(y for _x, y, _z in self.points.values())
        self.assertLess(ys[0], -100)
        self.assertGreater(ys[-1], 1200)
        # no gap along the way that a walker could not bridge: links are short
        for link in self.links:
            a, b = (self.points[name] for name in link)
            self.assertLess(sum((a[i] - b[i]) ** 2 for i in range(3)) ** 0.5, 400.0, sorted(link))


if __name__ == "__main__":
    unittest.main()
