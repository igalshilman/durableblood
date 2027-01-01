#!/usr/bin/env python3
"""Runs a command in template/ as whoever clones it has it: alone, and with the SDK fetched by Git.

    as_fetched.py DIR COMMAND..

What it fetches is the SDK as it is here, instead of the release that template/package.blood names. DIR has the copy,
and stays, as its next use is much quicker.
"""
import hashlib, os, re, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FETCHED = ["pulse", "pulse_bench", "restate", "sdk", "sql", "workspace.blood", "package.lock"]
RELEASE = re.compile(r'url: "https://github\.com/[\w./-]+", rev: "([0-9a-f]{40})", path: "sdk"')

def git(repo, *command):
    # The same files are the same commit, so nothing is fetched twice.
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, **{f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "x"), ("EMAIL", "x@x"), ("DATE", "2000-01-01T00:00:00Z"))}}
    for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"): env.pop(name, None)
    return subprocess.run(["git", f"--git-dir={repo}", f"--work-tree={ROOT}", *command], cwd=ROOT, env=env, check=True, capture_output=True, text=True).stdout.strip()

def commit(repo):
    """What the SDK is now, as a commit of a repository of its own."""
    if not os.path.exists(repo): git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A", "--", *FETCHED)
    made = git(repo, "commit-tree", git(repo, "write-tree"), "-m", "as it is")
    git(repo, "update-ref", "refs/heads/main", made)
    return made

def clone(to):
    """template/ as it is now. What was built there stays."""
    for name in os.listdir(to) if os.path.exists(to) else []:
        if name == ".blood": continue
        path = os.path.join(to, name)
        shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
    shutil.copytree(os.path.join(ROOT, "template"), to, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".blood", "__pycache__"))

def with_readme(copy):
    """Has the test that the README shows run with the service of the template, which is the one that it shows."""
    with open(os.path.join(ROOT, "README.md")) as file: shown = file.read()
    with open(os.path.join(copy, "app.blood")) as file: service = re.sub(r" *//.*\n", "", file.read())
    handler, test = (re.search(rf"^{start}.*?^}}\n", shown, re.M | re.S)[0] for start in ("pub fn Invoice.pay", "test "))
    if handler not in service: sys.exit("README.md shows another `Invoice.pay` than template/app.blood has")
    with open(os.path.join(copy, "app_tests.blood"), "a") as file: file.write("\n" + test)

def main(where, *command):
    where = os.path.abspath(where)
    repo, copy = os.path.join(where, "sdk.git"), os.path.join(where, "template")
    os.makedirs(where, exist_ok=True)
    clone(copy)
    with_readme(copy)
    made, revs, asked = commit(repo), set(), hashlib.sha256()
    for path in ("package.blood", "tutorial/package.blood"):
        with open(os.path.join(copy, path)) as file: text = file.read()
        revs.add(RELEASE.search(text)[1])
        text = RELEASE.sub(f'url: "file://{repo}", rev: "{made}", path: "sdk"', text)
        asked.update(text.encode())
        with open(os.path.join(copy, path), "w") as file: file.write(text)
    # So that what the workspace grants is for the same repository.
    with open(os.path.join(copy, "workspace.blood")) as file: text = file.read()
    with open(os.path.join(copy, "workspace.blood"), "w") as file: file.write(re.sub(r'url: "https://github\.com/[\w./-]+"', f'url: "file://{repo}"', text))
    asked.update(text.encode())
    if len(revs) != 1: sys.exit(f"template/ names several releases: {revs}")
    env = {**os.environ, "BLOOD_PKG_ALLOW_LOCAL": "1"}
    # What was locked the last time holds for the same SDK, asked for in the same way.
    lock, last = os.path.join(copy, "package.lock"), os.path.join(where, f"{asked.hexdigest()[:16]}.lock")
    if os.path.exists(last): shutil.copy(last, lock)
    else:
        locked = subprocess.run(["blood", "pkg", "lock"], cwd=copy, env=env, capture_output=True, text=True)
        if locked.returncode: sys.exit(locked.stdout + locked.stderr)
        shutil.copy(lock, last)
    sys.exit(subprocess.run(command, cwd=copy, env=env).returncode)

main(*sys.argv[1:])
