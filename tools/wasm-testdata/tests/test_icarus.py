"""Tests of the ICARUS script writer (ttd/icarus.py)."""
import os
import re
import struct
import unittest

from ttd import icarus

CODE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "code")


def engine_enums():
    """Names and values of the enums in the engine's ICARUS header."""
    values, inside, last = {}, False, -1
    with open(os.path.join(CODE, "icarus", "IcarusImplementation.h"), encoding="latin-1") as f:
        for line in f:
            line = line.split("//")[0].strip()
            if re.match(r"^enum\b", line):
                inside, last = True, -1
            elif inside and line.startswith("}"):
                inside = False
            elif inside:
                match = re.match(r"^([A-Z][A-Z0-9_]*)\s*(?:=\s*([-\w]+))?\s*,?$", line)
                if match:
                    name, assigned = match.groups()
                    if assigned is not None:
                        last = values[assigned] if assigned in values else int(assigned, 0)
                    else:
                        last += 1
                    values[name] = last
    return values


def read_script(data):
    """The file as CBlockStream reads it: a header, then blocks of members."""
    header, version = data[:4], struct.unpack_from("<f", data, 4)[0]
    blocks, at = [], 8
    while at < len(data):
        command, count, flags = struct.unpack_from("<iiB", data, at)
        at += 9
        members = []
        for _ in range(count):
            token, size = struct.unpack_from("<ii", data, at)
            members.append((token, data[at + 8:at + 8 + size]))
            at += 8 + size
        blocks.append((command, flags, members))
    assert at == len(data)
    return header, version, blocks


class Icarus(unittest.TestCase):
    def test_ids_are_the_engines(self):
        enums = engine_enums()
        self.assertEqual(icarus.TK_STRING, enums["TK_STRING"])
        self.assertEqual(icarus.TK_FLOAT, enums["TK_FLOAT"])
        self.assertEqual(icarus.ID_WAIT, enums["ID_WAIT"])
        self.assertEqual(icarus.ID_SET, enums["ID_SET"])

    def test_version_is_the_engines(self):
        with open(os.path.join(CODE, "icarus", "BlockStream.cpp"), encoding="latin-1") as f:
            source = f.read()
        version = float(re.search(r"s_IBI_VERSION\s*=\s*([0-9.]+)f", source).group(1))
        self.assertEqual(icarus.VERSION, version)
        self.assertIn('s_IBI_HEADER_ID\t\t\t= "IBI"', source)

    def test_script_reads_back(self):
        data = icarus.compile_script([icarus.wait(250.0), icarus.set_("SET_CHASE_ENEMIES", "true")])
        header, version, blocks = read_script(data)
        self.assertEqual(header, b"IBI\0")
        self.assertAlmostEqual(version, 1.57, places=5)
        self.assertEqual(len(blocks), 2)

        command, flags, members = blocks[0]
        self.assertEqual((command, flags), (icarus.ID_WAIT, 0))
        self.assertEqual(members, [(icarus.TK_FLOAT, struct.pack("<f", 250.0))])

        command, flags, members = blocks[1]
        self.assertEqual((command, flags), (icarus.ID_SET, 0))
        # strings carry their terminator, and their size counts it
        self.assertEqual(members, [(icarus.TK_STRING, b"SET_CHASE_ENEMIES\0"), (icarus.TK_STRING, b"true\0")])

    def test_empty_script_is_only_a_header(self):
        self.assertEqual(icarus.compile_script([]), b"IBI\0" + struct.pack("<f", 1.57))

    def test_text_has_to_be_ascii(self):
        with self.assertRaises(UnicodeEncodeError):
            icarus.set_("SET_X", "caf\u00e9")

    def test_the_levels_script_sets_something_the_game_knows(self):
        with open(os.path.join(CODE, "game", "Q3_Interface.cpp"), encoding="latin-1") as f:
            self.assertIn("ENUM2STRING(SET_CHASE_ENEMIES)", f.read())


if __name__ == "__main__":
    unittest.main()
