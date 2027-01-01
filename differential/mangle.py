#!/usr/bin/env python3
"""Breaks scripts of the differential test: `mangle.py SEED < corpus | differential replay` tells what the Rust VM makes of them.

The generator writes what an SDK and a runtime do that keep the rules. This has steps left out, repeated, swapped or borrowed from
another script, frames with flipped bits, other types and lengths, and the numbers at the edges.
"""
import random, re, struct, sys

EDGES = ["0", "1", "2", "999", "1000", "4294967295", "4294967296", "9223372036854775807", "18446744073709551615", "18446744073709551616",
         "99999999999999999999999"]
TYPES = [0x0007, 0x0008, 0x0300, 0x0400, 0x040C, 0x0411, 0x0415, 0x8002, 0x800C, 0x800D, 0x800E, 0x8011, 0xFBFF]
# What each part of the first line can be: see `new_vm`.
CONFIG = [["7", "8", "9"], ["0", "1", "2", "3"], ["0", "1"], ["0", "1", "2"], ["0", "1", "2"], ["0", "1"]]


def scripts(text):
    """Without the answers."""
    found = []
    for block in text.split("\n\n"):
        lines = [line for line in block.split("\n") if line and not line.startswith(("= ", "> "))]
        if lines and lines[0].startswith("new "): found.append(lines)
    return found


def frames(data):
    found, at = [], 0
    while at + 8 <= len(data):
        end = at + 8 + struct.unpack(">I", data[at + 4:at + 8])[0]
        if end > len(data): break
        found.append(data[at:end])
        at = end
    return found + ([data[at:]] if at < len(data) else [])


def with_length(frame):
    frame[4:8] = struct.pack(">I", len(frame) - 8)
    return frame


def bend(draw, frame):
    """One frame, with something wrong in it."""
    frame = bytearray(frame)
    if len(frame) < 9: return bytes(frame + b"\0")
    at, kind = draw.randrange(8, len(frame)), draw.randrange(6)
    if kind == 0: frame[at] ^= 1 << draw.randrange(8)
    if kind == 1: frame[at] = draw.choice([0, 1, 0x7F, 0x80, 0xFF])
    if kind == 2: frame[2:4] = draw.randbytes(2)
    if kind == 3: frame[0:2] = struct.pack(">H", draw.choice(TYPES))
    if kind == 4:
        del frame[at]
        with_length(frame)
    if kind == 5:
        frame += bytes([draw.choice([0x08, 0x10, 0x22, 0x2A, 0x32, 0x58]), draw.randrange(3)])
        with_length(frame)
    return bytes(frame)


def shuffle_input(draw, step):
    found = frames(bytes.fromhex(step[3:]))
    at, other, kind = draw.randrange(len(found)), draw.randrange(len(found)), draw.random()
    if kind < 0.5: found[at] = bend(draw, found[at])
    elif kind < 0.65: del found[at]
    elif kind < 0.8: found.insert(at, found[at])
    else: found[at], found[other] = found[other], found[at]
    return "in " + (b"".join(found).hex() or "-")


def other_number(draw, step):
    words = step.split(" ")
    if words[0] not in ("sleep", "prop", "take", "await", "done", "etake", "send"): return step
    at = draw.randrange(1, len(words))
    # A payload is in hex, two digits for a byte, and half a byte is nothing that the two readers of these scripts agree on.
    if words[at].startswith("s:") or (words[0] == "send" and at == 9): return step
    numbers = re.findall(r"\d+", words[at])
    if not numbers: return step
    old = draw.choice(numbers)
    # Handles are small, and the first ones are reserved.
    new = draw.choice(EDGES) if words[0] in ("sleep", "prop", "send") else str(draw.choice([1, *range(16, 25), int(old) + 1, max(0, int(old) - 1)]))
    words[at] = words[at].replace(old, new, 1)
    return " ".join(words)


def in_pieces(draw, steps):
    """The same bytes, in other chunks."""
    for step in steps:
        if not is_input(step): yield step; continue
        data = bytes.fromhex(step[3:])
        while data:
            size = draw.choice([1, 2, 3, 7, 8, 9, draw.randrange(1, len(data) + 1), len(data)])
            yield "in " + data[:size].hex()
            data = data[size:]


def is_input(step): return step.startswith("in ") and step != "in -"


def mangled(draw, script, steps_of_all):
    config, steps = script[0].split(" "), script[1:]
    if draw.randrange(4) == 0: return [script[0], *in_pieces(draw, steps)]
    for _ in range(draw.randrange(1, 4)):
        if not steps: break
        at, kind = draw.randrange(len(steps)), draw.randrange(9)
        if kind == 0: del steps[at]
        elif kind == 1: steps.insert(at, steps[at])
        elif kind == 2: steps.insert(at, draw.choice(steps_of_all))
        elif kind == 3: steps[at - 1], steps[at] = steps[at], steps[at - 1]
        elif kind == 4: steps[at] = other_number(draw, steps[at])
        elif kind == 7: steps.insert(at, "close")
        elif kind == 8:
            part = draw.randrange(len(CONFIG))
            config[part + 1] = draw.choice(CONFIG[part])
        elif is_input(steps[at]): steps[at] = shuffle_input(draw, steps[at])
    return [" ".join(config), *steps]


if __name__ == "__main__":
    draw = random.Random(int(sys.argv[1]))
    found = scripts(sys.stdin.read())
    steps_of_all = [step for script in found for step in script[1:]]
    for script in found: print("\n".join(mangled(draw, script, steps_of_all)) + "\n")
