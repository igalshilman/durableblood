#!/usr/bin/env python3
"""For who writes a service. Run it from the root of the repository, or as `make new` and `make try`.

    service.py new NAME      a new one in examples/NAME, that compiles, with a test that asks for the first law
    service.py try NAME      checks and tests it, and tells only what matters
    service.py test DIR..    `blood test` for these, told as `try` does, and what no test of a service gets to
    service.py lint [NAME..] what the compiler can't see: names that are taken twice, and functions that no bundle has
"""
import glob, os, re, subprocess, sys

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "template")
DECLARED = re.compile(r"const (\w+): durable\.(State|Awakeable)<.*?> = durable\.\w+ \{(.*?)\}", re.S)
DERIVED = re.compile(r"@derive\(durable\.(Act|ActForever|Service|Exclusive|Shared)\)\s+(?:@.*\s+)*(?:pub |priv )?fn ([\w.]+)\(([^{]*?(?:needs \{[^}]*\}|\{))")
MEMBERS = re.compile(r"(members: \[)(.*?)(\])", re.S)

def members():
    """The names of those the workspace has."""
    return [os.path.basename(d) for d in re.findall(r'"(examples/\w+|tutorial)"', MEMBERS.search(open("workspace.blood").read())[2])]

def home(name): return name if name == "tutorial" else f"examples/{name}"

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

def sources(name): return [p for p in glob.glob(f"{home(name)}/**/*.blood", recursive=True) if not p.endswith(("_tests.blood", "package.blood"))]

def code_of(name): return "\n".join(re.sub(r"//.*", "", open(p).read()) for p in sources(name))

def lint(names):
    found = []
    for name in names or sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob("examples/*/package.blood") + glob.glob("tutorial/package.blood")):
        if not sources(name):
            found.append(f"there is no {home(name)}")
            continue
        if name not in members(): found.append(f"workspace.blood: {home(name)} isn't one of the members, so nothing looks at it")
        code = code_of(name)
        taken = {}
        for const, kind, fields in DECLARED.findall(code):
            service, called = (re.search(rf'{field}: "(.*?)"', fields) for field in ("service", "name"))
            known_as = kind, service and service[1], called and called[1]
            if known_as in taken: found.append(f"{home(name)}: {taken[known_as]} and {const} go by the same name, {called and called[1]!r}")
            taken[known_as] = const
        for kind, function, _ in DERIVED.findall(code):
            layer = f"{function}.Acts" if kind.startswith("Act") else f"{function}.Serves"
            if not re.search(rf"(?<![\w.])(?:{name}\.\w+\.)?{re.escape(layer)}\b", code): found.append(f"{home(name)}: no bundle has {layer}, so nobody does it")
    return found

TEST = re.compile(r"(\w+)\.(.*) \(depth \d+, .*\) \w+$")
FAILED = re.compile(r"  (fail|timeout) cases=\d+: (.*)")
# What `std.test.fail_msg` says besides its message.
ASSERTED = re.compile(r"blood failure: assert failed in std\.test\.fail_msg\S* \(.*?\)")
MESSAGE = re.compile(r'^"(.*?)"(?:… \(len \d+\))? != ""$(?:\nfirst diff at .*$)?', re.S | re.M)

# What the SDK says for `unreached`, and of a test that passes.
REACHED = re.compile(r"sdk/\w+\.blood:\d+: durable (ran|performed): (.*)")
PASSED = re.compile(r"\s*$|\(\)$|query-v2|  rerun: |  pass cases=|sdk/\w+\.blood:\d+: ")

def once(lines):
    """With `--show-output` all of it is there twice."""
    while lines and not lines[-1]: lines = lines[:-1]
    half = len(lines) // 2
    return lines[:half] if lines[:half] == lines[half + 1:] and not lines[half] else lines

def told(said):
    """What matters in what `blood test` says: for each test that failed its name, and why."""
    test, failure, found = "", None, []
    for line in said.splitlines():
        if REACHED.match(line): continue
        if TEST.match(line): test = TEST.match(line)[2]
        elif FAILED.match(line):
            how, why = FAILED.match(line).groups()
            if how == "timeout": why += ". Make the input smaller, or check twice, with other bounds at 0"
            failure = [f'\ntest "{test}"'] + ([] if REACHED.match(why) else [why])
        elif line.startswith("  rerun: ") and failure:
            why = ASSERTED.sub("", "\n".join(once(failure[1:])))
            # The message comes last, and most of the time after the same with more to it.
            message = MESSAGE.search(why)
            why = MESSAGE.sub("", why).strip() or (message[1] if message else "")
            found.append(failure[0] + "\n" + re.sub(r"^sdk/\w+\.blood:\d+: ", "", why, flags=re.M))
            failure = None
        elif failure: failure.append(line)
        elif not PASSED.match(line): found.append(line)
    return found

def unreached(name, said):
    """The handlers and actions that no story of its tests got to, and requests that no test looked at."""
    package, reached = "", {"ran": set(), "performed": set()}
    for line in said.splitlines():
        if TEST.match(line): package = TEST.match(line)[1]
        elif REACHED.match(line) and package == name: reached[REACHED.match(line)[1]].update(REACHED.match(line)[2].split(", "))
    derived = DERIVED.findall(code_of(name))
    found = [f"{home(name)}: no test gets to {function}" for _, function, _ in derived if function not in reached["ran"]]
    for _, function, signature in derived:
        if "http.Client" in signature and function not in reached["performed"]: found.append(f"{home(name)}: no test looks at what {function} asks the server: `{function}_action.perform(..)`, with `http.Client.Stub`")
    return found

def test(dirs):
    ran = subprocess.run(["blood", "test", *dirs, "--timeout", "60", "--show-output"], capture_output=True, text=True)
    said = ran.stdout + ran.stderr
    for one in told(said): print(one)
    if ran.returncode != 0: return ["not yet"]
    names = {n for d in dirs for n in members() if f"{home(n)}/".startswith(os.path.join(d, ""))}
    return [line for name in sorted(names) for line in unreached(name, said)]

def attempt(name):
    found = lint([name])
    if found: return found
    # `blood test` takes long to tell the same, once for each test.
    checked = subprocess.run(["blood", "check", "--all-errors"], capture_output=True, text=True)
    if checked.returncode: return [checked.stdout + checked.stderr]
    found = test([home(name)])
    if found: return found
    linted = subprocess.run(["blood", "lint"], capture_output=True, text=True)
    return [line for line in (linted.stdout + linted.stderr).splitlines() if line.startswith((f"{home(name)}/", f"{name}."))]

if __name__ == "__main__":
    command, names = (sys.argv[1:2] or [""])[0], sys.argv[2:]
    if command == "lint": found = lint(names)
    elif command == "test" and names: found = test(names)
    elif command in ("new", "try") and len(names) == 1: found = {"new": new, "try": attempt}[command](names[0])
    else: sys.exit(__doc__)
    for one in found: print(one)
    sys.exit(1 if found else 0)
