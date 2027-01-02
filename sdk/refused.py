#!/usr/bin/env python3
"""Whether the compiler refuses every function of `sdk/refused`, and says what the text after `//!` has.

It can't be a member of the workspace, where nothing would compile any more: this makes a workspace that has it.
"""
import os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

def main():
    with tempfile.TemporaryDirectory() as where:
        copy = os.path.join(where, "copy")
        shutil.copytree(os.path.dirname(HERE), copy, ignore=shutil.ignore_patterns(".*", "node_modules", "target", "examples", "template", "mutants", "differential", "*_tests.blood", "*.corpus"))
        with open(os.path.join(copy, "workspace.blood")) as workspace: text = workspace.read()
        with open(os.path.join(copy, "workspace.blood"), "w") as workspace:
            workspace.write(re.sub(r"members: \[.*?\]", 'members: ["pulse", "restate", "sdk", "sql", "sdk/refused"]', text, flags=re.S))
        ran = subprocess.run(["blood", "check", "--all-errors"], cwd=copy, capture_output=True, text=True)
    said = ran.stdout + ran.stderr
    # What a deriver refuses is at the `@derive`, and what a function may not do is where it does it.
    told = {line: why for why, line in re.findall(r"rejected derive_attr: (.*) \(in sdk/refused/refused\.blood:(\d+):", said)}
    told.update({line: why for why, line in re.findall(r"rejected service_wiring: (.*) at sdk/refused/refused\.blood:(\d+):", said)})
    told.update({line: why for why, line in re.findall(r"rejected trait_impl: (.*) at expression \d+ \(in sdk/refused/refused\.blood:(\d+):", said)})
    wanted, at = 0, ""
    failed = False
    with open(os.path.join(HERE, "refused", "refused.blood")) as code: lines = code.readlines()
    for number, line in enumerate(lines, 1):
        if line.startswith("@derive"): at = str(number)
        if "//! " not in line: continue
        wanted += 1
        why = line.split("//! ")[1].strip()
        says = told.get(at) or told.get(str(number), "nothing")
        if why not in says:
            print(f"sdk/refused/refused.blood:{number}: the compiler says {says!r}, not {why!r}")
            failed = True
    if failed or not wanted: sys.exit(f"{said}\nsdk/refused: it isn't as told")
    print(f"sdk/refused: {wanted} mistakes, and the compiler refuses each")

main()
