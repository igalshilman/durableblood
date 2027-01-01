# The state machine

The SDK runs on a port of [sdk-shared-core](https://github.com/restatedev/sdk-shared-core), the state machine that
Restate's SDKs share, from Rust (9.0.0) to Blood. It speaks the protocol with Restate: it replays the journal, sends commands, and
decides what an invocation waits for. Paths are from the root of the repository. There are two: the invocation VM, and the explicit recovery VM for actors, which have no journal.

The behavior is Rust's; the design leans on what Blood can prove:

- **Effects.** Writing to the runtime is `needs { restate.Wire }`. Replaying the journal and reading
  the input don't declare it, so the compiler proves that they write nothing.
- **One log.** Replaying isn't a mode but a place in the journal: a command is compared where the journal
  has one, and written after its end. No phase is stored that could disagree (`CoreVm.phase`), and a command
  is sent by a function that `requires vm.phase() == .Processing`.
- **Slices.** What the handler issues (`restate/log/`) and what comes back to it (`restate/inbox/`) are values without
  effects, that don't know the VM: `make lint` sees to it. An await decides what to do and says so in a
  value, `Step`. The VM (`restate/vm/`) is the shell around them, and the only place that writes. So most rules are
  tested on a slice alone, in milliseconds, and the simulation is left with how it all fits together.
- **Obligations.** An action of the recovery VM that was given its ids is `linear`: code that doesn't
  write it doesn't compile (`restate/recovery/actions.blood`).
- **Awaiting.** What a future waits for is worked out by one function without effects, in one pass
  (`restate/inbox/future.blood`), and compared with what the combinators mean over every small tree and order.
- **Faults.** Everything a VM can fail with is a closed enum of its own, with codes and texts in one place
  (`restate/core/error.blood`, `restate/recovery/fault.blood`).

`sdk/conformance_tests.blood` checks that the stories of the SDK's tests are what the real VM does, in both directions.
`sdk/acting_tests.blood` does that for actors: 1,000 random ones, with crashes, lost messages and cancellations, and 200 that do several things at the same time.

## What is where

| | |
|---|---|
| `sdk/` | the SDK: `durable.blood` is what handlers use, `contract.blood` what is derived from functions, `explore.blood`, `laws.blood`, `protocol.blood`, `doubt.blood` and `content.blood` what tests use, `web.blood` requests as values, `asking.blood` actions that make several, `replay.blood` is a handler on its way: what it did, what came, and which of that it gets to know when. The tests and the service use the same one. `story.blood` answers it in a test, `live.blood` has it done on the VM, and `acting.blood` on the explicit recovery VM, for actors, which are written with `actor.blood`. `keeper.blood` is Restate for the tests of that one. `exchange.blood` is a request and its response as steps, and `peer.blood` a connection with many of those over HTTP/2, both without a network or threads. `streams.blood` is the event loop: it has the sockets, a crew of threads has the handlers go on, each action is a task, and `courier.blood` sends the requests of those that give one |
| `pulse/` | the runtime under the SDK, which knows nothing of Restate: `strand.blood` is what one thread at a time goes on with, `turns.blood` how many go on at once, `pool.blood` the threads and `loop.blood` the sockets. `pulse_bench/` measures it |
| `sql/` | SQL tables for actors, a package of its own: `file.blood` keeps the pages of an SQLite database in cells, `engine.blood` runs the statements on it, and `tables.blood` is what a handler uses. See [how the tables are kept](sql.md). Neither Restate nor the model knows of it: to them it is an actor that commits |
| `template/` | what somebody clones to begin with: a service, the guide, the tutorial, and `service.py`, which is `make try` |
| `restate/core/` | the vocabulary: types, errors, retry policies |
| `restate/wire/` | message types, framing, how replay compares commands, the `Wire` effect |
| `restate/log/` | the journal and the state an attempt knows |
| `restate/inbox/` | results, futures, runs, the cancellation: what to do until the handler can go on |
| `restate/vm/` | the invocation VM; `restate/vm/core_vm.blood` is the API |
| `restate/recovery/` | the explicit recovery VM, for handlers without a journal; `restate/recovery/recovery_vm.blood` is the API |
| `restate/pb/` | generated from the protocol's schemas by `restate/generate.sh` |
| `restate/models/` | proofs over everything small: combinators, the lifecycle, framing, state |
| `restate/sim/` | a simulated Restate that runs the real VM through every crash, hang-up and reordering |
| `restate/tests/`, `differential/` | what Rust does, recorded, and the recorders |
| `mutants/` | bugs to plant in the VM and the SDK, each of which a test has to catch |

## Checking it

    make toolchain    # Blood 0.0.28, in ~/.blood
    make fast         # type check, lint, and all tests but the simulations: while you work, and before every push
    make verify       # and the simulations, if what they run changed: before you push something big
    make hooks        # has git run `make fast` by itself, when you commit
    make fmt          # lays out the files, which `make lint` asks for: Blood has no formatter yet
    make template     # template/ alone, with the SDK fetched by Git, as whoever clones it has it
    make bench        # how fast the runtime is by itself, without a server
    make e2e          # the template, its tutorial and the examples, on a real restate-server from npm
    make e2e-actors   # the actors, on one that knows them: from an image, with docker
    make all          # also compares with Rust again, and plants bugs that the tests have to catch

CI runs all of it for every push, but for the planted bugs: those once a week.

`restate/tests/differential_tests.blood` and `restate/recovery/differential_tests.blood` repeat random attempts recorded
from the Rust VMs, and compare every answer and every byte. They do the same with every call that the
Rust crate's own tests make of them, for the invocation VM on protocol V7 to V9. `make differential` tries
new random attempts, and the same ones again with steps out of order and bytes changed. `make recorded` records the Rust tests again; both clone sdk-shared-core next to this
repository if it isn't there.

## Releasing it

`template/` depends on a commit of this repository, as anybody's service does. Packages that are fetched have their own rules, such
as no `dbg` and no paths outside: `make template` finds what breaks them. For a new version:

1. Write it in `sdk/package.blood`, `make fast`, commit, and push.
2. Name that commit in `template/package.blood`, `template/tutorial/package.blood` and `README.md`, run `blood pkg lock` in `template/`,
   and commit that. CI tests `template/` as it is, with the release.

## Where it differs from Rust

Protocol V7 to V9 only: a runtime that speaks an older version is refused with a 415. restate-server 1.8.2
speaks V7, and V8 with `RESTATE_EXPERIMENTAL_ENABLE_PROTOCOL_V8=true`: `make e2e` tries both. Everything
else is in `differential/patches/`, which is applied to Rust 9.0.0 (`6037dc30`) before the comparison:

1. What the open pull requests fix. A cancellation that waits for a callee's id shows before any other
   result (#134), and the value of a signal isn't compared when payload checks are off (#136).
2. What the open issues ask for. `sys_state_get_keys` leaves out cleared keys (#137), `sys_end` with
   commands left to replay is a journal mismatch (#138), and messages that no runtime should send are
   refused instead of a panic or a new start; of two completions with one id, the first counts (#139).
3. The order of things. Of several runs to execute, or ephemeral results that are ready, the first is
   given, where Rust picks any. What is left of an await keeps its order. An error about reading the
   state in replay has the command's name, and one about a run without a name shows its place instead.

Three more can't be compared. What an error says about bytes that aren't a message are a library's words. Proposing the result of an unknown run is an error, where Rust panics; and
`name` comes after the result in the bytes of the two eager state commands: the same protobuf message.

`request_identity` is `restate/core/identity.blood`. It compares the path as it is, where Rust first drops what comes before `/invoke` or
`/discover`: the SDK serves nothing below another path. A key of small order, with which anything seems signed, is refused.

Left out: `sql`, `state`, `tunnel`, `cloud_keys`, `tracing_pretty`, and the logs.

The state machine is ported from sdk-shared-core, and its schemas and recorded tests come from there: see its license, in
[`restate/LICENSE-sdk-shared-core`](../restate/LICENSE-sdk-shared-core).
