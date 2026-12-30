# Restate shared core, in Blood

The state machine under Restate's SDKs, ported from
[sdk-shared-core](https://github.com/restatedev/sdk-shared-core) (Rust, 9.0.0) to
[Blood](https://github.com/anomalyco/blood) 0.0.20. Work in progress. Blood is a pre-alpha language
without backward compatibility, and its cryptography is unaudited: this isn't for production.

The behavior is Rust's; the design leans on what Blood can prove:

- **Effects.** Writing to the runtime is `needs { restate.Wire }`. Replaying the journal and reading
  the input don't declare it, so the compiler proves that they write nothing.
- **One log.** Replaying isn't a mode but a place in the journal: a command is compared where the journal
  has one, and written after its end. No phase is stored that could disagree (`CoreVm.phase`), and a command
  is sent by a function that `requires vm.phase() == .Processing`.
- **Slices.** What the handler issues (`log/`) and what comes back to it (`inbox/`) are values without
  effects, that don't know the VM: `make lint` sees to it. An await decides what to do and says so in a
  value, `Step`. The VM (`vm/`) is the shell around them, and the only place that writes. So most rules are
  tested on a slice alone, in milliseconds, and the simulation is left with how it all fits together.
- **Obligations.** An action of the recovery VM that was given its ids is `linear`: code that doesn't
  write it doesn't compile (`recovery/actions.blood`).
- **Awaiting.** What a future waits for is worked out by one function without effects, in one pass
  (`inbox/future.blood`), and compared with what the combinators mean over every small tree and order.
- **Faults.** Everything a VM can fail with is a closed enum of its own, with codes and texts in one place
  (`core/error.blood`, `recovery/fault.blood`).

On top of it is an SDK, `sdk/`, small enough to learn from [one page](sdk/AGENTS.md), with six examples in
`examples/`. A handler decides and an action touches the world, and the compiler keeps them apart. So
the test of a handler isn't an example but a protocol and laws, that hold in every order of results, with
answers that get lost, failures and cancellations; what breaks them is told as the simplest story that does.
And then the handler leaves out one step after the other, and says one thing after the other wrong, and the laws have to notice.
`sdk/conformance_tests.blood` checks that these stories are what the real VM does, in both directions.

| | |
|---|---|
| `sdk/` | the SDK: `durable.blood` is what handlers use, `contract.blood` what is derived from functions, `explore.blood`, `laws.blood`, `protocol.blood`, `doubt.blood` and `content.blood` what tests use, `web.blood` HTTP for actions, `live.blood` what runs them on the VM |
| `core/` | the vocabulary: types, errors, retry policies |
| `wire/` | message types, framing, how replay compares commands, the `Wire` effect |
| `log/` | the journal and the state an attempt knows |
| `inbox/` | results, futures, runs, the cancellation: what to do until the handler can go on |
| `vm/` | the invocation VM; `vm/core_vm.blood` is the API |
| `recovery/` | the explicit recovery VM, for handlers without a journal; `recovery/recovery_vm.blood` is the API |
| `pb/` | generated from the protocol's schemas by `generate.sh` |
| `models/` | proofs over everything small: combinators, the lifecycle, framing, state |
| `sim/` | a simulated Restate that runs the real VM through every crash, hang-up and reordering |
| `tests/`, `differential/` | what Rust does, recorded, and the recorders |
| `mutants/` | bugs to plant in the VM and the SDK, each of which a test has to catch |

## Checking it

    make toolchain    # Blood 0.0.20, in ~/.blood
    make new NAME=invoice    # a new service in examples/, and `make try NAME=invoice` tells what is wrong with it
    make fast         # type check, lint, and all tests but the simulations: seconds, while you work
    make verify       # and the simulations, if what they run changed: before every push
    make hooks        # has git do both by itself, when you commit and when you push
    make e2e          # the examples, on a real restate-server from npm
    make all          # also compares with Rust again, and plants bugs that the tests have to catch

`tests/differential_tests.blood` and `recovery/differential_tests.blood` repeat random attempts recorded
from the Rust VMs, and compare every answer and every byte. They do the same with every call that the
Rust crate's own tests make of them, for the invocation VM on protocol V7 to V9. `make differential` tries
new random attempts, `make recorded` records the Rust tests again; both clone sdk-shared-core next to this
repository if it isn't there.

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

Left out: `sql`, `state`, `tunnel`, `cloud_keys`, `request_identity`, `tracing_pretty`, and the logs.
