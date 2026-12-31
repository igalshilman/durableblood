#!/usr/bin/env python3
"""What `make` runs, for who writes a service.

    service.py try [DIR..]  checks and tests the package in DIR, or the one here, and tells only what matters
    service.py lesson N     the tests of a lesson of tutorial/, told the same way
    service.py test DIR..   `blood test` for these, and what no test of a package gets to
    service.py lint [DIR..] what the compiler can't see: names that are taken twice, and functions that no bundle has
"""
import glob, os, re, subprocess, sys

DECLARED = re.compile(r"const (\w+): durable\.(State|Awakeable|Promise|Cell)<.*?> = durable\.\w+ \{(.*?)\}", re.S)
DERIVED = re.compile(r"@derive\(durable\.(Act|ActForever|Service|Exclusive|Shared|Workflow|ActorHandler|ActorView)\)\s+(?:@.*\s+)*(?:pub |priv )?fn ([\w.]+)\(([^{]*?(?:needs \{[^}]*\}|\{))")

# --- What there is

def read(path):
    with open(path) as file: return file.read()

def packages():
    """The directories of the packages here that use the SDK."""
    members = re.search(r"members: \[(.*?)\]", read("workspace.blood"), re.S)[1]
    found = [os.path.normpath(d) for pattern in re.findall(r'"(.*?)"', members) for d in sorted(glob.glob(pattern))]
    return [d for d in found if os.path.exists(f"{d}/package.blood") and '"durable"' in re.sub('name: "durable"\n', "", read(f"{d}/package.blood"))]

def name_of(home): return re.search(r'name: "(\w+)"', read(f"{home}/package.blood"))[1]

def files(home):
    """The code of a package, without that of others in it."""
    inner = [os.path.join(d, "") for d in packages() if d != home]
    found = [os.path.normpath(p) for p in glob.glob(f"{home}/**/*.blood", recursive=True)]
    return [p for p in sorted(found) if os.path.basename(p) not in ("package.blood", "workspace.blood") and not any(p.startswith(d) and len(d) > len(home) for d in inner)]

def is_test(path): return path.endswith("_tests.blood")

def code_of(paths): return "\n".join(re.sub(r"//.*", "", read(p)) for p in paths)

def sources(home): return code_of(p for p in files(home) if not is_test(p))

def of(home): return "" if home == "." else f"{home}: "

# --- What the compiler can't see

def lint(homes):
    found = []
    for home in homes:
        code, name, taken = sources(home), name_of(home), {}
        for const, kind, fields in DECLARED.findall(code):
            service, called = (re.search(rf'\b(?:{field}): "(.*?)"', fields) for field in ("service|actor", "name"))
            known_as = kind, service and service[1], called and called[1]
            if known_as in taken: found.append(f"{of(home)}{taken[known_as]} and {const} go by the same name, {called and called[1]!r}")
            taken[known_as] = const
        for kind, function, _ in DERIVED.findall(code):
            layer = f"{function}.Acts" if kind in ("Act", "ActForever") else f"{function}.Serves"
            if not re.search(rf"(?<![\w.])(?:{name}\.\w+\.)?{re.escape(layer)}\b", code): found.append(f"{of(home)}no bundle has {layer}, so nobody does it")
    return found

# --- What `blood test` says

TEST = re.compile(r"(\w+)\.(.*) \(depth \d+, .*\) \w+$")
FAILED = re.compile(r"  (fail|timeout) cases=\d+: (.*)")
# Where in the SDK a law was found broken says nothing. Where an `assert` of a test is does.
ASSERTED = re.compile(r"blood failure: assert failed in (\S*:durable\.)?")
# What the SDK says for `unreached`.
REACHED = re.compile(r"durable ran: (.*)")
PASSED = re.compile(r"\s*$|\(\)$|query-v2|  rerun: |  pass cases=")

def once(lines):
    """With `--show-output` a test that failed says all of it twice: before the assertion, and after it."""
    at = next((i for i, line in enumerate(lines) if ASSERTED.match(line)), None)
    if at is None: return lines
    before, after = lines[:at], lines[at + 1:]
    while after and not after[-1]: after.pop()
    if before and after[-len(before):] == before: after = after[:-len(before)]
    while after and not after[-1]: after.pop()
    # A law that is broken is told with its story, and then without.
    if after and after[0] in before: after = []
    return before + ([] if ASSERTED.match(lines[at])[1] else [lines[at]]) + after

def told(said):
    """What matters in what `blood test` says: for each test that failed its name, and why."""
    test, failure, found = "", None, []
    for line in said.splitlines():
        if REACHED.match(line): continue
        if TEST.match(line): test = TEST.match(line)[2]
        elif FAILED.match(line):
            how, why = FAILED.match(line).groups()
            if how == "timeout": why += ". Make the input smaller, set other bounds of `Start` to 0, or see \"Long workflows\" in AGENTS.md"
            failure = [f'\ntest "{test}"'] + ([] if REACHED.match(why) else [why])
        elif line.startswith("  rerun: ") and failure:
            found.append("\n".join(failure[:1] + once(failure[1:])))
            failure = None
        elif failure: failure.append(line)
        elif not PASSED.match(line): found.append(line)
    return found

def unreached(home, said):
    """The handlers and actions that no story of its tests got to, and requests that no test looked at."""
    package, reached, name = "", set(), name_of(home)
    for line in said.splitlines():
        if TEST.match(line): package = TEST.match(line)[1]
        elif REACHED.match(line) and package == name: reached.update(REACHED.match(line)[1].split(", "))
    derived, performed = DERIVED.findall(sources(home)), code_of(files(home))
    found = [f"{of(home)}no test gets to {function}" for _, function, _ in derived if function not in reached]
    for _, function, signature in derived:
        # Its own `fn charge(` doesn't count.
        if re.search(r"\bdurable\.(Request|Http)\b", signature) and not re.search(rf"(?<![\w.])(?<!fn ){re.escape(function)}\(", performed): found.append(f"{of(home)}no test looks at what {function} asks the server: " + ("`durable.Http.Answers(..)`" if "durable.Http" in signature else f"`{function}(..).asks`"))
    return found

def test(paths):
    homes = [d for d in packages() if any(p in (d, d + "/") or d.startswith(os.path.join(p, "")) for p in paths)]
    if "." in homes: paths = [p for p in paths if p != "."] + [p for p in files(".") if is_test(p)]
    ran = subprocess.run(["blood", "test", *paths, "--timeout", "60", "--show-output"], capture_output=True, text=True)
    said = ran.stdout + ran.stderr
    for one in told(said): print(one)
    if ran.returncode != 0: return ["not yet"]
    return [line for home in homes for line in unreached(home, said)]

# --- All of it

def attempt(homes):
    found = lint(homes)
    if found: return found
    # `blood test` takes long to tell the same, once for each test.
    checked = subprocess.run(["blood", "check", "--all-errors"], capture_output=True, text=True)
    if checked.returncode: return [checked.stdout + checked.stderr]
    found = test([home if home == "." else home + "/" for home in homes])
    if found: return found
    linted = subprocess.run(["blood", "lint"], capture_output=True, text=True)
    mine = [line for line in (linted.stdout + linted.stderr).splitlines() if any(line.startswith((*files(home), f"{name_of(home)}.")) for home in homes)]
    return ["the tests pass, and this is left to tidy up:"] + mine if mine else []

def lesson(number):
    found = glob.glob(f"tutorial/{int(number):02}_*.blood") if number.isdigit() else []
    return test(found) if found else [f"there is no lesson {number}"]

def main(command="", *names):
    names = [os.path.normpath(name) if command != "lesson" else name for name in names]
    if command == "lint": return lint(names or packages())
    if command == "test" and names: return test([name + "/" if os.path.isdir(name) and name != "." else name for name in names])
    if command == "try": return attempt(names or ["."])
    if command == "lesson" and len(names) == 1: return lesson(*names)
    sys.exit(__doc__)

if __name__ == "__main__":
    found = main(*sys.argv[1:])
    for one in found: print(one)
    sys.exit(1 if found else 0)
