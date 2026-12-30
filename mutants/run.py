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
     ".FirstCompleted | .Unknown => .Some(.Succeeded),",
     ".FirstCompleted | .Unknown => .None,"),
    ("all: a failure doesn't decide", "vm/future.blood",
     ".AllSucceededOrFirstFailed => if outcome == .Failed { .Some(.Failed) } else { .None },",
     ".AllSucceededOrFirstFailed => .None,"),
    ("any: fails with the first failure", "vm/future.blood",
     "if outcome == .Succeeded { .Some(.Succeeded) } else { .None }",
     ".Some(outcome)"),
    ("an empty race is won", "vm/future.blood",
     ".FirstCompleted | .Unknown => .None,\n        .AllCompleted", ".FirstCompleted | .Unknown => .Some(.Succeeded),\n        .AllCompleted"),
    ("the first child decides, not the first delivery", "vm/future.blood",
     "ended.at < (decided ?? Ending { at: ended.at + 1, outcome }).at",
     "decided.is_none()"),
    ("all: done with the first delivery", "vm/future.blood",
     "        last = later(last, ended.at)\n",
     "        last = if last == 0 { ended.at } else { last }\n"),
    ("any delivery wakes, not the first", "vm/future.blood",
     "if ending.at < (wakes ?? ending.at + 1) {",
     "if true {"),
    ("a part that is decided doesn't wake", "vm/future.blood",
     "{ wakes = .Some(ending.at) }",
     "{ let _ = ending }"),
    ("acks count as results", "vm/await.blood",
     "    let awaited: Vec<NotificationHandle> = remaining.handles()\n",
     "    if ends_with_acks(vm, remaining) { return .AnyCompleted }\n    let awaited: Vec<NotificationHandle> = remaining.handles()\n"),
    ("await looks at every delivery at once", "vm/results.blood",
     "later(results.seen, wakes ?? results.arrived)",
     "results.arrived"),
    ("an ack delivers nothing", "vm/runs.blood",
     "    vm.results.deliver(.Completion(id), value.clone())",
     "    let _ = value"),
    ("an unknown ack is ignored", "vm/runs.blood",
     "else { fail .UnknownRunAck(id) }",
     "else { return }"),
    ("a signal overwrites the one before", "vm/results.blood",
     "    if results.delivery == .Overwrite {", "    if results.delivery == .Overwrite || true {"),
    ("overwriting signals queue", "vm/results.blood",
     "    if results.delivery == .Overwrite {", "    if false {"),
    ("the second completion with one id counts", "vm/results.blood",
     "    if deliveries.is_empty() || !(id is .Completion(_)) {",
     "    if id is .Completion(_) { deliveries = [] }\n    if true {"),
    ("a result shows before the cancellation does", "vm/core_vm.blood",
     " && !hides(vm, handle)", ""),
    ("a result is taken before the cancellation", "vm/core_vm.blood",
     "    if hides(vm, handle) { return .None }\n",
     ""),
    ("anything goes for an invocation id", "vm/cancellation.blood",
     "    let .InvocationId(id) = value else { fail Error.of(.NotAnInvocationId) }",
     "    let .InvocationId(id) = value else { return }"),
    ("the payload of a signal is always compared", "wire/commands.blood",
     "        d.field(\"signal_id\", recorded.signal_id, issued.signal_id)\n        d.payload(\"result\"",
     "        d.field(\"signal_id\", recorded.signal_id, issued.signal_id)\n        d.field(\"result\""),
    ("a failure replays as a value", "wire/commands.blood",
     "if d.ignore_payload && Payload.is_bytes(recorded) && Payload.is_bytes(issued)", "if d.ignore_payload"),
    ("a run is executed again while it executes", "vm/runs.blood",
     "Run { stage: .Executing, command",
     "Run { stage: .ToExecute, command"),
    ("runs nobody awaits are executed", "vm/runs.blood",
     "    for handle in awaited {\n",
     "    for handle in vm.results.ids.keys_cloned() {\n"),
    ("the last awaited run is executed first", "vm/runs.blood",
     "(first ?? handle) >= handle",
     "(first ?? handle) <= handle"),
    ("suspends while an awaited run executes", "vm/await.blood",
     "        if waiting_run_proposal {",
     "        if false {"),
    ("suspends without telling what it waits for", "vm/await.blood",
     "SuspensionMessage { awaiting_on: .Some(awaiting_on) }",
     "SuspensionMessage { awaiting_on: .Some(restate.pb.Future { nested_futures: [awaiting_on] }) }"),
    ("waits for input that ended", "vm/await.blood",
     "    if vm.input_closed {",
     "    if false {"),
    ("starts before the whole journal arrived", "vm/attempt.blood",
     "+ vm.results.arrived <",
     "+ vm.results.arrived + 1 <"),
    ("a result that arrives in replay is lost", "vm/input.blood",
     "            vm.results.deliver(id, result)\n",
     "            if vm.phase() == .Replaying { vm.results.arrived += 1 } else { vm.results.deliver(id, result) }\n"),
    ("runs of the replay are forgotten", "vm/runs.blood",
     "run.stage is .ToExecute && ",
     "run.stage is .ToExecute && run.command.index.to_u64() >= vm.journal.recorded.len() && "),
    ("replay ends one command early", "vm/journal.blood",
     "journal.issued == 0 || journal.issued.to_u64() < journal.recorded.len() }",
     "journal.issued == 0 || journal.issued.to_u64() + 1 < journal.recorded.len() }"),
    ("replay compares nothing", "vm/journal.blood",
     "    if difference.found {",
     "    if false {"),
    ("replay writes the command again", "vm/issue.blood",
     "    if vm.phase() != .Processing { return .Some(repeat(mut vm, command, options)?) }",
     "    if vm.phase() != .Processing { if vm.phase() == .Replaying { Wire.send(frame(command).view_of()) }; return .Some(repeat(mut vm, command, options)?) }"),
    ("a stored run is executed again", "vm/core_vm.blood",
     "    let replayed: bool = vm.results.has_arrived(result.id)",
     "    let replayed: bool = false"),
    ("retries aren't counted across attempts", "vm/runs.blood",
     "    if !vm.journal.is_at_end_of_recorded() ||",
     "    if true ||"),
    ("retries of another entry are counted", "vm/runs.blood",
     "    if !vm.journal.is_at_end_of_recorded() ||",
     "    if"),
    ("a cleared key comes back", "vm/core_vm.blood",
     "    vm.state.clear(key)\n",
     ""),
    ("clearing all leaves the rest unknown", "vm/state.blood", "    state.is_partial = false\n", ""),
    ("a cleared key is still listed", "vm/state.blood",
     "if !(kept is .Nothing) {", "if true {"),
    ("a cleared key is unknown again", "vm/state.blood",
     "{ state.keys.insert(key.clone(), .Nothing) }", "{ let _ = state.keys.remove(key) }"),
    ("replay reads the state it has, not the state that was read", "vm/core_vm.blood",
     "        if recorded is .Some(command) { known = known_state_from_pb(command.result) }\n",
     "        if known.is_none() && recorded is .Some(command) { known = known_state_from_pb(command.result) }\n"),
    ("what the runtime sends replaces what the attempt knows", "vm/results.blood",
     "    results.deliveries.insert(.Completion(completion_id), [Delivery { at: results.seen, value }])\n",
     "    if !results.deliveries.contains(.Completion(completion_id)) { results.deliveries.insert(.Completion(completion_id), [Delivery { at: results.seen, value }]) }\n"),
    ("replay reads as this attempt would, not as the recorded one", "vm/issue.blood",
     ".Some(recorded) => recorded == eager, .None => is_known",
     ".Some(_) => is_known, .None => is_known"),
    ("awakeables share an id", "vm/journal.blood", "    journal.next_signal += 1\n", ""),
    ("two calls share a completion", "vm/journal.blood", "    journal.next_completion += 1\n", "    if journal.next_completion < 3 { journal.next_completion += 1 }\n"),
    ("a cancellation doesn't reach the callees", "vm/cancellation.blood",
     "    for id in ids { let _ = place(mut vm, cancel_of(id), PayloadOptions {})? }\n",
     ""),
    ("a cancellation doesn't wake", "vm/await.blood",
     "[future.clone(), cancellation]",
     "[future.clone()]"),
    ("doesn't wait for the ids of all callees", "vm/cancellation.blood",
     "if response != .AnyCompleted { return response }",
     "if response != .AnyCompleted { continue }"),
    ("a cancellation goes down to sends as well", "vm/cancellation.blood",
     "if is_one_way { one_way_calls } else { calls }",
     "calls || one_way_calls || is_one_way"),
    ("an invocation id the handler took is lost", "vm/cancellation.blood",
     "    vm.callees.insert(handle, .Some(id.clone()))\n",
     "    let _ = id\n"),
    ("an error after the end is told too", "vm/attempt.blood",
     "    if !vm.is_closed {",
     "    if true {"),
    ("a suspension is an error too", "vm/attempt.blood",
     "if vm.phase() == .Closed && error.is_suspended() {",
     "if false {"),
    ("ends without a word", "vm/attempt.blood",
     "ensures { _ => vm.phase() == .Closed } {\n    send(vm, message)\n",
     "ensures { _ => vm.phase() == .Closed } {\n    let _ = message\n"),
    ("ending before the journal arrived is a mismatch", "vm/core_vm.blood",
     "vm.phase() == .Replaying && vm.journal.next_recorded()",
     "vm.phase() is .Replaying | .WaitingReplayEntries && vm.journal.next_recorded()"),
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
        out = subprocess.run(["blood", "test", "--timeout", "120"] + ([] if ALL else ["--fail-fast"]), cwd=copy, capture_output=True, text=True)
        text = out.stdout + out.stderr
    if "refused=0" not in text: return name, "DOESN'T COMPILE\n" + text[:1500], []
    found = re.findall(r"^restate\.(.*?) \(depth.*\n  (fail|timeout|crash|error)", text, re.M)
    caught = [test + (" (only by a timeout)" if how == "timeout" else "") for test, how in found]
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
