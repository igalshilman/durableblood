# Restate, in Blood

**Test every way your service can go, in milliseconds, without any IO.** An SDK for [Restate](https://restate.dev) in
[Blood](https://github.com/anomalyco/blood), for services that survive crashes, lost answers and people who take a week.

[![A service that charges an invoice. Of the 6 ways that can go, 2 lose the money: the charge works, its answer gets lost, and then it fails or is cancelled. With a refund there are 8 ways, and in each it is paid, or the money is back.](docs/film/every_way.gif)](docs/film/every_way.mp4)

- ⚡ **[Model checking](template/tutorial/02_actions.blood) in milliseconds.** Every order of results, lost answer, failure and retry. For
  the service below that takes 0.5 ms, and `make try` 3.5 s, with compiling.
- 🔌 **No IO.** No server, no containers, no network, no sleeping: a [deadline in two days](template/tutorial/09_people.blood) is over at once.
- 📐 **[Properties](template/tutorial/03_undo.blood), not examples.** Say what always has to hold. Inputs from outside are made up from their
  types, and a failure is always the same, simplest story.
- 🚦 **[Protocols](template/tutorial/05_protocol.blood).** Say what may happen when, such as to money: no refund before a charge.
- 🔍 **[Tests of your tests](template/tutorial/04_doubt.blood).** Each step is left out and each value changed, to find the law you forgot: 5 ms.
- 🏁 **[Races](template/tutorial/07_together.blood) and [cancellation](template/tutorial/11_cancel.blood)**, in every order and at every point.
- 🔒 **[Effects](template/tutorial/02_actions.blood) in the types.** A clock, a socket or a random number in a handler doesn't compile. Nor does
  a failure that nobody looks at.
- 🗂 **[Services, objects](template/tutorial/06_state.blood) and [workflows](template/tutorial/15_workflow.blood)**, with state, promises, timers
  and calls: all of them in the model.
- 💥 **[Actors](template/tutorial/16_actors.blood)** that keep what they commit, without a journal. They crash wherever they wait, in every test.
- 🧩 **All of it from plain functions.** One `@derive`, and there is nothing to register and no code to generate.
- 🤖 **Made for coding agents.** One prompt to start, one page to learn, one command that says what is wrong.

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
- **[the tutorial](template/tutorial)**: sixteen lessons, one file each, from hello world to HTTP. Each adds something to the
  code and a way to test it, and has a mistake to try.

**[Examples](examples)** are complete services, with their tests:

- [`transfer`](examples/transfer): money moves between accounts, or stays where it was
- [`shop`](examples/shop): stock that never goes negative, payments over HTTP, a person who approves
- [`escrow`](examples/escrow): money that is held until people decide, with deadlines and refunds
- [`signup`](examples/signup): a link in a mail, and reminders for days
- [`lock`](examples/lock): a lock that is given to whoever waits longest
- [`wallet`](examples/wallet): money and orders as actors, without a journal
- [`agent`](examples/agent): a model that uses tools, and a person who approves what does harm

For a project that you have already, this is the SDK alone. Blood fetches packages by Git: a commit is a release, and
`package.lock` pins what is in it. [`template/workspace.blood`](template/workspace.blood) has the grants that go with it.

```blood
Dep { name: "durable", source: .Git { url: "https://github.com/igalshilman/durableblood.git", rev: "36c41af026ee205abd9057b26a5e9942187dbc9d", path: "sdk" }, caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio] }
```

## What it looks like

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

## Can you trust the model?

The SDK runs on [a port of the state machine](docs/state-machine.md) that Restate's other SDKs share. The stories of the
model are compared with what it does, in both directions, and it is compared with the original in Rust, byte by byte. The
template, its tutorial and the examples also run on a real Restate server, and bugs that are planted in all of this have to be caught.

What no test here sees: old journals that are replayed by new code, and invocations that are killed.

**This isn't for production.** Blood is a pre-alpha language without backward compatibility, and its cryptography is
unaudited. It takes a Restate server that speaks protocol V7 or later, such as 1.8. Actors
take one that knows the explicit recovery protocol, such as the image `restate:1.8.2-actors`.

## Working on the SDK

[`AGENTS.md`](AGENTS.md) says how, and [`docs/state-machine.md`](docs/state-machine.md) what is where, how it is checked, and where it
differs from Rust.
