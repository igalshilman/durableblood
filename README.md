# durableblood

Write backend services that finish what they start. [Restate](https://restate.dev) keeps them going through crashes and
restarts, and this SDK, in [Blood](https://github.com/anomalyco/blood), tests every way they can go in milliseconds.

[![A drop of blood is your code, hopping from step to step. A block that says kill -9 squashes it, and it splashes on the lens. Restate has each step in its journal, so the drop flows back together and goes on. Then the lights go out, and it runs every way an invoice can go at once, through a tree of blood vessels: 6 ways, and in 2 of them the money is gone. With a refund there are 8, and everybody lives. The moon comes up, the drop puts on a cape and bites 6 holes in the code, and each time a test says ouch.](docs/film/every_way.gif)](docs/film/every_way.mp4)

It has sound too: [watch the video](docs/film/every_way.mp4). A few scenes in it flicker quickly.

## What Restate does for you

Restate is a server that sits in front of your services and keeps track of everything they do. You write ordinary functions, and it takes care of
the rest:

- **Crashes don't lose work.** Restate journals the result of each step. When a service dies, Restate runs it again,
  and the steps that are done aren't repeated.
- **Calls and messages arrive.** Services call each other through Restate, which retries until they get through and doesn't run the
  same call twice. You don't need a message queue.
- **State without a database.** Each account, cart or session keeps its own state on the server, and handles one request at
  a time, so there is nothing to lock.
- **Waiting is free.** A service can wait a week for a person or a timer. Nothing has to run in the meantime.
- **You can see what is going on.** Look up any run in the UI or with SQL, down to its last step, and cancel, pause or restart it.
- **It is one program to run.** Start it with `npx`, run it as a [cluster](https://docs.restate.dev/server/clusters),
  or let [Restate Cloud](https://docs.restate.dev/hosting/overview) do that.

The [key concepts](https://docs.restate.dev/foundations/key-concepts) explain how it works.

## What this SDK adds

One thing is still up to you. If a card is charged and the service crashes before Restate has the result, Restate can only try again, and
the second try may fail. Your code has to get that right, and it is hard to test. Here it's one test:

- **Every way it can go, tried in milliseconds.** The tests run your handlers on a [model of Restate](template/tutorial/02_actions.blood)
  that tries every crash, retry, failure, [race](template/tutorial/07_together.blood) and [cancellation](template/tutorial/11_cancel.blood).
  The service below takes 0.5 ms.
- **No server, network or waiting.** A [two-day deadline](template/tutorial/09_people.blood) passes at once.
- **You say what must always be true.** Write [rules](template/tutorial/03_undo.blood) such as "paid or refunded", or the
  [order](template/tutorial/05_protocol.blood) things have to happen in. If one breaks, you get the shortest story of how.
- **Your tests get tested too.** `check` [removes each step and changes each value](template/tutorial/04_doubt.blood), and tells you
  which of those your tests wouldn't notice.
- **The compiler catches the rest.** A handler that reads the clock or opens a socket doesn't compile, because it would do something else when Restate runs
  it again. Neither does a handler that should only read and writes state, or a failure you forgot to handle.
- **Services, [objects](template/tutorial/06_state.blood), [workflows](template/tutorial/15_workflow.blood) and
  [actors](template/tutorial/16_actors.blood)**, all from plain functions with one `@derive`. What an object keeps is a struct. An actor can keep its data in
  [SQL tables](examples/warehouse/warehouse.blood), [read page by page](docs/sql.md), and the tests explore those too.
- **Made for coding agents.** There is one guide to read and one command, `make try`, that says what is wrong.

## Start here

Tell your coding agent:

> Run `npx degit igalshilman/durableblood/template my-service`, read `my-service/AGENTS.md`, and build there: *what your service
> has to do*.

Or do it yourself:

```
npx degit igalshilman/durableblood/template my-service && cd my-service
make setup         # installs the compiler, Blood 0.0.30, and the SDK
make try           # tests everything, without a server
make lesson N=1    # the first lesson of the tutorial
```

To see it on a real server, run `make restate`, `make serve` and `make register`, each in its own terminal except the last. Then open the UI
at `localhost:9070`.

[The template](template) is a small working service with its tests. It comes with a [guide](template/AGENTS.md), which has the steps, the reference and
the compiler errors you may run into, and a [tutorial](template/tutorial) of sixteen short lessons, from hello world to actors.

The [examples](examples) are complete services:

- [`transfer`](examples/transfer) moves money between accounts
- [`shop`](examples/shop) has stock that never goes negative, payments over HTTP, and a person who approves large orders
- [`food`](examples/food) is a workflow: a dinner is cooked and delivered, or paid back, whoever calls it off and whenever
- [`escrow`](examples/escrow) holds money until people decide, with deadlines and refunds
- [`signup`](examples/signup) mails a link and sends reminders for days
- [`digest`](examples/digest) collects news for somebody into one mail, sent when it is full or after ten minutes
- [`limiter`](examples/limiter) lets many callers share an API that takes two requests at once, and then one a second
- [`lock`](examples/lock) gives a lock to whoever has waited longest
- [`wallet`](examples/wallet) keeps money and orders in actors
- [`warehouse`](examples/warehouse) is an actor with SQL tables
- [`agent`](examples/agent) lets a model use tools, and asks a person before it does anything harmful

To use the SDK in a project you already have, add this dependency. A commit is a release, and `package.lock` pins its contents.
[`template/workspace.blood`](template/workspace.blood) shows the permissions it needs, and [`template/package.blood`](template/package.blood)
what to add if your actions talk HTTP, or your actors use SQL.

```blood
Dep { name: "durable", source: .Git { url: "https://github.com/igalshilman/durableblood.git", rev: "b2d3ff6dc79dc2ea956500c6061efd52cad7df66", path: "sdk" }, caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio] }
```

## What it looks like

```blood
@derive(durable.Act)
pub fn charge(order: Order, once: str) -> durable.Request<str> { durable.post("https://bank/charges", order, once) }

@derive(durable.Handler)
pub fn Invoice.pay(order: Order) -> str needs { durable.Journal } fails { durable.Stop } {
    charge.run(order) catch {
        durable.Stop.Failed(why) => { refund.run(order.id)?; fail .Failed(why.clone()) },
        _ => ?,
    }
}

test "nobody pays for nothing" {
    let order = Order { id: "1", cents: 1500 }
    provide { durable.Anything, durable.Nobody.Serves, Invoice.pay.Serves } {
        durable.check(Invoice.pay_handler, order, durable.Start { cancellations: 1 }) { mut stories =>
            stories.expect_always("paid or refunded") { end => end.outcome is .Returned(_) || end.performed(charge_action).is_empty() || end.performed(refund_action).contains(order.id) }
            stories.expect_always("the right amount is charged") { end => end.asked(charge_action) == [order.clone()] }
            stories.expect_always("and the caller gets that payment") { end => if end.outcome is .Returned(id) { end.gave(charge_action) == [id.clone()] } else { true } }
        }
    }
}
```

The refund looks unnecessary: if the charge failed, no money was taken. Remove it, and the test shows you how that goes wrong. Here
somebody cancels the payment while the bank takes the money:

```
not always: paid or refunded
  handler is Invoice/pay({"id":"1","cents":1500})
  handler: charge({"id":"1","cents":1500})
  world: charge gives "b"
  world: the invocation is cancelled, before the result of charge is stored
  => fails: cancelled (409)
```

## Can you trust the model?

The model is a second implementation of what Restate does, so it could be wrong. These checks keep it honest:

- What the model says can happen is compared, in both directions, with the [state machine](docs/state-machine.md) that real invocations run on.
- That state machine is a port of the one Restate's own SDKs share, and it's compared with the Rust original byte by byte.
- The template, the tutorial and the examples also run on a real Restate server.
- Several hundred bugs are planted in all of this, one at a time, and the tests have to catch each one.

Two things no test here covers. One is an invocation that gets killed: that undoes nothing. The other is new code continuing a run
that old code started. Restate avoids that by finishing a run on the version it started on, if you
[deploy each version at its own address](https://docs.restate.dev/services/versioning).

**Don't use this in production.** Blood is a pre-alpha language that changes without notice, and its cryptography is unaudited.

A service runs on an event loop, and thousands of handlers and HTTP requests can wait at the same time in one process.
[The guide](template/AGENTS.md#what-an-action-can-do) says which actions take a thread, and [what happens](template/AGENTS.md#running-it) when
a handler crashes or the service is stopped. It talks HTTP/2 with Restate, and no HTTP/1.1.

A service answers whoever reaches its port, until you give it the public key of your Restate server in `RESTATE_IDENTITY_KEYS`. Then
it checks the signature of every request, and refuses anyone else. [The guide](template/AGENTS.md#running-it) says how to get the key.

It works with Restate 1.8 and other servers that speak protocol V7 to V9. Actors need the image `ghcr.io/restatedev/restate:1.8.2-actors`.

## Working on the SDK

Start with [`AGENTS.md`](AGENTS.md). [`docs/state-machine.md`](docs/state-machine.md) explains how the code is organized, how it's checked, and where it
differs from the Rust version.
