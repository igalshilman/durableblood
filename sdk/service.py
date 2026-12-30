#!/usr/bin/env python3
"""For who writes a service. Run it from the root of the repository, or as `make new` and `make try`.

    service.py new NAME      a new one in examples/NAME, that compiles, with a test that asks for the first law
    service.py try NAME      checks and tests it, and tells only what matters
    service.py lint [NAME..] what the compiler can't see: names that are taken twice, and functions that no bundle has
"""
import glob, os, re, subprocess, sys

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "template")
DECLARED = re.compile(r"const (\w+): durable\.(State|Awakeable)<.*?> = durable\.\w+ \{(.*?)\}", re.S)
DERIVED = re.compile(r"@derive\(durable\.(Act|ActForever|Service|Exclusive|Shared)\)\s+(?:@.*\s+)*(?:pub |priv )?fn ([\w.]+)\(")
MEMBERS = re.compile(r"(members: \[)(.*?)(\])", re.S)

def members():
    """The names of those the workspace has."""
    return re.findall(r'"examples/(\w+)"', MEMBERS.search(open("workspace.blood").read())[2])

def new(name):
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name): return [f"{name}: a name has small letters, digits and _"]
    if os.path.exists(f"examples/{name}"): return [f"examples/{name} is there already"]
    if os.path.exists(name) or name in ("durable", "restate", "std", "http"): return [f"{name} is the name of something else"]
    os.makedirs(f"examples/{name}")
    title = "".join(part.capitalize() for part in name.split("_"))
    for file in os.listdir(TEMPLATE):
        text = open(os.path.join(TEMPLATE, file)).read()
        with open(f"examples/{name}/{file.replace('NAME', name).removesuffix('.txt')}", "w") as out: out.write(text.replace("NAME", name).replace("TITLE", title))
    text = open("workspace.blood").read()
    with open("workspace.blood", "w") as out: out.write(MEMBERS.sub(lambda m: f'{m[1]}{m[2]}, "examples/{name}"{m[3]}', text, count=1))
    print(f"examples/{name} is there: now `make try NAME={name}`")
    return []

def lint(names):
    found = []
    for name in names or sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob("examples/*/package.blood")):
        files = [p for p in glob.glob(f"examples/{name}/**/*.blood", recursive=True) if not p.endswith(("_tests.blood", "package.blood"))]
        if not files:
            found.append(f"there is no examples/{name}")
            continue
        if name not in members(): found.append(f"workspace.blood: examples/{name} isn't one of the members, so nothing looks at it")
        code = "\n".join(re.sub(r"//.*", "", open(p).read()) for p in files)
        taken = {}
        for const, kind, fields in DECLARED.findall(code):
            service, called = (re.search(rf'{field}: "(.*?)"', fields) for field in ("service", "name"))
            known_as = kind, service and service[1], called and called[1]
            if known_as in taken: found.append(f"examples/{name}: {taken[known_as]} and {const} go by the same name, {called and called[1]!r}")
            taken[known_as] = const
        for kind, function in DERIVED.findall(code):
            layer = f"{function}.Acts" if kind.startswith("Act") else f"{function}.Serves"
            if not re.search(rf"(?<![\w.]){re.escape(layer)}\b", code): found.append(f"examples/{name}: no bundle has {layer}, so nobody does it")
    return found

# What `blood test` says besides.
NOISE = re.compile(r'query-v2|\s*$|  rerun: |blood failure: assert failed in std\.test\.|".*" != ""$|root cause:')
TEST = re.compile(r"\w+\.(.*) \(depth \d+, .*\) \w+$")

def attempt(name):
    found = lint([name])
    if found: return found
    # `blood test` takes long to tell the same, once for each test.
    checked = subprocess.run(["blood", "check", "--all-errors"], capture_output=True, text=True)
    if checked.returncode: return [checked.stdout + checked.stderr]
    ran = subprocess.run(["blood", "test", f"examples/{name}", "--timeout", "60"], capture_output=True, text=True)
    test = ""
    for line in (ran.stdout + ran.stderr).splitlines():
        if TEST.match(line): test = TEST.match(line)[1]
        elif not NOISE.match(line):
            if line.startswith("  fail cases="):
                print(f'\ntest "{test}"')
                line = line.split(": ", 1)[1]
            print(re.sub(r"^sdk/\w+\.blood:\d+: ", "", line))
    if ran.returncode != 0: return [f"examples/{name}: not yet"]
    linted = subprocess.run(["blood", "lint"], capture_output=True, text=True)
    return [line for line in (linted.stdout + linted.stderr).splitlines() if line.startswith((f"examples/{name}/", f"{name}."))]

if __name__ == "__main__":
    command, names = (sys.argv[1:2] or [""])[0], sys.argv[2:]
    if command == "lint": found = lint(names)
    elif command in ("new", "try") and len(names) == 1: found = {"new": new, "try": attempt}[command](names[0])
    else: sys.exit(__doc__)
    for one in found: print(one)
    sys.exit(1 if found else 0)
