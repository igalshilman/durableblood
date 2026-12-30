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
     ".FirstCompleted | .Unknown => true,", ".FirstCompleted | .Unknown => false,"),
    ("all: a failure doesn't decide", "vm/future.blood",
     ".AllSucceededOrFirstFailed => outcome == .Failed,", ".AllSucceededOrFirstFailed => false,"),
    ("any: fails with the first failure", "vm/future.blood",
     ".FirstSucceededOrAllFailed => outcome == .Succeeded,", ".FirstSucceededOrAllFailed => true,"),
    ("an empty race is won", "vm/future.blood",
     ".FirstCompleted | .Unknown => .None,\n        .AllCompleted", ".FirstCompleted | .Unknown => .Some(.Succeeded),\n        .AllCompleted"),
    ("the first child decides, not the first delivery", "vm/future.blood",
     "if at < (interrupted ?? at + 1) {", "if interrupted.is_none() {"),
    ("all: done with the first delivery", "vm/future.blood", "=> last = later(last, at),", "=> last = at,"),
    ("acks count as results", "vm/results.blood",
     "    let .Some(next) = next_for(results, handle) else { return .None }\n",
     "    if results.ids.get_view(handle) is .Some(.Completion(id)) && results.unacked.contains(id) { return .Some((results.seen, .Succeeded)) }\n    let .Some(next) = next_for(results, handle) else { return .None }\n"),
    ("await looks at every delivery at once", "vm/results.blood",
     ".Interrupts { at } => { results.seen = at; .None }", ".Interrupts { at } => { results.seen = later(at, results.arrived); .None }"),
    ("an ack delivers nothing", "vm/results.blood",
     "    results.deliver(.Completion(completion_id), value)", "    let _ = value"),
    ("an unknown ack is ignored", "vm/results.blood",
     "else { fail .UnknownRunAck(completion_id) }", "else { return }"),
    ("a signal overwrites the one before", "vm/results.blood",
     "    if results.delivery == .Overwrite {", "    if results.delivery == .Overwrite || true {"),
    ("overwriting signals queue", "vm/results.blood",
     "    if results.delivery == .Overwrite {", "    if false {"),
    ("the second completion with one id counts", "vm/results.blood",
     "    if deliveries.is_empty() || !(id is .Completion(_)) {",
     "    if id is .Completion(_) { deliveries = [] }\n    if true {"),
    ("a result shows before the cancellation does", "vm/core_vm.blood",
     " && !hides(vm, handle)", ""),
    ("a result is taken before the cancellation", "vm/progress.blood",
     "    if hides(vm, handle) { return .None }\n", ""),
    ("anything goes for an invocation id", "vm/progress.blood",
     "else { fail Error.of(.NotAnInvocationId) }", "else { return }"),
    ("the payload of a signal is always compared", "wire/commands.blood",
     "        d.field(\"signal_id\", recorded.signal_id, issued.signal_id)\n        d.payload(\"result\"",
     "        d.field(\"signal_id\", recorded.signal_id, issued.signal_id)\n        d.field(\"result\""),
    ("a failure replays as a value", "wire/commands.blood",
     "if d.ignore_payload && Payload.is_bytes(recorded) && Payload.is_bytes(issued)", "if d.ignore_payload"),
    ("a run is executed again while it executes", "vm/progress.blood",
     "    if vm.runs_to_execute.remove(handle) is .Some(command) {", "    if vm.runs_to_execute.get_cloned(handle) is .Some(command) {"),
    ("runs nobody awaits are executed", "vm/progress.blood",
     "    for handle in awaited {\n", "    for handle in vm.runs_to_execute.keys_cloned() {\n"),
    ("the last awaited run is executed first", "vm/progress.blood",
     "(first ?? handle) >= handle", "(first ?? handle) <= handle"),
    ("suspends while an awaited run executes", "vm/progress.blood",
     "        if waiting_run_proposal {", "        if false {"),
    ("suspends without telling what it waits for", "vm/progress.blood",
     "SuspensionMessage { awaiting_on: .Some(awaiting_on) }", "SuspensionMessage { awaiting_on: .Some(restate.pb.Future { nested_futures: [awaiting_on] }) }"),
    ("waits for input that ended", "vm/progress.blood", "    if vm.input_closed {", "    if false {"),
    ("starts before the whole journal arrived", "vm/input.blood",
     "+ vm.results.arrived >=", "+ vm.results.arrived + 1 >="),
    ("a result that arrives in replay is lost", "vm/input.blood",
     "            vm.results.deliver(id, result)\n", "            if !(vm.phase is .Replaying) { vm.results.deliver(id, result) }\n"),
    ("runs of the replay are forgotten", "vm/issue.blood",
     "{ vm.phase = .Processing }", "{ vm.phase = .Processing; vm.runs_to_execute.clear() }"),
    ("replay ends one command early", "vm/issue.blood",
     "    if vm.journal.next_recorded().is_none() {", "    if vm.journal.issued.to_u64() + 1 >= vm.journal.recorded.len() {"),
    ("replay compares nothing", "vm/issue.blood", "    if difference.found {", "    if false {"),
    ("replay writes the command again", "vm/issue.blood",
     "    replay_only(mut vm, command, options)?\n}", "    Wire.send(frame(command).view_of())\n    replay_only(mut vm, command, options)?\n}"),
    ("a stored run is executed again", "vm/core_vm.blood",
     "        let replayed: bool = vm.results.has_arrived(result.id)", "        let replayed: bool = false"),
    ("retries aren't counted across attempts", "vm/progress.blood",
     "    if !vm.journal.is_at_end_of_recorded() ||", "    if true ||"),
    ("retries of another entry are counted", "vm/progress.blood",
     "    if !vm.journal.is_at_end_of_recorded() ||", "    if"),
    ("a cleared key comes back", "vm/core_vm.blood", "        vm.state.clear(key)\n", ""),
    ("clearing all leaves the rest unknown", "vm/state.blood", "    state.is_partial = false\n", ""),
    ("a cleared key is still listed", "vm/state.blood",
     "if !(kept is .Nothing) {", "if true {"),
    ("a cleared key is unknown again", "vm/state.blood",
     "{ state.keys.insert(key.clone(), .Nothing) }", "{ let _ = state.keys.remove(key) }"),
    ("replay reads the state it has, not the state that was read", "vm/issue.blood",
     "{ .Some(recorded) => recorded == with_result, .None => is_known }", "{ .Some(recorded) => (recorded == with_result) == is_known && is_known, .None => is_known }"),
    ("awakeables share an id", "vm/journal.blood", "    journal.next_signal += 1\n", ""),
    ("two calls share a completion", "vm/journal.blood", "    journal.next_completion += 1\n", "    if journal.next_completion < 3 { journal.next_completion += 1 }\n"),
    ("a cancellation doesn't reach the callees", "vm/progress.blood",
     "{ send_cancel(mut vm, id)? }", "{ let _ = id }"),
    ("a cancellation doesn't wake", "vm/progress.blood",
     "[future.clone(), cancellation]", "[future.clone()]"),
    ("doesn't wait for the ids of all callees", "vm/progress.blood",
     "if response != .AnyCompleted { return response }", "if response != .AnyCompleted { continue }"),
    ("an error after the end is told too", "vm/attempt.blood", "    if !(vm.phase is .Closed) {", "    if true {"),
    ("a suspension is an error too", "vm/attempt.blood",
     "if vm.phase is .Closed && error.is_suspended() {", "if false {"),
    ("ends without a word", "vm/attempt.blood",
     "ensures { _ => vm.phase is .Closed } {\n    send(vm, message)\n", "ensures { _ => vm.phase is .Closed } {\n    let _ = message\n"),
    ("the last frame of a chunk waits for the next chunk", "wire/message.blood",
     "    if decoder.buffer.len() < length { return .None }", "    if decoder.buffer.len() <= length && length > 0 { return .None }"),
    ("the retry policy gives up one attempt late", "core/retries.blood",
     "if max_attempts is .Some(max) && max <= info.retry_count", "if max_attempts is .Some(max) && max < info.retry_count"),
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
