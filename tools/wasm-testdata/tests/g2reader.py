"""A reader of Ghoul2 files for the tests.

Written from the engine's side of the formats, not from the writer under
test: the structs in code/rd-common/mdx_format.h, the weight accessors there
(G2_GetVertWeights, G2_GetVertBoneIndex, G2_GetVertBoneWeight) and the bone
unpacker MC_UnCompressQuat in code/qcommon/matcomp.cpp.
"""
import struct

MAX_QPATH = 64


def _text(raw):
    return raw.split(b"\0", 1)[0].decode("ascii")


def uncompress_bone(comp):
    """MC_UnCompressQuat: 14 bytes -> 3x4 matrix as three rows of four."""
    w, x, y, z, tx, ty, tz = struct.unpack("<7H", comp)
    w, x, y, z = (c / 16383.0 - 2.0 for c in (w, x, y, z))
    f_tx, f_ty, f_tz = 2.0 * x, 2.0 * y, 2.0 * z
    twx, twy, twz = f_tx * w, f_ty * w, f_tz * w
    txx, txy, txz = f_tx * x, f_ty * x, f_tz * x
    tyy, tyz, tzz = f_ty * y, f_tz * y, f_tz * z
    return (
        (1.0 - (tyy + tzz), txy - twz, txz + twy, tx / 64.0 - 512.0),
        (txy + twz, 1.0 - (txx + tzz), tyz - twx, ty / 64.0 - 512.0),
        (txz - twy, tyz + twx, 1.0 - (txx + tyy), tz / 64.0 - 512.0),
    )


def _rows(values):
    return (tuple(values[0:4]), tuple(values[4:8]), tuple(values[8:12]))


class Gla:
    """mdxaHeader_t and what hangs off it."""

    def __init__(self, data):
        self.data = data
        self.ident, self.version = struct.unpack_from("<4si", data, 0)
        self.name = _text(data[8:8 + MAX_QPATH])
        (self.scale, self.num_frames, self.ofs_frames, self.num_bones, self.ofs_pool,
         self.ofs_skel, self.ofs_end) = struct.unpack_from("<f6i", data, 8 + MAX_QPATH)
        self.header_size = 8 + MAX_QPATH + 28
        self.bones = []
        for index in range(self.num_bones):
            # mdxaSkelOffsets_t follows the header, and its offsets count from itself
            (offset,) = struct.unpack_from("<i", data, self.header_size + 4 * index)
            at = self.header_size + offset
            flags, parent = struct.unpack_from("<Ii", data, at + MAX_QPATH)
            base = _rows(struct.unpack_from("<12f", data, at + MAX_QPATH + 8))
            inverse = _rows(struct.unpack_from("<12f", data, at + MAX_QPATH + 56))
            (count,) = struct.unpack_from("<i", data, at + MAX_QPATH + 104)
            children = struct.unpack_from("<%di" % count, data, at + MAX_QPATH + 108)
            self.bones.append({"name": _text(data[at:at + MAX_QPATH]), "flags": flags, "parent": parent,
                               "base": base, "inverse": inverse, "children": list(children)})

    def pool_index(self, frame, bone):
        at = self.ofs_frames + frame * self.num_bones * 3 + bone * 3
        b = self.data[at:at + 3]
        return (b[2] << 16) + (b[1] << 8) + b[0]

    def pool_size(self):
        return (self.ofs_end - self.ofs_pool) // 14

    def matrix(self, frame, bone):
        at = self.ofs_pool + self.pool_index(frame, bone) * 14
        return uncompress_bone(self.data[at:at + 14])

    def bone_index(self, name):
        return [b["name"] for b in self.bones].index(name)


class Glm:
    """mdxmHeader_t, the surface hierarchy and the surfaces of every LOD."""

    def __init__(self, data):
        self.data = data
        self.ident, self.version = struct.unpack_from("<4si", data, 0)
        self.name = _text(data[8:8 + MAX_QPATH])
        self.anim_name = _text(data[8 + MAX_QPATH:8 + 2 * MAX_QPATH])
        (self.anim_index, self.num_bones, self.num_lods, self.ofs_lods, self.num_surfaces,
         self.ofs_hierarchy, self.ofs_end) = struct.unpack_from("<7i", data, 8 + 2 * MAX_QPATH)
        self.header_size = 8 + 2 * MAX_QPATH + 28

        # The engine gets at the surface hierarchy in two ways. When drawing:
        # through mdxmHierarchyOffsets_t, which follows the header and whose
        # offsets count from itself.
        self.hierarchy = []
        for index in range(self.num_surfaces):
            (offset,) = struct.unpack_from("<i", data, self.header_size + 4 * index)
            self.hierarchy.append(self._hierarchy_entry(self.header_size + offset)[0])
        # When loading: from ofsSurfHierarchy on, one entry after the other.
        self.hierarchy_in_order = []
        at = self.ofs_hierarchy
        for _ in range(self.num_surfaces):
            entry, at = self._hierarchy_entry(at)
            self.hierarchy_in_order.append(entry)
        self.hierarchy_end = at

        self.lods = []
        lod_at = self.ofs_lods
        for _ in range(self.num_lods):
            (lod_end,) = struct.unpack_from("<i", data, lod_at)
            surfaces = []
            for index in range(self.num_surfaces):
                # offsets count from the end of mdxmLOD_t
                (offset,) = struct.unpack_from("<i", data, lod_at + 4 + 4 * index)
                surfaces.append(self._surface(lod_at + 4 + offset))
            self.lods.append(surfaces)
            lod_at += lod_end

    def _hierarchy_entry(self, at):
        data = self.data
        (flags,) = struct.unpack_from("<I", data, at + MAX_QPATH)
        shader = _text(data[at + MAX_QPATH + 4:at + 2 * MAX_QPATH + 4])
        shader_index, parent, count = struct.unpack_from("<3i", data, at + 2 * MAX_QPATH + 4)
        children = struct.unpack_from("<%di" % count, data, at + 2 * MAX_QPATH + 16)
        entry = {"name": _text(data[at:at + MAX_QPATH]), "flags": flags, "shader": shader,
                 "shader_index": shader_index, "parent": parent, "children": list(children)}
        return entry, at + 2 * MAX_QPATH + 16 + 4 * count

    def _surface(self, at):
        data = self.data
        (ident, index, ofs_header, num_verts, ofs_verts, num_tris, ofs_tris, num_refs, ofs_refs,
         ofs_end) = struct.unpack_from("<10i", data, at)
        tris = [struct.unpack_from("<3i", data, at + ofs_tris + 12 * i) for i in range(num_tris)]
        refs = list(struct.unpack_from("<%di" % num_refs, data, at + ofs_refs))
        verts = []
        uv_at = at + ofs_verts + 32 * num_verts
        for i in range(num_verts):
            nx, ny, nz, x, y, z, packed, w0, w1, w2, w3 = struct.unpack_from("<6fI4B", data, at + ofs_verts + 32 * i)
            count = (packed >> 30) + 1
            weights, total = [], 0.0
            for slot in range(count):
                ref = (packed >> (5 * slot)) & 31
                if slot == count - 1:
                    weight = 1.0 - total
                else:
                    raw = (w0, w1, w2, w3)[slot] | ((packed >> (12 + slot * 2)) & 0x300)
                    weight = raw / 1023.0
                    total += weight
                weights.append((ref, weight))
            verts.append({"normal": (nx, ny, nz), "position": (x, y, z), "weights": weights,
                          "uv": struct.unpack_from("<2f", data, uv_at + 8 * i)})
        return {"at": at, "ident": ident, "index": index, "ofs_header": ofs_header, "verts": verts,
                "tris": tris, "refs": refs, "size": ofs_end,
                "ofs_tris": ofs_tris, "ofs_verts": ofs_verts, "ofs_refs": ofs_refs}
