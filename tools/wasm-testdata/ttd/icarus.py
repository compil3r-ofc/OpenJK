"""Writer for compiled ICARUS scripts (.IBI).

ICARUS is the game's scripting system. Scripts are written as text and
compiled by a tool that is not part of the game source, so the handful of
commands the test level needs are assembled here directly. The layout is the
one code/icarus/BlockStream.cpp reads: a header, then one block per command,
each a list of typed members.
"""

import struct

VERSION = 1.57

# token and command ids, from the enums in code/icarus/IcarusImplementation.h
TK_STRING = 4
TK_FLOAT = 6
ID_WAIT = 23
ID_SET = 26


def _member(token, data):
    return struct.pack("<ii", token, len(data)) + data


def _string(text):
    return _member(TK_STRING, text.encode("ascii") + b"\0")


def _float(value):
    return _member(TK_FLOAT, struct.pack("<f", value))


def _block(command, members):
    return struct.pack("<iiB", command, len(members), 0) + b"".join(members)


def wait(milliseconds):
    """wait ( <milliseconds> );"""
    return _block(ID_WAIT, [_float(milliseconds)])


def set_(key, value):
    """set ( "<key>", "<value>" );"""
    return _block(ID_SET, [_string(key), _string(value)])


def compile_script(blocks):
    return b"IBI\0" + struct.pack("<f", VERSION) + b"".join(blocks)
