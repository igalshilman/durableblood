# Restate, in Blood

Write services that survive crashes, lost answers and people who take a week, and **test every way they can go**, in
memory, before they run.

This is an SDK for [Restate](https://restate.dev) in [Blood](https://github.com/anomalyco/blood). You write plain functions.
The compiler keeps decisions apart from what touches the world, and a model checker goes through the rest. It is small
enough for a coding agent to learn from one page, and strict enough to tell it what it got wrong.

```blood
@derive(durable.Act)
pub fn charge(order: Order, once: str) -> str needs { http.Client } fails { durable.Trouble } {
    durable.post<Order, str>("https://bank/charges", order, once)?
}

@derive(durable.Service)
pub fn Invoice.pay(order: Order) -> str needs { durable.Journal } fails { durable.Stop } {
    charge.run(order) catch {
        durable.Stop.Failed(why) => { refund.run(order.id)?; fail .Failed(why.clone()) },
        _ => ?,
    }
}

test "whoever doesn't get it has the money back" {
    provide { durable.Anything, Invoice.Handlers } {
        durable.check(Invoice.pay_handler, order, durable.Start { cancellations: 1 }) { mut stories =>
            stories.expect_always("paid, or back") { end => end.outcome is .Returned(_) || end.performed(charge_action).is_empty() || end.performed(refund_action).contains(order.id) }
            stories.expect_always("they pay for this") { end => end.asked(charge_action) == [order.clone()] }
            stories.expect_always("and have the payment") { end => if end.outcome is .Returned(id) { end.gave(charge_action) == [id.clone()] } else { true } }
        }
    }
}
```

Leave out the refund, as a charge that failed took nothing, and the test tells the simplest story in which it did:

```
not always: paid, or back
  handler: charge({"id":"1","cents":1500})
  world: charge works, but its answer gets lost, and it is tried again
  world: charge fails for good
  => fails: charge failed (500)
```

## Start here

Tell your coding agent:

> Run `npx degit igalshilman/durableblood/template my-service`, read `my-service/AGENTS.md`, and build there: *what your service
> has to do*.

Or do it yourself:

```
npx degit igalshilman/durableblood/template my-service && cd my-service
make setup         # the compiler, Blood 0.0.20, and the SDK
make try           # what is wrong with it: nothing, to begin with
make lesson N=1    # the first lesson of the tutorial
```

**[The template](template)** is all it takes: a small service that works, with its tests, and in one place

- **[the guide](template/AGENTS.md)**: the steps, the reference, what the compiler's errors mean, and how to run it;
- **[the tutorial](template/tutorial)**: fourteen lessons, one file each, from hello world to HTTP. Each adds something to the
  code and a way to test it, and has a mistake to try.

**[Examples](examples)** are complete services, with their tests:

- [`transfer`](examples/transfer): money moves between accounts, or stays where it was
- [`shop`](examples/shop): stock that never goes negative, payments over HTTP, a person who approves
- [`escrow`](examples/escrow): money that is held until people decide, with deadlines and refunds
- [`signup`](examples/signup): a link in a mail, and reminders for days
- [`lock`](examples/lock): a lock that is given to whoever waits longest
- [`agent`](examples/agent): a model that uses tools, and a person who approves what does harm

For a project that you have already, this is the SDK alone. Blood fetches packages by Git: a commit is a release, and
`package.lock` pins what is in it. [`template/workspace.blood`](template/workspace.blood) has the grants that go with it.

```blood
Dep { name: "durable", source: .Git { url: "https://github.com/igalshilman/durableblood.git", rev: "6a00779d1d2c6da5e1b823879311a2376962a22c", path: "sdk" }, caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio] }
```

## What you get

**In the code**

- **[Effects](template/tutorial/02_actions.blood).** What a function touches is in its type. A handler `needs { durable.Journal }` and
  nothing else, so a clock, a socket or a random number in it doesn't compile. Actions may use the world, and say what of it.
- **[Failures](template/tutorial/03_undo.blood) are in the type too.** An answer that can fail and that nobody looks at doesn't compile.
- **Everything around a function is derived.** `@derive(durable.Service)`, `Exclusive`, `Shared` or `Act` on a function makes
  the calls, the JSON, the address and what tests need. There is nothing to register and no code to generate.
- **[Objects](template/tutorial/06_state.blood)** with state for each key, **[calls](template/tutorial/07_together.blood)** between handlers,
  **[people](template/tutorial/09_people.blood)** who answer in days, [whoever is first](template/tutorial/10_at_once.blood),
  [what comes later](template/tutorial/12_later.blood), and **[cancellation](template/tutorial/11_cancel.blood)** that can be
  undone.

**In the tests**

- **[Model checking](template/tutorial/02_actions.blood).** A test runs a handler in a model of Restate, through every order of results, with
  answers that get lost, failures and tries again. There is no server, and time jumps from timer to timer.
- **[Property-based tests](template/tutorial/03_undo.blood).** You say what always has to hold, never, or sometimes, instead of listing
  examples. What comes from outside is made up from its type. All of a few small values are tried, not some at random,
  so a test that fails does so every time, and with the simplest story.
- **[Protocols](template/tutorial/05_protocol.blood).** A state machine says what may happen when, such as to money: no refund before a
  charge, and no end while nobody knows. Every invocation has to follow it, and all of it has to be used.

  ```blood
  durable.protocol<Money>()
      .on(.Untouched, charge_action.asked().with(order), .Asked)
      .on(.Asked, charge_action.gave(), .Paid)
      .on(.Asked, refund_action.asked().with(order.id), .Back)
      .may_return([.Paid])
      .may_fail([.Back])
  ```

- **[Tests of the tests](template/tutorial/04_doubt.blood).** `durable.check` leaves out each step of the handler and changes each value. When
  the laws still hold, it tells which one is missing.
- **[Races](template/tutorial/07_together.blood).** Others call at the same time, in every order.
- **[Long chains in parts](template/tutorial/13_parts.blood).** Each handler is checked alone, with answers for the others.
- **[Cancellation at every point](template/tutorial/11_cancel.blood)**, also of a call that hasn't started yet.
- **[Worlds](template/tutorial/08_world.blood)** of your own, when answers have to fit together, and **[servers that aren't there](template/tutorial/14_real.blood)**
  for actions that speak HTTP.

[What each kind of test is for](template/tutorial/README.md#what-each-kind-of-test-is-for), and what it doesn't see.

## Can you trust the model?

The SDK runs on [a port of the state machine](docs/state-machine.md) that Restate's other SDKs share. The stories of the
model are compared with what it does, in both directions, and it is compared with the original in Rust, byte by byte. The
template, its tutorial and the examples also run on a real Restate server, and bugs that are planted in all of this have to be caught.

What no test here sees: old journals that are replayed by new code, and invocations that are killed.

**This isn't for production.** Blood is a pre-alpha language without backward compatibility, and its cryptography is
unaudited. It takes a Restate server that speaks protocol V7 or later, such as 1.8.

## Working on the SDK

[`AGENTS.md`](AGENTS.md) says how, and [`docs/state-machine.md`](docs/state-machine.md) what is where, how it is checked, and where it
differs from Rust.
