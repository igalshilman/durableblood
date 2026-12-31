#!/usr/bin/env python3
"""Lays out the Blood files, until there is a `blood fmt`: no tabs, no space at the end of a line, one empty line at most, none at either end.

    layout.py           does it
    layout.py --check   tells where it is to be done
"""
import re, subprocess, sys

GENERATED = "restate/pb/"

def laid_out(text):
    lines = [line.replace("\t", "    ").rstrip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n") + "\n"

def main(is_check):
    # New ones as well, but for what git ignores.
    paths = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "*.blood"], capture_output=True, text=True, check=True).stdout.split()
    found = []
    for path in sorted(path for path in set(paths) if not path.startswith(GENERATED)):
        try:
            with open(path, newline="") as file: text = file.read()
        except FileNotFoundError: continue
        wanted = laid_out(text)
        if text != wanted and is_check: found.append(f"{path}: `make fmt` lays it out")
        elif text != wanted:
            with open(path, "w", newline="") as file: file.write(wanted)
            print(path)
    if found: sys.exit("\n".join(found))

main("--check" in sys.argv[1:])
