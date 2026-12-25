"""Writer for Ghoul2 models: .gla (skeleton + animation) and .glm (skinned mesh).

Layouts follow code/rd-common/mdx_format.h (version 6 of both formats).

Conventions used by the engine, which this module follows:

* A bone's per-frame matrix is a delta in model space: with every bone at
  identity the mesh is in its base pose, and
      final[bone] = final[parent] * frame[bone]
  transforms base-pose vertices to their animated positions.
* An attachment point ("bolt") on a bone is final[bone] * basePose[bone], so
  the base pose matrix is what gives a bolt its position and axes.
* Per-frame matrices are stored as a quaternion and a translation packed in
  14 bytes; frames index into a shared pool of those.

Matrices here are (rotation, translation): a 3x3 tuple of rows and a vector.
"""
import math
import struct

IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
ZERO = (0.0, 0.0, 0.0)

MAX_QPATH = 64
BONE_ALWAYS_TRANSFORM = 1
MAX_SURFACE_VERTS = 1000
MAX_BONE_REFS = 32


# ------------------------------------------------------------------- vectors

def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def length(a):
    return math.sqrt(dot(a, a))


def normalize(a):
    n = length(a)
    return scale(a, 1.0 / n) if n > 1e-9 else (1.0, 0.0, 0.0)


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


# ------------------------------------------------------------------ rotations

def mat_mul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def mat_vec(m, v):
    return (dot(m[0], v), dot(m[1], v), dot(m[2], v))


def transpose(m):
    return tuple(tuple(m[j][i] for j in range(3)) for i in range(3))


def rot_axis(axis, degrees):
    x, y, z = normalize(axis)
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    t = 1.0 - c
    return ((t * x * x + c, t * x * y - s * z, t * x * z + s * y),
            (t * x * y + s * z, t * y * y + c, t * y * z - s * x),
            (t * x * z - s * y, t * y * z + s * x, t * z * z + c))


def rot_x(degrees):
    return rot_axis((1, 0, 0), degrees)


def rot_y(degrees):
    return rot_axis((0, 1, 0), degrees)


def rot_z(degrees):
    return rot_axis((0, 0, 1), degrees)


def axes(x, y, z):
    """Rotation whose columns are the given (orthonormal) axis vectors."""
    return ((x[0], y[0], z[0]), (x[1], y[1], z[1]), (x[2], y[2], z[2]))


def look(x_dir, z_hint):
    """Rotation taking +X to x_dir and +Z as close to z_hint as possible."""
    x = normalize(x_dir)
    z = sub(z_hint, scale(x, dot(z_hint, x)))
    if length(z) < 1e-6:
        z = cross(x, (0.0, 1.0, 0.0)) if abs(x[1]) < 0.9 else cross(x, (1.0, 0.0, 0.0))
    z = normalize(z)
    return axes(x, cross(z, x), z)


def quaternion(m):
    """Rotation matrix to (w, x, y, z) with w >= 0."""
    trace = m[0][0] + m[1][1] + m[2][2]
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        q = (0.25 * s, (m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s)
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2.0
        q = ((m[2][1] - m[1][2]) / s, 0.25 * s, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s)
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2.0
        q = ((m[0][2] - m[2][0]) / s, (m[0][1] + m[1][0]) / s, 0.25 * s, (m[1][2] + m[2][1]) / s)
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2.0
        q = ((m[1][0] - m[0][1]) / s, (m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, 0.25 * s)
    n = math.sqrt(sum(c * c for c in q))
    q = tuple(c / n for c in q)
    return tuple(-c for c in q) if q[0] < 0 else q


def slerp_rot(a, b, t):
    """Interpolates between two rotation matrices along the shortest arc."""
    delta = mat_mul(transpose(a), b)
    w, x, y, z = quaternion(delta)
    angle = 2.0 * math.degrees(math.acos(max(-1.0, min(1.0, w))))
    if angle < 1e-4:
        return a
    return mat_mul(a, rot_axis((x, y, z), angle * t))


# -------------------------------------------------------------------- affine

def xf_mul(a, b):
    return (mat_mul(a[0], b[0]), add(mat_vec(a[0], b[1]), a[1]))


def xf_inv(a):
    rt = transpose(a[0])
    return (rt, scale(mat_vec(rt, a[1]), -1.0))


def xf_point(a, p):
    return add(mat_vec(a[0], p), a[1])


def xf_about(rotation, pivot, offset=ZERO):
    """Rotate about `pivot`, then translate by `offset`."""
    return (rotation, add(sub(pivot, mat_vec(rotation, pivot)), offset))


XF_IDENTITY = (IDENTITY, ZERO)


def _name(text):
    raw = text.encode("ascii")
    assert len(raw) < MAX_QPATH, text
    return raw.ljust(MAX_QPATH, b"\0")


def _matrix34(xf):
    r, t = xf
    return struct.pack("<12f", r[0][0], r[0][1], r[0][2], t[0], r[1][0], r[1][1], r[1][2], t[1],
                       r[2][0], r[2][1], r[2][2], t[2])


# ------------------------------------------------------------------ skeleton

class Bone:
    def __init__(self, name, parent, position, axes_, flags):
        self.name = name
        self.parent = parent
        self.position = position
        self.axes = axes_
        self.flags = flags
        self.children = []


class Pose:
    """One animation frame.

    rel[bone]     rotation relative to the parent's, in base-pose model axes
    abs[bone]     absolute rotation away from the base pose (overrides rel)
    offset[bone]  extra translation, in the parent's base-pose axes
    Bones that are not mentioned follow their parent rigidly.
    """

    def __init__(self):
        self.rel = {}
        self.abs = {}
        self.offset = {}

    def copy(self):
        p = Pose()
        p.rel, p.abs, p.offset = dict(self.rel), dict(self.abs), dict(self.offset)
        return p


class Skeleton:
    def __init__(self, name, space=IDENTITY):
        self.name = name            # path without extension, e.g. models/players/x/x
        self.space = space          # rotation from the authoring space to the file's model space
        self.bones = []
        self.by_name = {}
        self.frames = []            # list of per-bone frame matrices

    def bone(self, name, parent, position, axes_=IDENTITY, bolt=False):
        """Adds a bone. Parents must be added before their children."""
        index = len(self.bones)
        parent_index = self.by_name[parent] if parent else -1
        self.bones.append(Bone(name, parent_index, tuple(float(c) for c in position), axes_,
                               BONE_ALWAYS_TRANSFORM if bolt else 0))
        if parent_index >= 0:
            self.bones[parent_index].children.append(index)
        assert name not in self.by_name, name
        self.by_name[name] = index
        return index

    def index(self, name):
        return self.by_name[name]

    def position(self, name):
        return self.bones[self.by_name[name]].position

    def solve(self, pose):
        """Returns (absolute rotations, final matrices, frame matrices) for a pose."""
        absolute, final, frame = [], [], []
        for bone in self.bones:
            parent_abs = absolute[bone.parent] if bone.parent >= 0 else IDENTITY
            if bone.name in pose.abs:
                rotation = pose.abs[bone.name]
            else:
                rotation = mat_mul(parent_abs, pose.rel.get(bone.name, IDENTITY))
            relative = mat_mul(transpose(parent_abs), rotation)
            matrix = xf_about(relative, bone.position, pose.offset.get(bone.name, ZERO))
            absolute.append(rotation)
            frame.append(matrix)
            final.append(xf_mul(final[bone.parent], matrix) if bone.parent >= 0 else matrix)
        return absolute, final, frame

    def joint(self, pose, name):
        """Animated position of a bone's joint."""
        _abs, final, _frame = self.solve(pose)
        index = self.by_name[name]
        return xf_point(final[index], self.bones[index].position)

    def add_frame(self, pose):
        self.frames.append(self.solve(pose)[2])
        return len(self.frames) - 1

    def write(self):
        assert self.frames, "a skeleton needs at least one frame"
        count = len(self.bones)

        space, space_inverse = self.space, transpose(self.space)
        skel_offsets, skel_data = [], b""
        for bone in self.bones:
            skel_offsets.append(4 * count + len(skel_data))
            base = (mat_mul(space, bone.axes), mat_vec(space, bone.position))
            skel_data += (_name(bone.name) + struct.pack("<Ii", bone.flags, bone.parent)
                          + _matrix34(base) + _matrix34(xf_inv(base))
                          + struct.pack("<i", len(bone.children))
                          + b"".join(struct.pack("<i", c) for c in bone.children))

        pool, pool_index, frame_data = [], {}, bytearray()
        for frame in self.frames:
            for rotation, translation in frame:
                rotation = mat_mul(mat_mul(space, rotation), space_inverse)
                translation = mat_vec(space, translation)
                packed = struct.pack("<7H", *(
                    [max(0, min(65535, int(round((c + 2.0) * 16383.0)))) for c in quaternion(rotation)]
                    + [max(0, min(65535, int(round((c + 512.0) * 64.0)))) for c in translation]))
                index = pool_index.get(packed)
                if index is None:
                    index = pool_index[packed] = len(pool)
                    pool.append(packed)
                frame_data += bytes((index & 0xFF, (index >> 8) & 0xFF, (index >> 16) & 0xFF))
        while len(frame_data) % 4:
            frame_data.append(0)

        header_size = 100
        ofs_skel = header_size
        ofs_frames = header_size + 4 * count + len(skel_data)
        ofs_pool = ofs_frames + len(frame_data)
        pool_data = b"".join(pool)
        pool_data += b"\0" * (-len(pool_data) % 4)
        ofs_end = ofs_pool + len(pool_data)

        header = (b"2LGA" + struct.pack("<i", 6) + _name(self.name)
                  + struct.pack("<f6i", 1.0, len(self.frames), ofs_frames, count, ofs_pool, ofs_skel, ofs_end))
        assert len(header) == header_size
        return (header + b"".join(struct.pack("<i", o) for o in skel_offsets) + skel_data
                + bytes(frame_data) + pool_data)


# ---------------------------------------------------------------------- mesh

class Surface:
    """Triangles sharing one shader. Vertices carry up to four bone weights."""

    def __init__(self, name, shader):
        self.name = name
        self.shader = shader
        self.verts = []   # (position, normal, (u, v), ((bone name, weight), ...))
        self.tris = []

    def add(self, geometry, weights, transform=XF_IDENTITY):
        """Appends geometry (verts, tris).

        `weights` is a bone name, a list of (bone, weight), or a function of
        the vertex position (after `transform`) returning either.
        """
        verts, tris = geometry
        base = len(self.verts)
        for position, normal, uv in verts:
            position = xf_point(transform, position)
            normal = normalize(mat_vec(transform[0], normal))
            w = weights(position) if callable(weights) else weights
            if isinstance(w, str):
                w = ((w, 1.0),)
            w = sorted(((b, float(x)) for b, x in w if x > 0.001), key=lambda bw: -bw[1])[:4]
            total = sum(x for _b, x in w)
            self.verts.append((position, normal, uv, tuple((b, x / total) for b, x in w)))
        for a, b, c in tris:
            self.tris.append((base + a, base + b, base + c))
        assert len(self.verts) <= MAX_SURFACE_VERTS, "%s: too many vertices" % self.name
        return self


class Mesh:
    def __init__(self, name, skeleton):
        self.name = name            # path with extension, e.g. models/players/x/model.glm
        self.skeleton = skeleton
        self.surfaces = []

    def surface(self, name, shader):
        s = Surface(name, shader)
        self.surfaces.append(s)
        return s

    def skin(self):
        """Contents of a .skin file mapping every surface to its shader."""
        return "".join("%s,%s\n" % (s.name, s.shader) for s in self.surfaces)

    def write(self):
        skeleton, count = self.skeleton, len(self.surfaces)
        assert count, "a mesh needs at least one surface"

        # the first surface is the root of the hierarchy; the rest hang off it
        hierarchy_offsets, hierarchy = [], b""
        for index, surface in enumerate(self.surfaces):
            children = list(range(1, count)) if index == 0 else []
            hierarchy_offsets.append(4 * count + len(hierarchy))
            hierarchy += (_name(surface.name) + struct.pack("<I", 0) + _name(surface.shader)
                          + struct.pack("<3i", 0, -1 if index == 0 else 0, len(children))
                          + b"".join(struct.pack("<i", c) for c in children))

        header_size = 164
        ofs_hierarchy = header_size + 4 * count
        ofs_lods = ofs_hierarchy + len(hierarchy)

        surface_offsets, surface_data = [], b""
        surfaces_start = ofs_lods + 4 + 4 * count
        for index, surface in enumerate(self.surfaces):
            refs = []
            for _p, _n, _uv, weights in surface.verts:
                for bone, _w in weights:
                    bone_index = skeleton.index(bone)
                    if bone_index not in refs:
                        refs.append(bone_index)
            assert len(refs) <= MAX_BONE_REFS, "%s: too many bones" % surface.name

            vert_data, uv_data = b"", b""
            for position, normal, uv, weights in surface.verts:
                position, normal = mat_vec(skeleton.space, position), mat_vec(skeleton.space, normal)
                packed, weight_bytes = (len(weights) - 1) << 30, [0, 0, 0, 0]
                for slot, (bone, weight) in enumerate(weights):
                    packed |= refs.index(skeleton.index(bone)) << (5 * slot)
                    quantised = max(0, min(1023, int(round(weight * 1023.0))))
                    weight_bytes[slot] = quantised & 0xFF
                    packed |= (quantised >> 8) << (20 + 2 * slot)
                vert_data += struct.pack("<6fI4B", *normal, *position, packed, *weight_bytes)
                uv_data += struct.pack("<2f", *uv)
            tri_data = b"".join(struct.pack("<3i", *t) for t in surface.tris)
            ref_data = b"".join(struct.pack("<i", r) for r in refs)

            ofs_tris = 40
            ofs_verts = ofs_tris + len(tri_data)
            ofs_refs = ofs_verts + len(vert_data) + len(uv_data)
            size = ofs_refs + len(ref_data)
            position_in_file = surfaces_start + len(surface_data)
            surface_offsets.append(4 * count + len(surface_data))
            surface_data += (struct.pack("<10i", 0, index, -position_in_file, len(surface.verts), ofs_verts,
                                         len(surface.tris), ofs_tris, len(refs), ofs_refs, size)
                             + tri_data + vert_data + uv_data + ref_data)

        lod = (struct.pack("<i", 4 + 4 * count + len(surface_data))
               + b"".join(struct.pack("<i", o) for o in surface_offsets) + surface_data)
        ofs_end = ofs_lods + len(lod)

        header = (b"2LGM" + struct.pack("<i", 6) + _name(self.name) + _name(skeleton.name)
                  + struct.pack("<7i", 0, len(skeleton.bones), 1, ofs_lods, count, ofs_hierarchy, ofs_end))
        assert len(header) == header_size
        return header + b"".join(struct.pack("<i", o) for o in hierarchy_offsets) + hierarchy + lod


# ---------------------------------------------------------------- primitives
# Geometry is (verts, tris) with verts as (position, normal, uv). Triangles
# are wound clockwise seen from outside, which is what the renderer treats
# as front-facing.

def box(mins, maxs, uv=(0.0, 0.0, 1.0, 1.0)):
    (x0, y0, z0), (x1, y1, z1) = mins, maxs
    u0, v0, u1, v1 = uv
    faces = (
        ((1, 0, 0), ((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1))),
        ((-1, 0, 0), ((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1))),
        ((0, 1, 0), ((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1))),
        ((0, -1, 0), ((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1))),
        ((0, 0, 1), ((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))),
        ((0, 0, -1), ((x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0))),
    )
    verts, tris = [], []
    for normal, corners in faces:
        base = len(verts)
        for corner, st in zip(corners, ((u0, v1), (u1, v1), (u1, v0), (u0, v0))):
            verts.append((corner, normal, st))
        # corners run counter-clockwise seen from outside
        tris += [(base, base + 2, base + 1), (base, base + 3, base + 2)]
    return verts, tris


def lathe(profile, segments=10, uv=(0.0, 0.0, 1.0, 1.0), cap_bottom=False, cap_top=False):
    """Surface of revolution around +Z. `profile` is a list of (radius, z),
    bottom to top. u runs around, v runs from the top (v0) to the bottom (v1).
    """
    u0, v0, u1, v1 = uv
    lengths = [0.0]
    for (r0, z0), (r1, z1) in zip(profile, profile[1:]):
        lengths.append(lengths[-1] + math.hypot(r1 - r0, z1 - z0))
    total = lengths[-1] or 1.0

    verts, tris = [], []
    rows = len(profile)
    for row, (radius, z) in enumerate(profile):
        # slope of the profile around this row gives the normal
        r_prev, z_prev = profile[max(0, row - 1)]
        r_next, z_next = profile[min(rows - 1, row + 1)]
        dr, dz = r_next - r_prev, z_next - z_prev
        for seg in range(segments + 1):
            angle = 2.0 * math.pi * seg / segments
            c, s = math.cos(angle), math.sin(angle)
            normal = normalize((c * dz, s * dz, -dr)) if (dr or dz) else (c, s, 0.0)
            verts.append(((radius * c, radius * s, z), normal,
                          (u0 + (u1 - u0) * seg / segments, v1 + (v0 - v1) * lengths[row] / total)))
    for row in range(rows - 1):
        for seg in range(segments):
            a = row * (segments + 1) + seg
            b, c, d = a + 1, a + segments + 1, a + segments + 2
            tris += [(a, c, b), (b, c, d)]

    def cap(radius, z, normal_z):
        if radius <= 0.0:
            return
        base = len(verts)
        verts.append(((0.0, 0.0, z), (0.0, 0.0, normal_z), ((u0 + u1) / 2, (v0 + v1) / 2)))
        for seg in range(segments + 1):
            angle = 2.0 * math.pi * seg / segments
            verts.append(((radius * math.cos(angle), radius * math.sin(angle), z), (0.0, 0.0, normal_z),
                          ((u0 + u1) / 2 + (u1 - u0) / 2 * math.cos(angle),
                           (v0 + v1) / 2 + (v1 - v0) / 2 * math.sin(angle))))
        for seg in range(segments):
            if normal_z > 0:
                tris.append((base, base + 2 + seg, base + 1 + seg))
            else:
                tris.append((base, base + 1 + seg, base + 2 + seg))

    if cap_bottom:
        cap(profile[0][0], profile[0][1], -1.0)
    if cap_top:
        cap(profile[-1][0], profile[-1][1], 1.0)
    return verts, tris


def sphere(radius, segments=10, rings=6, uv=(0.0, 0.0, 1.0, 1.0), squash=1.0):
    profile = []
    for ring in range(rings + 1):
        angle = -math.pi / 2 + math.pi * ring / rings
        profile.append((max(0.0, radius * math.cos(angle)), radius * squash * math.sin(angle)))
    return lathe(profile, segments, uv)


def along(start, end):
    """Transform placing a lathe's Z axis on the segment start -> end
    (z = 0 at `start`)."""
    direction = normalize(sub(end, start))
    side = cross(direction, (1.0, 0.0, 0.0)) if abs(direction[0]) < 0.9 else cross(direction, (0.0, 1.0, 0.0))
    side = normalize(side)
    return (axes(cross(side, direction), side, direction), start)


def limb(start, end, r_start, r_end, segments=8, uv=(0.0, 0.0, 1.0, 1.0), bulge=0.0):
    """A capped tube between two points, as (geometry, transform)."""
    h = length(sub(end, start))
    profile = [(r_start, 0.0), ((r_start + r_end) / 2 + bulge, h / 2), (r_end, h)]
    return lathe(profile, segments, uv, cap_bottom=True, cap_top=True), along(start, end)
