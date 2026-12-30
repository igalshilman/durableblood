#!/usr/bin/env python3
"""Plants one bug at a time in a copy of the VM, and tells which tests catch it.

Usage: mutants/run.py [--jobs N] [--shard I/N] [--all] [part of a name]...

Fails when a mutant survives. Stops at the first test that fails, unless told to run --all of them.
"""
import concurrent.futures, os, re, shutil, subprocess, sys, tempfile

import recovery

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# name, file, the code, what the bug makes of it
MUTANTS = [
    ("race: a winner is dropped like any completed child", "vm/future.blood",
     ".Completed(_) | .Interrupted => return .Interrupted,", ".Interrupted => return .Interrupted, .Completed(_) => {},"),
    ("all: a failure doesn't decide", "vm/future.blood",
     "if outcome == decisive { return .Interrupted }", ""),
    ("any: fails with the first failure", "vm/future.blood",
     ".FirstSucceededOrAllFailed => .Succeeded,\n        .AllSucceededOrFirstFailed => .Failed,",
     ".FirstSucceededOrAllFailed => .Failed,\n        .AllSucceededOrFirstFailed => .Failed,"),
    ("acks count as results", "vm/future.blood",
     "let now: Outcome = Outcomes.now(known, handle)",
     "let now: Outcome = if Outcomes.now(known, handle) == .Pending { Outcomes.after_acks(known, handle) } else { Outcomes.now(known, handle) }"),
    ("await looks at every delivery at once", "vm/results.blood",
     "    let current: UnresolvedFuture = future\n",
     "    let current: UnresolvedFuture = future\n    while results.queued.pop_front() is .Some(early) { results.deliver(early.clone()) }\n"),
    ("an ack delivers nothing", "vm/results.blood",
     "    results.enqueue(Notification { id: .Completion(completion_id), result })", "    let _ = result"),
    ("an unknown ack is ignored", "vm/results.blood",
     "else { fail .UnknownRunAck(completion_id) }", "else { return }"),
    ("a signal overwrites the one before", "vm/results.blood",
     "if results.delivery == .Queued && results.ready", "if false && results.ready"),
    ("the second completion with one id counts", "vm/results.blood",
     "results.ready.contains(id) { return }", "results.ready.contains(id) { results.ready.insert(id, [result]); return }"),
    ("a result shows before the cancellation does", "vm/core_vm.blood",
     "    !vm.hides(handle) && vm.is_ready(handle)", "    vm.is_ready(handle)"),
    ("a result is taken before the cancellation", "vm/core_vm.blood",
     "    if vm.hides(handle) { return .None }\n", ""),
    ("anything goes for an invocation id", "vm/core_vm.blood",
     "let .Some(.InvocationId(id)) = value else { fail reject(mut vm, Error.from_fault(.NotAnInvocationId)) }",
     "let .Some(.InvocationId(id)) = value else { continue }"),
    ("the payload of a signal is always compared", "wire/commands.blood",
     "        recorded.entry_name == issued.entry_name\n", "        recorded.result == issued.result && recorded.entry_name == issued.entry_name\n"),
    ("a run is executed again while it executes", "vm/runs.blood",
     "            runs.pending[i].is_executing = true\n", ""),
    ("runs nobody awaits are executed", "vm/runs.blood",
     "!runs.pending[i].is_executing && awaited.contains(handle)", "!runs.pending[i].is_executing && !awaited.is_empty()"),
    ("suspends while an awaited run executes", "vm/progress.blood",
     "        if waiting_run_proposal {\n", "        if false {\n"),
    ("suspends without telling what it waits for", "vm/progress.blood",
     "awaiting_on: .Some(live.results.to_message(pending.future)) }).view_of())\n        Wire.finish()",
     "awaiting_on: .Some(restate.pb.Future {}) }).view_of())\n        Wire.finish()"),
    ("waits for input that ended", "vm/progress.blood", "    if cx.input_closed {", "    if false {"),
    ("starts before the whole journal arrived", "vm/input.blood",
     "if preflight.received < cx.started()?.known_entries", "if preflight.received + 1 < cx.started()?.known_entries"),
    ("a result that arrives in replay is lost", "vm/input.blood",
     "            replay.results.enqueue(raw.decode_notification()?)\n", ""),
    ("runs of the replay are forgotten", "vm/phase.blood",
     ".Processing(Live { runs, results, state })", "let _ = runs\n    .Processing(Live { runs: Runs {}, results, state })"),
    ("replay ends one command early", "vm/phase.blood",
     "if !replay.commands.is_empty() {", "if replay.commands.len() > 1 {"),
    ("replay compares nothing", "vm/replay.blood",
     "    if Command.matches(recorded, issued, ignore_payload) { return }", "    if Command.matches(recorded, issued, ignore_payload) || true { return }"),
    ("replay writes the command again", "vm/issue.blood",
     "            settle(move replay)\n        },\n        .Processing(live) => {\n            live.on_first_entry = false\n            Wire.send(frame(command).view_of())\n            .Processing(live)",
     "            Wire.send(frame(command).view_of())\n            settle(move replay)\n        },\n        .Processing(live) => {\n            live.on_first_entry = false\n            Wire.send(frame(command).view_of())\n            .Processing(live)"),
    ("a stored run is executed again", "vm/issue.blood",
     "            let replayed: bool = replay.results.is_known(id)", "            let replayed: bool = false && replay.results.is_known(id)"),
    ("a stored run is executed again, after the replay", "vm/issue.blood",
     "            let replayed: bool = live.results.is_known(id)", "            let replayed: bool = false && live.results.is_known(id)"),
    ("retries aren't counted across attempts", "vm/issue.blood",
     "if on_first_entry && cx.start is .Some(start)", "if on_first_entry && false && cx.start is .Some(start)"),
    ("retries of another entry are counted", "vm/issue.blood",
     "if on_first_entry && cx.start is .Some(start)", "if (on_first_entry || true) && cx.start is .Some(start)"),
    ("clearing all leaves the rest unknown", "vm/journal.blood", "    state.is_partial = false\n", ""),
    ("a cleared key is still listed", "vm/journal.blood",
     "if value.is_some() { keys.push(key.clone()) }", "if value.is_some() || true { keys.push(key.clone()) }"),
    ("a cleared key is unknown again", "vm/journal.blood",
     "pub fn EagerState.clear(mut state: EagerState, key: str) { state.values.insert(key.clone(), .None) }",
     "pub fn EagerState.clear(mut state: EagerState, key: str) { let _ = state.values.remove(key) }"),
    ("awakeables share an id", "vm/journal.blood", "    journal.next_signal += 1\n", ""),
    ("a cancellation doesn't reach the callees", "vm/core_vm.blood",
     "if child.invocation_id is .Some(id) { vm.sys_cancel_invocation(id)? }", "if child.invocation_id is .Some(id) && id.is_empty() { vm.sys_cancel_invocation(id)? }"),
    ("a cancellation doesn't wake", "vm/core_vm.blood",
     "UnresolvedFuture.first_completed([future, cancellation])", "UnresolvedFuture.first_completed([future])"),
    ("an error after the end is told too", "vm/core_vm.blood", "            if !was_closed {", "            if !was_closed || true {"),
    ("doesn't wait for the ids of all callees", "vm/core_vm.blood",
     "if response != .AnyCompleted { return response }", "if response != .AnyCompleted { continue }"),
    ("two calls share a completion", "vm/journal.blood", "    journal.next_completion += 1\n", "    if journal.next_completion < 3 { journal.next_completion += 1 }\n"),
    ("the last frame of a chunk waits for the next chunk", "wire/message.blood",
     "    if decoder.buffer.len() < length { return .None }", "    if decoder.buffer.len() <= length && length > 0 { return .None }"),
    ("the retry policy gives up one attempt late", "core/retries.blood",
     "if max_attempts is .Some(max) && max <= info.retry_count", "if max_attempts is .Some(max) && max < info.retry_count"),
    ("ends without a word", "vm/progress.blood", "            Wire.send(frame(restate.pb.EndMessage {}).view_of())\n", ""),
]

MUTANTS += recovery.MUTANTS

def run(original, mutant):
    name, path, code, bug = mutant
    with tempfile.TemporaryDirectory(prefix="mutant-") as parent:
        copy = os.path.join(parent, "package")
        shutil.copytree(original, copy)
        target = os.path.join(copy, path)
        text = open(target).read()
        if bug is None: code = bug = text
        if text.count(code) != 1: return name, "STALE: the code occurs %d times" % text.count(code), []
        open(target, "w").write(text.replace(code, bug))
        out = subprocess.run(["blood", "test", "--timeout", "40"] + ([] if ALL else ["--fail-fast"]), cwd=copy, capture_output=True, text=True)
        text = out.stdout + out.stderr
    if "refused=0" not in text: return name, "DOESN'T COMPILE\n" + text[:1500], []
    caught = re.findall(r"^restate\.(.*?) \(depth.*\n  (?:fail|timeout|crash|error)", text, re.M)
    if "failed=0" in text: return name, "SURVIVED", []
    return name, "caught", caught

def main():
    global ALL
    args, jobs = sys.argv[1:], 3
    ALL = "--all" in args
    if ALL: args.remove("--all")
    if args[:1] == ["--jobs"]: jobs, args = int(args[1]), args[2:]
    shard, shards = 1, 1
    if args[:1] == ["--shard"]: (shard, shards), args = map(int, args[1].split("/")), args[2:]
    chosen = [m for m in MUTANTS if not args or any(a in m[0] for a in args)][shard - 1::shards]
    bad = 0
    # The package as it is now, whatever happens to it in the meantime.
    with tempfile.TemporaryDirectory(prefix="mutants-") as parent, concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        original = os.path.join(parent, "package")
        shutil.copytree(ROOT, original, ignore=shutil.ignore_patterns(".git", "differential", "mutants"))
        # A test that fails anyway catches every mutant.
        name, verdict, _ = run(original, ("the package as it is", "package.blood", "", None))
        if verdict != "SURVIVED": sys.exit(f"{name}: {verdict}")
        for name, verdict, caught in pool.map(lambda m: run(original, m), chosen):
            bad += verdict != "caught"
            print(f"{'ok ' if verdict == 'caught' else 'BAD'} {name}: {verdict}", flush=True)
            for test in caught: print(f"      {test}", flush=True)
    print(f"{len(chosen) - bad} of {len(chosen)} caught")
    sys.exit(bad != 0)

main()
