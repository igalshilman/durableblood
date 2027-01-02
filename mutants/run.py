#!/usr/bin/env python3
"""Plants one bug at a time in a copy of the VM, and tells which tests catch it.

Fails when a mutant survives. Stops at the first test that fails, unless told to run --all of them.
"""
import argparse, concurrent.futures, glob, os, re, shutil, subprocess, sys, tempfile

import recovery, sdk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Those with tests of their own beside them.
SLICES = ["inbox", "log"]

# name, file, the code, what the bug makes of it
MUTANTS = [
    ("wire: nobody has a command of their own", "restate/wire/numbered.blood", "{ (id & from) != 0 }", "{ false }"),
    ("wire: every type that isn't known is somebody's own", "restate/wire/numbered.blood", "{ (id & from) != 0 }", "{ true }"),
    ("version: an old one has everything", "restate/core/version.blood", "if version < since {", "if false {"),
    ("version: the one that has it hasn't", "restate/core/version.blood", "if version < since {", "if version <= since {"),
    ("version: V8 has an affinity", "restate/vm/issue.blood", 'version.must_have("deployment affinity", .V9)', 'version.must_have("deployment affinity", .V8)'),
    ("version: no affinity is one too", "restate/vm/issue.blood", "if target.affinity != .None { version", "if true { version"),
    ("version: V7 reads without recording", "restate/vm/core_vm.blood", '    settle(mut vm, try vm.version.must_have("ephemeral state get", .V8))?\n', ""),
    ("version: everybody is answered in V9", "restate/vm/core_vm.blood", "value: vm.version.content_type() }", "value: Version.V9.content_type() }"),
    ("version: V7 isn't spoken", "restate/core/version.blood", "pub const VERSIONS: [Version; 3] = [.V7, .V8, .V9]", "pub const VERSIONS: [Version; 2] = [.V8, .V9]"),
    ("race: a winner is dropped like any completed child", "restate/inbox/future.blood",
     ".FirstCompleted | .Unknown => .Some(.Succeeded),",
     ".FirstCompleted | .Unknown => .None,"),
    ("all: a failure doesn't decide", "restate/inbox/future.blood",
     ".AllSucceededOrFirstFailed => if outcome == .Failed { .Some(.Failed) } else { .None },",
     ".AllSucceededOrFirstFailed => .None,"),
    ("any: fails with the first failure", "restate/inbox/future.blood",
     "if outcome == .Succeeded { .Some(.Succeeded) } else { .None }",
     ".Some(outcome)"),
    ("an empty race is won", "restate/inbox/future.blood",
     ".FirstCompleted | .Unknown => .None,\n        .AllCompleted", ".FirstCompleted | .Unknown => .Some(.Succeeded),\n        .AllCompleted"),
    ("the first child decides, not the first delivery", "restate/inbox/future.blood",
     "ended.at < (decided ?? Ending { at: ended.at + 1, outcome }).at",
     "decided.is_none()"),
    ("all: done with the first delivery", "restate/inbox/future.blood",
     "        last = later(last, ended.at)\n",
     "        last = if last == 0 { ended.at } else { last }\n"),
    ("any delivery wakes, not the first", "restate/inbox/future.blood",
     "if ending.at < (wakes ?? ending.at + 1) {",
     "if true {"),
    ("a part that is decided doesn't wake", "restate/inbox/future.blood",
     "{ wakes = .Some(ending.at) }",
     "{ let _ = ending }"),
    ("acks count as results", "restate/inbox/inbox.blood",
     "    if is_replaying { return .Stuck(remaining) }\n",
     "    if is_replaying { return .Stuck(remaining) }\n    if inbox.ends_with_acks(remaining) { return .GoOn }\n"),
    ("await looks at every delivery at once", "restate/inbox/results.blood",
     "later(results.seen, wakes ?? results.arrived)",
     "results.arrived"),
    ("the cancellation is told twice", "restate/inbox/inbox.blood",
     "    let _ = inbox.results.take(CANCEL_HANDLE)\n",
     ""),
    ("the runtime isn't told what the handler waits for", "restate/inbox/inbox.blood",
     "        .DontSendWhenExecutingRun => !useful_work,",
     "        .DontSendWhenExecutingRun => false,"),
    ("a read is waited for before its answer shows", "restate/inbox/inbox.blood",
     "    if inbox.ephemeral.first_ready() is .Some(id) { return .TakeEphemeral(id) }\n",
     ""),
    ("a run is proposed twice", "restate/inbox/runs.blood",
     "    if runs.proposed(handle).is_some() { fail Error.of(.UnknownRun(handle.raw)) }\n",
     ""),
    ("an ack delivers nothing", "restate/inbox/inbox.blood",
     "    inbox.results.deliver(.Completion(id), value)\n",
     "    let _ = value\n"),
    ("an unknown ack is ignored", "restate/inbox/runs.blood",
     "runs.by_handle.remove(handle) else { fail .UnknownRunAck(id) }",
     "runs.by_handle.remove(handle) else { return .Void }"),
    ("a signal overwrites the one before", "restate/inbox/results.blood",
     "    if results.delivery == .Overwrite {", "    if results.delivery == .Overwrite || true {"),
    ("overwriting signals queue", "restate/inbox/results.blood",
     "    if results.delivery == .Overwrite {", "    if false {"),
    ("the second completion with one id counts", "restate/inbox/results.blood",
     "    if deliveries.is_empty() || !(id is .Completion(_)) {",
     "    if id is .Completion(_) { deliveries = [] }\n    if true {"),
    ("a result shows before the cancellation does", "restate/vm/core_vm.blood",
     "handler_runs(vm) && vm.inbox.is_ready(handle)",
     "handler_runs(vm) && vm.inbox.results.is_ready(handle)"),
    ("a result is taken before the cancellation", "restate/inbox/inbox.blood",
     "    if !inbox.is_ready(handle) { return .None }\n",
     ""),
    ("anything goes for an invocation id", "restate/inbox/callees.blood",
     "else { fail .NotAnInvocationId }",
     "else { return \"\" }"),
    ("the payload of a signal is always compared", "restate/wire/commands.blood",
     "        d.field(\"signal_id\", recorded.signal_id, issued.signal_id)\n        d.payload(\"result\"",
     "        d.field(\"signal_id\", recorded.signal_id, issued.signal_id)\n        d.field(\"result\""),
    ("a failure replays as a value", "restate/wire/commands.blood",
     "if d.ignore_payload && Payload.is_bytes(recorded) && Payload.is_bytes(issued)", "if d.ignore_payload"),
    ("a run is executed again while it executes", "restate/inbox/runs.blood",
     "Run { stage: .Executing, id",
     "Run { stage: .ToExecute, id"),
    ("runs nobody awaits are executed", "restate/inbox/runs.blood",
     "    for handle in among {\n",
     "    for handle in runs.by_handle.keys_cloned() {\n"),
    ("the last awaited run is executed first", "restate/inbox/runs.blood",
     "(first ?? handle) >= handle",
     "(first ?? handle) <= handle"),
    ("suspends while an awaited run executes", "restate/inbox/inbox.blood",
     "        if for_run {",
     "        if false {"),
    ("suspends without telling what it waits for", "restate/vm/core_vm.blood",
     "SuspensionMessage { awaiting_on: .Some(awaiting_on) }",
     "SuspensionMessage { awaiting_on: .Some(restate.pb.Future { nested_futures: [awaiting_on] }) }"),
    ("waits for input that ended", "restate/inbox/inbox.blood",
     "    if inbox.is_closed {",
     "    if false {"),
    ("starts before the whole journal arrived", "restate/vm/attempt.blood",
     "+ vm.inbox.results.arrived <",
     "+ vm.inbox.results.arrived + 1 <"),
    ("a result that arrives in replay is lost", "restate/vm/receive.blood",
     "            vm.inbox.results.deliver(id, result)\n",
     "            if vm.phase() == .Replaying { vm.inbox.results.arrived += 1 } else { vm.inbox.results.deliver(id, result) }\n"),
    ("runs of the replay are forgotten", "restate/vm/core_vm.blood",
     "vm.inbox.add_run(result.handle, result.id, vm.journal.last_command())",
     "vm.phase() == .Replaying || vm.inbox.add_run(result.handle, result.id, vm.journal.last_command())"),
    ("replay ends one command early", "restate/log/journal.blood",
     "journal.issued == 0 || journal.issued.to_u64() < journal.recorded.len() }",
     "journal.issued == 0 || journal.issued.to_u64() + 1 < journal.recorded.len() }"),
    ("replay compares nothing", "restate/log/journal.blood",
     "    if difference.found {",
     "    if false {"),
    ("replay writes the command again", "restate/vm/issue.blood",
     "    if vm.phase() != .Processing {\n        let recorded",
     "    if vm.phase() != .Processing {\n        if vm.phase() == .Replaying { Wire.send(frame(command).view_of()) }\n        let recorded"),
    ("a stored run is executed again", "restate/inbox/inbox.blood",
     "    let replayed: bool = inbox.results.has_arrived(id)",
     "    let replayed: bool = false"),
    ("retries aren't counted across attempts", "restate/vm/core_vm.blood",
     "    if !vm.journal.is_at_end_of_recorded() ||",
     "    if true ||"),
    ("retries of another entry are counted", "restate/vm/core_vm.blood",
     "    if !vm.journal.is_at_end_of_recorded() ||",
     "    if"),
    ("a cleared key comes back", "restate/vm/core_vm.blood",
     "    vm.state.clear(key)\n",
     ""),
    ("clearing all leaves the rest unknown", "restate/log/state.blood", "    state.is_partial = false\n", ""),
    ("a cleared key is still listed", "restate/log/state.blood",
     "if !(kept is .Nothing) {", "if true {"),
    ("a cleared key is unknown again", "restate/log/state.blood",
     "{ state.keys.insert(key.clone(), .Nothing) }", "{ let _ = state.keys.remove(key) }"),
    ("replay reads the state it has, not the state that was read", "restate/vm/core_vm.blood",
     "        if recorded is .Some(command) { known = known_state_from_pb(command.result) }\n",
     "        if known.is_none() && recorded is .Some(command) { known = known_state_from_pb(command.result) }\n"),
    ("what the runtime sends replaces what the attempt knows", "restate/inbox/results.blood",
     "    results.deliveries.insert(.Completion(completion_id), [Delivery { at: results.seen, value }])\n",
     "    if !results.deliveries.contains(.Completion(completion_id)) { results.deliveries.insert(.Completion(completion_id), [Delivery { at: results.seen, value }]) }\n"),
    ("replay reads as this attempt would, not as the recorded one", "restate/vm/issue.blood",
     ".Some(recorded) => recorded == eager, .None => is_known",
     ".Some(_) => is_known, .None => is_known"),
    ("awakeables share an id", "restate/log/journal.blood", "    journal.next_signal += 1\n", ""),
    ("two calls share a completion", "restate/log/journal.blood", "    journal.next_completion += 1\n", "    if journal.next_completion < 3 { journal.next_completion += 1 }\n"),
    ("a cancellation doesn't reach the callees", "restate/vm/core_vm.blood",
     "            for id in callees { issue(mut vm, cancel_of(id))? }\n",
     "            let _ = callees\n"),
    ("a cancellation doesn't wake", "restate/inbox/inbox.blood",
     "[future.clone(), cancellation]",
     "[future.clone()]"),
    ("doesn't wait for the ids of all callees", "restate/inbox/inbox.blood",
     "        if step != .GoOn { return step }\n",
     "        if step != .GoOn { break }\n"),
    ("a cancellation goes down to sends as well", "restate/inbox/callees.blood",
     "if is_one_way { one_way_calls } else { calls }",
     "calls || one_way_calls || is_one_way"),
    ("an invocation id the handler took is lost", "restate/inbox/inbox.blood",
     "    if taken is .Some(value) { inbox.callees.learn(handle, value)? }\n",
     ""),
    ("an error after the end is told too", "restate/vm/attempt.blood",
     "    if !vm.is_closed {",
     "    if true {"),
    ("a suspension is an error too", "restate/vm/core_vm.blood",
     "fail Error.of(.Suspended)",
     "fail fail_attempt(mut vm, Error.of(.Suspended))"),
    ("ends without a word", "restate/vm/attempt.blood",
     "ensures { _ => vm.phase() == .Closed } {\n    send(vm, message)\n",
     "ensures { _ => vm.phase() == .Closed } {\n    let _ = message\n"),
    ("ending before the journal arrived is a mismatch", "restate/vm/core_vm.blood",
     "vm.phase() == .Replaying && vm.journal.next_recorded()",
     "vm.phase() is .Replaying | .WaitingReplayEntries && vm.journal.next_recorded()"),
    ("the last frame of a chunk waits for the next chunk", "restate/wire/message.blood",
     "    if decoder.buffer.len() - decoder.read < length { return .None }", "    if decoder.buffer.len() - decoder.read <= length && length > 0 { return .None }"),
    ("the retry policy gives up one attempt late", "restate/core/retries.blood",
     "if max_attempts is .Some(max) && max <= info.retry_count", "if max_attempts is .Some(max) && max < info.retry_count"),
]

MUTANTS += [
    ("what the VM knows replaces a result that was seen", "restate/inbox/results.blood",
     "is .Some(sent) && sent[0].at <= results.seen { return }", "is .Some(sent) && false { return }"),
]
MUTANTS += [
    ("a second cancellation reaches the same callees", "restate/inbox/callees.blood", "    callees.ids.clear()\n", ""),
    ("a failed run loses its metadata", "restate/inbox/runs.blood", ".Failure(failure) => .Failure(failure.clone()) }\n    runs", ".Failure(failure) => .Failure(TerminalFailure { code: failure.code, message: failure.message.clone() }) }\n    runs"),
    ("a journal may be empty", "restate/vm/receive.blood", "    if vm.start.known_entries == 0 { fail .KnownEntriesIsZero }\n", ""),
    ("an idempotent request may have an empty scope", "restate/vm/issue.blood", ".IdempotentRequest { r#scope: s, .. } => is_empty_if_present(s),", ".IdempotentRequest { .. } => false,"),
    ("a result is there after the attempt", "restate/vm/core_vm.blood", "handler_runs(vm) && vm.inbox.is_ready(handle)", "vm.inbox.is_ready(handle)"),
    ("a sleep with another completion id is another sleep", "restate/wire/commands.blood", "        d.aside(\"result_completion_id\"", "        d.field(\"result_completion_id\""),
    ("a mismatched sleep doesn't tell of its completion id", "restate/wire/commands.blood",
     "        d.aside(\"result_completion_id\", recorded.result_completion_id, issued.result_completion_id)\n", ""),
    ("more go on at once than may", "pulse/turns.blood", "if t.going_on >= t.room {", "if false {"),
    ("where there is no room for more, there never is again", "pulse/turns.blood", "    if t.room < t.most { t.room += 1 }\n", ""),
    ("want of room changes nothing", "pulse/turns.blood", "    t.room = t.going_on - t.going_on / 4\n", ""),
    ("where there is no room at all it is tried at once", "pulse/turns.blood", "    t.room = t.going_on - t.going_on / 4\n", "    t.room = std.num.max(1, t.going_on - t.going_on / 4)\n"),
    ("a job is begun after all is closed", "pulse/turns.blood", "else if t.is_closed { .None } ", ""),
    ("who was begun is dropped when all is closed", "pulse/turns.blood", "if t.going_on >= t.room {", "if t.is_closed || t.going_on >= t.room {"),
    ("who was begun waits with the others", "pulse/turns.blood", "t.begun.push_back(job) }\n\n", "t.waiting.push_back(job) }\n\n"),
    ("the last one has its turn first", "pulse/turns.blood", "else { t.waiting.pop_front() }", "else { t.waiting.pop_back() }"),
    ("a strand is told what came last first", "pulse/strand.blood", "s.news.pop_front()", "s.news.pop_back()"),
    ("a step that is done wakes nobody", "pulse/pool.blood", "let _told = p.done.send((0, move came)); p.waker.wake() }", "let _told = p.done.send((0, move came)) }"),
    ("who has no room for all of it hears the start again", "pulse/loop.blood", ".Ok(count) => line.sent += count,", ".Ok(count) => { line.sent += count; if line.left() > 0 { line.sent = 0 } },"),
    ("what is left is never sent", "pulse/loop.blood", "std.sys.Interest.of(.Readable).with(.Writable)", "std.sys.Interest.of(.Readable)"),
    ("each read takes room for the longest", "pulse/loop.blood", ".Heard(id, copy(said))", ".Heard(id, said.clone())"),
    ("who hangs up isn't mentioned", "pulse/loop.blood", "if why.kind != .WouldBlock { l.hang_up(id); events.push(.Gone(id)) }", "if why.kind != .WouldBlock { l.hang_up(id) }"),
    ("who was gone when spoken to isn't mentioned", "pulse/loop.blood", "    l.gone.push(id)\n", ""),
    ("what comes later is sent first", "pulse/loop.blood", "if l.lines[at].left() == 0 { l.lines[at].output = bytes }", "if l.lines[at].left() > 0 { l.lines[at].output = bytes }"),
    ("what was sent is sent again", "pulse/loop.blood", "{ line.output.consume(line.sent); line.sent = 0 }", "{ line.sent = 0 }"),
    ("nobody hears that the other process is gone", "pulse/loop.blood", "{ events.push(.Alone); continue }", "{ continue }"),
    ("a service that crashed stays down", "sdk/watch.blood", ".Code(code) => code == CRASHED,", ".Code(_) => false,"),
    ("a service that can't start keeps a core busy", "sdk/watch.blood", "if lived < A_BREAK { A_BREAK }", "if lived < A_BREAK { 0 }"),
    ("a service that stops keeps the last answers", "sdk/streams.blood", " || sockets.owes()", ""),
    ("nobody counts the actions that are over", "sdk/streams.blood", "desk.orders.tries.over()", "()"),
    ("a service that stops begins another action", "sdk/streams.blood", "            desk.orders.tries.close()\n", ""),
    ("actions take the threads of the handlers", "sdk/server.blood", "threads.saturating_sub(cores + 2)", "threads"),
    ("with hardly any threads there are no actions", "sdk/server.blood", "std.num.max(1, std.num.min(asked, threads.saturating_sub(cores + 2)))", "std.num.min(asked, threads.saturating_sub(cores + 2))"),
    ("another handler may be called in replay", "restate/wire/commands.blood",
     "        d.field(\"handler_name\", recorded.handler_name, issued.handler_name)\n        d.payload(\"parameter\", recorded.parameter, issued.parameter)\n        d.field(\"key\", recorded.key, issued.key)\n        d.field(\"headers\", recorded.headers, issued.headers)\n        d.field(\"name\", recorded.name, issued.name)\n        d.field(\"idempotency_key\", recorded.idempotency_key, issued.idempotency_key)\n        d.field(\"scope\", recorded.r#scope, issued.r#scope)\n        d.field(\"limit_key\", recorded.limit_key, issued.limit_key)\n        d.field(\"affinity\", recorded.affinity, issued.affinity)\n        d.field(\"invocation_id_notification_idx\", recorded.invocation_id_notification_idx, issued.invocation_id_notification_idx)\n        d.field(\"result", 
     "        d.payload(\"parameter\", recorded.parameter, issued.parameter)\n        d.field(\"result"),
    ("another awakeable may be completed in replay", "restate/wire/commands.blood", "        d.field(\"awakeable_id\", recorded.awakeable_id, issued.awakeable_id)\n", ""),
]
MUTANTS += recovery.MUTANTS + sdk.MUTANTS + sdk.REFUSED

def targets_of(copy, path):
    """What to test, one after the other: what is quick first."""
    top, inner = path.split("/")[:2]
    if top == "examples": return [[f"examples/{inner}/"]]
    if top == "pulse": return [["pulse/"], ["sdk/"]]
    if top == "sql": return [["sql/"], ["examples/warehouse/"]]
    if top == "sdk": return [["sdk/"], ["sql/"], ["examples/"]]
    if path == "restate/package.blood": return [[]]
    parts = sorted(f"restate/{d}/" for d in os.listdir(os.path.join(copy, "restate")) if glob.glob(os.path.join(copy, "restate", d, "*_tests.blood")))
    return [[f"restate/{inner}/"], parts] if inner in SLICES else [parts]

def run(original, mutant):
    name, path, code, bug, *refusal = mutant
    with tempfile.TemporaryDirectory(prefix="mutant-") as parent:
        copy = os.path.join(parent, "package")
        shutil.copytree(original, copy)
        target = os.path.join(copy, path)
        text = open(target).read()
        if bug is None: code = bug = text
        if text.count(code) != 1: return name, "STALE: the code occurs %d times" % text.count(code), []
        open(target, "w").write(text.replace(code, bug))
        if refusal:
            out = subprocess.run(["blood", "check"], cwd=copy, capture_output=True, text=True)
            return name, "caught by the compiler" if refusal[0] in out.stdout + out.stderr else "SURVIVED", []
        if path.startswith("template/"):
            # That is alone when somebody has it, and tested alone.
            asked = [sys.executable, "sdk/as_fetched.py", ".fetched", sys.executable, "service.py"]
            asked += ["test", path.removeprefix("template/")] if "/tutorial/" in path else ["try"]
            out = subprocess.run(asked, cwd=copy, capture_output=True, text=True)
            text = out.stdout + out.stderr
            if "refused=0" not in text: return name, "DOESN'T COMPILE\n" + text[:1500], []
            return name, "caught" if out.returncode else "SURVIVED", re.findall(r'^test "(.*)"$', text, re.M)
        if path.startswith("examples/"):
            linted = subprocess.run([sys.executable, "template/service.py", "lint"], cwd=copy, capture_output=True, text=True)
            if linted.returncode: return name, "caught by make lint", linted.stdout.splitlines()
        for targets in targets_of(copy, path):
            out = subprocess.run(["blood", "test", *targets, "--timeout", "120"] + ([] if ALL else ["--fail-fast"]), cwd=copy, capture_output=True, text=True)
            text = out.stdout + out.stderr
            if "refused=0" not in text or not ALL and "failed=0" not in text: break
        if path.startswith("sdk/") and "refused=0" in text and "failed=0" in text:
            out = subprocess.run([sys.executable, "sdk/as_fetched.py", ".fetched", sys.executable, "service.py", "try", ".", "tutorial"], cwd=copy, capture_output=True, text=True)
            if out.returncode: return name, "caught by the template", (out.stdout + out.stderr).splitlines()[:5]
    if "refused=0" not in text: return name, "DOESN'T COMPILE\n" + text[:1500], []
    found = re.findall(r"^\w+\.(.*?) \(depth.*\n  (fail|timeout|crash|error)", text, re.M)
    caught = [test + (" (only by a timeout)" if how == "timeout" else "") for test, how in found]
    if "failed=0" in text: return name, "SURVIVED", []
    # On a busy machine every test may take too long.
    if found and all(how == "timeout" for _, how in found): return name, "ONLY BY A TIMEOUT", caught
    return name, "caught by its slice" if len(targets) == 1 and path.split("/")[1] in SLICES else "caught", caught

def main():
    global ALL
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="only those with one of these in their name")
    parser.add_argument("--all", action="store_true", help="every test that catches it, not only the first")
    parser.add_argument("--stale", action="store_true", help="only whether each has the code there is, for `make lint`")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--shard", default="1/1")
    args = parser.parse_args()
    ALL, jobs, (shard, shards) = args.all, args.jobs, map(int, args.shard.split("/"))
    if args.stale:
        stale = [m[0] for m in MUTANTS if m[3] is not None and open(os.path.join(ROOT, m[1])).read().count(m[2]) != 1]
        if stale: sys.exit("\n".join(["these mutants don't have the code there is:"] + stale))
        return
    for name in args.names:
        if not any(name in m[0] for m in MUTANTS): sys.exit(f"no mutant has {name!r} in its name")
    chosen = [m for m in MUTANTS if not args.names or any(name in m[0] for name in args.names)][shard - 1::shards]
    if not chosen: sys.exit("no mutants here")
    bad = 0
    # The package as it is now, whatever happens to it in the meantime.
    with tempfile.TemporaryDirectory(prefix="mutants-") as parent, concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        original = os.path.join(parent, "package")
        shutil.copytree(ROOT, original, ignore=shutil.ignore_patterns(".git", ".fetched", ".e2e", "differential", "mutants", "store-*"))
        # A test that fails anyway catches every mutant.
        name, verdict, _ = run(original, ("the package as it is", "restate/package.blood", "", None))
        if verdict != "SURVIVED": sys.exit(f"{name}: {verdict}")
        for name, verdict, caught in pool.map(lambda m: run(original, m), chosen):
            bad += not verdict.startswith("caught")
            print(f"{'ok ' if verdict.startswith('caught') else 'BAD'} {name}: {verdict}", flush=True)
            for test in caught: print(f"      {test}", flush=True)
    print(f"{len(chosen) - bad} of {len(chosen)} caught")
    sys.exit(bad != 0)

main()
