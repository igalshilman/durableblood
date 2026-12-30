# Restate shared core, in Blood

The state machine under Restate's SDKs, ported from
[sdk-shared-core](https://github.com/restatedev/sdk-shared-core) (Rust, 9.0.0) to
[Blood](https://github.com/anomalyco/blood) 0.0.20. Work in progress. Blood is a pre-alpha language
without backward compatibility, and its cryptography is unaudited: this isn't for production.

The behavior is Rust's; the design leans on what Blood can prove:

- **Effects.** Writing to the runtime is `needs { restate.Wire }`. Replaying the journal and reading
  the input don't declare it, so the compiler proves that they write nothing.
- **Phases.** Each phase of an invocation is a type that owns what exists only in it (`vm/phase.blood`).
- **Faults.** Everything the VM can fail with is one closed enum, with its code and text in one place
  (`core/error.blood`).

| | |
|---|---|
| `core/` | the vocabulary: types, errors, retry policies |
| `wire/` | message types, framing, how replay compares commands, the `Wire` effect |
| `vm/` | the invocation VM; `vm/core_vm.blood` is the API |
| `pb/` | generated from the protocol's schemas by `generate.sh` |
| `models/` | proofs over everything small: combinators, the lifecycle, framing, state |
| `sim/` | a simulated Restate that runs the real VM through every crash, hang-up and reordering |
| `tests/`, `differential/` | what Rust does, recorded, and the recorders |
| `mutants/` | bugs to plant in the VM, each of which a test has to catch |

## Checking it

    make toolchain    # Blood 0.0.20, in ~/.blood
    make verify       # type check, lint, all tests: before every push
    make all          # also compares with Rust again, and plants bugs that the tests have to catch

`tests/differential_tests.blood` repeats random attempts recorded from the Rust VM, and compares every
answer and every byte. It does the same with every call that the Rust crate's own tests make of the VM
on protocol V9. `make differential` tries new random attempts, `make recorded` records the Rust tests
again; both clone sdk-shared-core next to this repository if it isn't there.

## Where it differs from Rust

- Protocol V9 only. A runtime that speaks an older version is refused with a 415.
- After `clear(key)`, `sys_state_get_keys` no longer lists the key. Rust still does when it knows the
  whole state (`EagerState::get_keys`), which looks like a bug there. The generator avoids the case.
- A second start message is an error; Rust starts over.
- Proposing the result of an unknown run is an error; Rust panics.
- `name` comes after the result in the bytes of the two eager state commands: the same protobuf message.

Not ported yet: `explicit_recovery`. Left out: `sql`, `state`, `tunnel`, `cloud_keys`,
`request_identity`, `tracing_pretty`, and the logs.
