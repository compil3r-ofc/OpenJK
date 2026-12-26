"""Tests of the Ghoul2 writer (ttd/ghoul2.py): the vector helpers, the two
file formats read back the way the engine reads them, and the primitives."""
import math
import unittest

from ttd import ghoul2 as g

from .g2reader import Gla, Glm, uncompress_bone


def close(test, a, b, places=5):
    """Nested tuples of numbers, compared approximately."""
    if isinstance(a, (tuple, list)):
        test.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            close(test, x, y, places)
    else:
        test.assertAlmostEqual(a, b, places=places)


def rotation_of(matrix34):
    return tuple(row[:3] for row in matrix34)


def outward_volume(geometry):
    """Six times the signed volume enclosed by a triangle mesh: positive when
    the triangles are counter-clockwise seen from outside."""
    verts, tris = geometry
    return sum(g.dot(verts[a][0], g.cross(verts[b][0], verts[c][0])) for a, b, c in tris)


ROTATIONS = [g.IDENTITY, g.rot_x(30.0), g.rot_y(-75.0), g.rot_z(145.0),
             g.rot_x(180.0), g.rot_y(180.0), g.rot_z(180.0),       # the trace is not positive
             g.rot_axis((1.0, 2.0, -0.5), 200.0), g.rot_axis((-3.0, 0.2, 1.0), 91.0)]


class Vectors(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(g.add((1, 2, 3), (10, 20, 30)), (11, 22, 33))
        self.assertEqual(g.sub((1, 2, 3), (10, 20, 30)), (-9, -18, -27))
        self.assertEqual(g.scale((1, -2, 3), 2), (2, -4, 6))
        self.assertEqual(g.dot((1, 2, 3), (4, -5, 6)), 12)
        self.assertEqual(g.cross((1, 0, 0), (0, 1, 0)), (0, 0, 1))
        self.assertEqual(g.length((3, 4, 12)), 13.0)
        self.assertEqual(g.lerp((0, 10, -4), (8, 20, 4), 0.25), (2.0, 12.5, -2.0))

    def test_normalize(self):
        close(self, g.normalize((0.0, 3.0, 4.0)), (0.0, 0.6, 0.8))
        # no direction to keep: any unit vector will do, but it must be one
        self.assertEqual(g.length(g.normalize((0.0, 0.0, 0.0))), 1.0)

    def test_rotations_are_right_handed(self):
        close(self, g.mat_vec(g.rot_z(90.0), (1, 0, 0)), (0, 1, 0))
        close(self, g.mat_vec(g.rot_x(90.0), (0, 1, 0)), (0, 0, 1))
        close(self, g.mat_vec(g.rot_y(90.0), (0, 0, 1)), (1, 0, 0))
        close(self, g.rot_axis((0, 0, 5), 90.0), g.rot_z(90.0))

    def test_matrices(self):
        for r in ROTATIONS:
            close(self, g.mat_mul(r, g.transpose(r)), g.IDENTITY)
        close(self, g.mat_mul(g.rot_z(30.0), g.rot_z(60.0)), g.rot_z(90.0))
        # the product applies the right-hand matrix first
        close(self, g.mat_vec(g.mat_mul(g.rot_z(90.0), g.rot_x(90.0)), (0, 1, 0)), (0, 0, 1))
        close(self, g.mat_vec(g.axes((0, 1, 0), (0, 0, 1), (1, 0, 0)), (1, 0, 0)), (0, 1, 0))

    def test_look(self):
        r = g.look((0, 2, 0), (0, 0, 1))
        close(self, g.mat_vec(r, (1, 0, 0)), (0, 1, 0))
        close(self, g.mat_vec(r, (0, 0, 1)), (0, 0, 1))
        # the hint only has to be roughly right
        r = g.look((1, 0, 0), (0.5, 0, 1))
        close(self, g.mat_vec(r, (0, 0, 1)), (0, 0, 1))
        # a hint along the direction says nothing: still a proper rotation
        for direction in ((0, 0, 3), (0, 1, 0), (1, 0, 0)):
            r = g.look(direction, direction)
            close(self, g.mat_vec(r, (1, 0, 0)), g.normalize(direction))
            close(self, g.mat_mul(r, g.transpose(r)), g.IDENTITY)
            close(self, g.cross(g.mat_vec(r, (1, 0, 0)), g.mat_vec(r, (0, 1, 0))), g.mat_vec(r, (0, 0, 1)))

    def test_quaternion_gives_the_rotation_back(self):
        for r in ROTATIONS:
            q = g.quaternion(r)
            self.assertAlmostEqual(sum(c * c for c in q), 1.0)
            self.assertGreaterEqual(q[0], 0.0)
            # through the engine's own unpacking, at full precision
            w, x, y, z = q
            back = ((1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)),
                    (2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)),
                    (2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)))
            close(self, back, r)

    def test_transforms(self):
        a = (g.rot_z(90.0), (10.0, 0.0, 0.0))
        b = (g.rot_x(90.0), (0.0, 5.0, 0.0))
        p = (1.0, 2.0, 3.0)
        close(self, g.xf_point(a, (1, 0, 0)), (10, 1, 0))
        close(self, g.xf_point(g.xf_mul(a, b), p), g.xf_point(a, g.xf_point(b, p)))
        close(self, g.xf_point(g.xf_inv(a), g.xf_point(a, p)), p)
        close(self, g.xf_mul(a, g.xf_inv(a)), g.XF_IDENTITY)
        pivot = (4.0, -2.0, 7.0)
        about = g.xf_about(g.rot_y(33.0), pivot, (1.0, 1.0, 1.0))
        close(self, g.xf_point(about, pivot), g.add(pivot, (1.0, 1.0, 1.0)))


def arm():
    """A small skeleton: a root, a two-bone arm along +X and a bolt."""
    s = g.Skeleton("models/test/arm")
    s.bone("root", None, (0, 0, 0))
    s.bone("upper", "root", (0, 0, 10))
    s.bone("lower", "upper", (8, 0, 10))
    s.bone("*tip", "lower", (16, 0, 10), g.axes((0, 1, 0), (-1, 0, 0), (0, 0, 1)), bolt=True)
    s.bone("other", "root", (0, 5, 0))
    return s


class SkeletonFile(unittest.TestCase):
    def test_bones_are_looked_up_by_name(self):
        s = arm()
        self.assertEqual([s.index(n) for n in ("root", "upper", "lower", "*tip", "other")], [0, 1, 2, 3, 4])
        self.assertEqual(s.position("lower"), (8.0, 0.0, 10.0))
        with self.assertRaises(AssertionError):
            s.bone("upper", "root", (0, 0, 0))       # a name twice
        with self.assertRaises(KeyError):
            s.bone("orphan", "nobody", (0, 0, 0))    # parents come first

    def test_poses(self):
        s = arm()
        rest = g.Pose()
        close(self, s.joint(rest, "lower"), (8, 0, 10))
        # the elbow bends by 90 degrees: what is beyond it swings round it
        bent = g.Pose()
        bent.rel["lower"] = g.rot_z(90.0)
        close(self, s.joint(bent, "lower"), (8, 0, 10))
        close(self, s.joint(bent, "*tip"), (8, 8, 10))
        # an absolute rotation is not added to the parent's
        both = g.Pose()
        both.rel["upper"] = g.rot_z(90.0)
        both.abs["lower"] = g.rot_z(180.0)
        close(self, s.joint(both, "lower"), (0, 8, 10))
        close(self, s.joint(both, "*tip"), (-8, 8, 10))
        # unposed bones follow their parent; others are not touched
        moved = g.Pose()
        moved.rel["upper"] = g.rot_y(-90.0)
        moved.offset["upper"] = (0.0, 0.0, 2.0)
        close(self, s.joint(moved, "*tip"), (0, 0, 28))
        close(self, s.joint(moved, "other"), (0, 5, 0))

    def test_file_layout(self):
        s = arm()
        s.add_frame(g.Pose())
        data = s.write()
        gla = Gla(data)
        self.assertEqual((gla.ident, gla.version, gla.name), (b"2LGA", 6, "models/test/arm"))
        self.assertEqual(gla.scale, 1.0)
        self.assertEqual((gla.num_frames, gla.num_bones), (1, 5))
        self.assertEqual(gla.ofs_skel, gla.header_size)
        self.assertEqual(gla.ofs_end, len(data))
        self.assertEqual(len(data) % 4, 0)
        self.assertEqual(gla.ofs_frames % 4, 0)
        self.assertEqual(gla.ofs_pool % 4, 0)
        self.assertEqual([b["name"] for b in gla.bones], ["root", "upper", "lower", "*tip", "other"])
        self.assertEqual([b["parent"] for b in gla.bones], [-1, 0, 1, 2, 0])
        self.assertEqual([b["children"] for b in gla.bones], [[1, 4], [2], [3], [], []])
        # only bolts are flagged "always transform"
        self.assertEqual([b["flags"] for b in gla.bones], [0, 0, 0, 1, 0])

    def test_base_pose(self):
        s = arm()
        s.add_frame(g.Pose())
        gla = Gla(s.write())
        tip = gla.bones[gla.bone_index("*tip")]
        self.assertEqual([row[3] for row in tip["base"]], [16.0, 0.0, 10.0])
        close(self, rotation_of(tip["base"]), g.axes((0, 1, 0), (-1, 0, 0), (0, 0, 1)))
        for bone in gla.bones:
            base = (rotation_of(bone["base"]), tuple(row[3] for row in bone["base"]))
            inverse = (rotation_of(bone["inverse"]), tuple(row[3] for row in bone["inverse"]))
            close(self, g.xf_mul(base, inverse), g.XF_IDENTITY)

    def test_frames_read_back_as_posed(self):
        s = arm()
        rest = g.Pose()
        bent = g.Pose()
        bent.rel["lower"] = g.rot_z(90.0)
        bent.offset["root"] = (1.0, -2.0, 3.5)
        s.add_frame(rest)
        self.assertEqual(s.add_frame(bent), 1)
        s.add_frame(rest)
        gla = Gla(s.write())
        self.assertEqual(gla.num_frames, 3)

        for frame, pose in enumerate((rest, bent, rest)):
            # final[bone] = final[parent] * frame[bone], as the engine does it
            final = []
            for index, bone in enumerate(gla.bones):
                m = gla.matrix(frame, index)
                xf = (rotation_of(m), tuple(row[3] for row in m))
                final.append(g.xf_mul(final[bone["parent"]], xf) if bone["parent"] >= 0 else xf)
            for index, bone in enumerate(s.bones):
                close(self, g.xf_point(final[index], bone.position), s.joint(pose, bone.name), places=2)

        # identical matrices are stored once: the rest pose is all identities
        self.assertEqual({gla.pool_index(0, b) for b in range(5)}, {gla.pool_index(0, 0)})
        self.assertEqual([gla.pool_index(2, b) for b in range(5)], [gla.pool_index(0, b) for b in range(5)])
        self.assertEqual(gla.pool_size(), 3)        # identity, the moved root, the bent elbow
        self.assertEqual({gla.pool_index(f, b) for f in range(3) for b in range(5)}, {0, 1, 2})

    def test_model_space(self):
        """A skeleton authored facing +X is written out turned."""
        turn = g.rot_z(-90.0)
        s = g.Skeleton("models/test/turned", turn)
        s.bone("root", None, (0, 0, 0))
        s.bone("hand", "root", (10, 0, 0))
        pose = g.Pose()
        pose.rel["root"] = g.rot_x(90.0)       # about the authoring X axis
        pose.offset["root"] = (3.0, 0.0, 0.0)
        s.add_frame(pose)
        gla = Gla(s.write())
        self.assertEqual([round(row[3], 4) for row in gla.bones[1]["base"]], [0.0, -10.0, 0.0])
        m = gla.matrix(0, 0)
        close(self, rotation_of(m), g.rot_y(-90.0), places=3)     # X became -Y
        close(self, [row[3] for row in m], (0.0, -3.0, 0.0), places=2)

    def test_translation_precision_and_range(self):
        close(self, uncompress_bone(b"".join(
            v.to_bytes(2, "little") for v in (3 * 16383, 2 * 16383, 2 * 16383, 2 * 16383, 512 * 64, 0, 65535))),
            ((1, 0, 0, 0), (0, 1, 0, -512), (0, 0, 1, 65535 / 64 - 512)))
        s = g.Skeleton("models/test/far")
        s.bone("root", None, (0, 0, 0))
        for offset in ((0.0, 0.0, 0.0), (100.25, -300.5, 7.015625), (9999.0, -9999.0, 0.0)):
            pose = g.Pose()
            pose.offset["root"] = offset
            s.add_frame(pose)
        gla = Gla(s.write())
        close(self, [row[3] for row in gla.matrix(1, 0)], (100.25, -300.5, 7.015625))
        # out of range values stop at the limits of the format
        close(self, [row[3] for row in gla.matrix(2, 0)], (65535 / 64 - 512, -512.0, 0.0))

    def test_needs_a_frame_and_short_names(self):
        with self.assertRaises(AssertionError):
            arm().write()
        s = g.Skeleton("models/test/" + "x" * 60)
        s.bone("root", None, (0, 0, 0))
        s.add_frame(g.Pose())
        with self.assertRaises(AssertionError):
            s.write()


class MeshFile(unittest.TestCase):
    def mesh(self):
        s = arm()
        s.add_frame(g.Pose())
        m = g.Mesh("models/test/arm.glm", s)
        upper = m.surface("upper_arm", "models/test/skin")
        upper.add(g.box((0, -1, 9), (8, 1, 11)), "upper")
        lower = m.surface("lower_arm", "models/test/cloth")
        lower.add(g.box((8, -1, 9), (16, 1, 11)),
                  lambda p: "lower" if p[0] > 12 else (("upper", 0.25), ("lower", 0.75)))
        return s, m

    def test_file_layout(self):
        s, m = self.mesh()
        data = m.write()
        glm = Glm(data)
        self.assertEqual((glm.ident, glm.version), (b"2LGM", 6))
        self.assertEqual((glm.name, glm.anim_name), ("models/test/arm.glm", "models/test/arm"))
        self.assertEqual((glm.num_bones, glm.num_lods, glm.num_surfaces), (5, 1, 2))
        self.assertEqual(glm.ofs_end, len(data))
        self.assertEqual([h["name"] for h in glm.hierarchy], ["upper_arm", "lower_arm"])
        self.assertEqual([h["shader"] for h in glm.hierarchy], ["models/test/skin", "models/test/cloth"])
        # the first surface is the root, the others its children
        self.assertEqual([h["parent"] for h in glm.hierarchy], [-1, 0])
        self.assertEqual([h["children"] for h in glm.hierarchy], [[1], []])
        self.assertEqual(glm.hierarchy_in_order, glm.hierarchy)
        self.assertEqual(glm.hierarchy_end, glm.ofs_lods)
        self.assertEqual(m.skin(), "upper_arm,models/test/skin\nlower_arm,models/test/cloth\n")

        at = glm.ofs_lods + 4 + 4 * glm.num_surfaces
        for index, surface in enumerate(glm.lods[0]):
            self.assertEqual(surface["at"], at)
            self.assertEqual(surface["index"], index)
            self.assertEqual(surface["at"] + surface["ofs_header"], 0)    # points back at the file header
            self.assertEqual(surface["ofs_tris"], 40)
            self.assertEqual(surface["ofs_verts"], 40 + 12 * len(surface["tris"]))
            self.assertEqual(surface["ofs_refs"], surface["ofs_verts"] + (32 + 8) * len(surface["verts"]))
            self.assertEqual(surface["size"], surface["ofs_refs"] + 4 * len(surface["refs"]))
            at += surface["size"]
        self.assertEqual(at, len(data))

    def test_geometry_and_weights(self):
        s, m = self.mesh()
        upper, lower = Glm(m.write()).lods[0]
        self.assertEqual((len(upper["verts"]), len(upper["tris"])), (24, 12))
        self.assertEqual(upper["refs"], [s.index("upper")])
        self.assertEqual(sorted(lower["refs"]), [s.index("upper"), s.index("lower")])   # each bone once
        for surface in (upper, lower):
            for tri in surface["tris"]:
                self.assertTrue(all(0 <= i < len(surface["verts"]) for i in tri))
        xs = sorted({v["position"][0] for v in lower["verts"]})
        self.assertEqual(xs, [8.0, 16.0])
        for vert in lower["verts"]:
            self.assertAlmostEqual(g.length(vert["normal"]), 1.0, places=5)
            self.assertAlmostEqual(sum(w for _ref, w in vert["weights"]), 1.0, places=6)
            bones = {lower["refs"][ref]: weight for ref, weight in vert["weights"]}
            if vert["position"][0] > 12:
                self.assertEqual(bones, {s.index("lower"): 1.0})
            else:
                # heaviest first, to a thousandth
                self.assertEqual([lower["refs"][ref] for ref, _w in vert["weights"]], [s.index("lower"), s.index("upper")])
                self.assertAlmostEqual(bones[s.index("lower")], 0.75, places=3)
                self.assertAlmostEqual(bones[s.index("upper")], 0.25, places=3)
        self.assertEqual({v["uv"] for v in upper["verts"]}, {(0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0)})

    def test_weights(self):
        s = arm()
        surface = g.Surface("s", "shader")
        point = ([((0.0, 0.0, 0.0), (0.0, 0.0, 2.0), (0.0, 0.0))], [])
        # normalised, the heaviest four kept, negligible ones dropped
        surface.add(point, (("root", 2.0), ("upper", 6.0)))
        self.assertEqual(surface.verts[0][3], (("upper", 0.75), ("root", 0.25)))
        surface.add(point, (("root", 5.0), ("upper", 4.0), ("lower", 3.0), ("*tip", 2.0), ("other", 1.0), ("x", 0.0)))
        self.assertEqual([b for b, _w in surface.verts[1][3]], ["root", "upper", "lower", "*tip"])
        self.assertAlmostEqual(sum(w for _b, w in surface.verts[1][3]), 1.0)
        # a transform moves positions and turns normals; triangles index the new vertices
        surface.add(([((1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0))] * 3, [(0, 1, 2)]), "root",
                    (g.rot_z(90.0), (0.0, 0.0, 5.0)))
        close(self, surface.verts[2][0], (0.0, 1.0, 5.0))
        close(self, surface.verts[2][1], (0.0, 1.0, 0.0))
        close(self, surface.verts[0][1], (0.0, 0.0, 1.0))
        self.assertEqual(surface.tris, [(2, 3, 4)])

    def test_four_weights_survive_the_packing(self):
        s = arm()
        s.add_frame(g.Pose())
        m = g.Mesh("models/test/w.glm", s)
        weights = (("root", 0.4), ("upper", 0.3), ("lower", 0.2), ("other", 0.1))
        m.surface("s", "shader").add(([((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0))] * 3, [(0, 1, 2)]), weights)
        surface = Glm(m.write()).lods[0][0]
        read = {s.bones[surface["refs"][ref]].name: weight for ref, weight in surface["verts"][0]["weights"]}
        self.assertEqual(set(read), {"root", "upper", "lower", "other"})
        for bone, weight in weights:
            self.assertAlmostEqual(read[bone], weight, places=2)

    def test_limits(self):
        s = arm()
        s.add_frame(g.Pose())
        with self.assertRaises(AssertionError):
            g.Mesh("models/test/empty.glm", s).write()
        surface = g.Surface("big", "shader")
        strip = ([((float(i), 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0)) for i in range(600)], [])
        surface.add(strip, "root")
        with self.assertRaises(AssertionError):
            surface.add(strip, "root")                # more than the engine's 1000 a surface
        m = g.Mesh("models/test/unknown.glm", s)
        m.surface("s", "shader").add(g.box((0, 0, 0), (1, 1, 1)), "no_such_bone")
        with self.assertRaises(KeyError):
            m.write()

    def test_too_many_bones_on_a_surface(self):
        s = g.Skeleton("models/test/many")
        s.bone("b0", None, (0, 0, 0))
        for i in range(1, 40):
            s.bone("b%d" % i, "b0", (i, 0, 0))
        s.add_frame(g.Pose())
        m = g.Mesh("models/test/many.glm", s)
        surface = m.surface("s", "shader")
        for i in range(33):
            surface.add(([((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0))], []), "b%d" % i)
        with self.assertRaises(AssertionError):
            m.write()


class Primitives(unittest.TestCase):
    def test_box(self):
        verts, tris = g.box((-1, -2, -3), (1, 2, 3), uv=(0.25, 0.5, 0.75, 1.0))
        self.assertEqual((len(verts), len(tris)), (24, 12))
        for position, normal, uv in verts:
            # every corner belongs to the face its normal names
            axis = [abs(n) for n in normal].index(1)
            self.assertEqual(position[axis], normal[axis] * (1, 2, 3)[axis])
            self.assertIn(uv, {(0.25, 0.5), (0.25, 1.0), (0.75, 0.5), (0.75, 1.0)})
        # clockwise seen from outside, which the renderer takes as the front
        self.assertAlmostEqual(outward_volume((verts, tris)), -6.0 * (2 * 4 * 6))

    def test_lathe(self):
        verts, tris = g.lathe([(2.0, 0.0), (2.0, 5.0)], segments=8, cap_bottom=True, cap_top=True)
        self.assertEqual(len(verts), 2 * 9 + 2 * (1 + 9))
        self.assertEqual(len(tris), 8 * 2 + 8 + 8)
        for position, normal, _uv in verts[:18]:
            self.assertAlmostEqual(math.hypot(position[0], position[1]), 2.0)
            close(self, normal, (position[0] / 2.0, position[1] / 2.0, 0.0))
        self.assertEqual({v[1] for v in verts[18:28]}, {(0.0, 0.0, -1.0)})
        self.assertEqual({v[1] for v in verts[28:]}, {(0.0, 0.0, 1.0)})
        # closed and facing out like the box: an 8-sided prism of radius 2
        area = 8 * 0.5 * 2.0 * 2.0 * math.sin(2 * math.pi / 8)
        self.assertAlmostEqual(outward_volume((verts, tris)), -6.0 * area * 5.0)
        # u runs round once, v from the bottom of the texture at the bottom
        self.assertEqual(verts[0][2], (0.0, 1.0))
        self.assertEqual(verts[8][2], (1.0, 1.0))
        self.assertEqual(verts[9][2], (0.0, 0.0))

    def test_lathe_without_caps_and_cones(self):
        verts, tris = g.lathe([(3.0, 0.0), (0.0, 4.0)], segments=6, cap_bottom=True, cap_top=True)
        # a cap of no radius is left out
        self.assertEqual(len(verts), 2 * 7 + 1 + 7)
        # a cone's normals lean up by the slope of its side
        close(self, verts[0][1], (0.8, 0.0, 0.6))
        open_verts, open_tris = g.lathe([(1.0, 0.0), (1.0, 1.0), (1.0, 2.0)], segments=5)
        self.assertEqual((len(open_verts), len(open_tris)), (18, 20))
        # a profile of one point has no slope: straight out
        self.assertEqual(g.lathe([(1.0, 0.0)], segments=4)[0][0][1], (1.0, 0.0, 0.0))

    def test_sphere(self):
        verts, tris = g.sphere(2.5, segments=12, rings=8)
        for position, normal, _uv in verts:
            self.assertAlmostEqual(g.length(position), 2.5)
        self.assertAlmostEqual(min(v[0][2] for v in verts), -2.5)
        self.assertAlmostEqual(max(v[0][2] for v in verts), 2.5)
        volume = -outward_volume((verts, tris)) / 6.0
        self.assertTrue(0.85 * 4 / 3 * math.pi * 2.5 ** 3 < volume < 4 / 3 * math.pi * 2.5 ** 3, volume)
        squashed = g.sphere(2.0, squash=0.5)[0]
        self.assertAlmostEqual(max(v[0][2] for v in squashed), 1.0)

    def test_along_and_limb(self):
        for start, end in (((1.0, 2.0, 3.0), (1.0, 2.0, 9.0)), ((0.0, 0.0, 0.0), (5.0, 0.0, 0.0)),
                           ((2.0, 1.0, 0.0), (-3.0, 4.0, 6.0))):
            xf = g.along(start, end)
            close(self, g.xf_point(xf, (0.0, 0.0, 0.0)), start)
            close(self, g.xf_point(xf, (0.0, 0.0, g.length(g.sub(end, start)))), end)
            close(self, g.mat_mul(xf[0], g.transpose(xf[0])), g.IDENTITY)
            # not mirrored: the geometry keeps facing out
            close(self, g.cross(g.mat_vec(xf[0], (1, 0, 0)), g.mat_vec(xf[0], (0, 1, 0))), g.mat_vec(xf[0], (0, 0, 1)))
        geometry, transform = g.limb((0.0, 0.0, 0.0), (0.0, 6.0, 8.0), 1.0, 0.5, segments=6, bulge=0.25)
        zs = sorted({round(v[0][2], 6) for v in geometry[0]})
        self.assertEqual(zs, [0.0, 5.0, 10.0])
        radii = {round(v[0][2], 6): round(math.hypot(v[0][0], v[0][1]), 6) for v in geometry[0] if v[0][0] or v[0][1]}
        self.assertEqual(radii, {0.0: 1.0, 5.0: 1.0, 10.0: 0.5})
        self.assertLess(outward_volume(geometry), 0.0)
        close(self, g.xf_point(transform, (0.0, 0.0, 10.0)), (0.0, 6.0, 8.0))


if __name__ == "__main__":
    unittest.main()
