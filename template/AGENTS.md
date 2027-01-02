# Writing a service with `durable`

You write functions, and the laws that must always hold. Restate, the server, runs your functions and keeps them going:

- It journals the result of each step. After a crash it runs the handler again, and the steps that are done aren't repeated.
- It retries, queues and delivers calls between services, so you don't write retry loops or set up a message queue.
- It keeps the state of each object and lets one request at a time change it, so you don't need locks or a database for that.
- It holds timers and waits. A handler can wait a week, and nothing runs in the meantime.

What is left to you is what your service decides, and what it undoes when a step fails for good. `make try` tests that: it tries every way
your service can go, in seconds, without a server.

| Part | Here | What it does | What it may touch |
| --- | --- | --- | --- |
| **Handlers** | `app.blood` | decide | the journal: a clock, a random number or a socket doesn't compile |
| **Actions** | `main.blood` | do one thing to the world each | whatever they `need` |
| **Laws** | `app_tests.blood` | say what has to hold, however things go | a world that you make up |

Handlers and actions are functions with a `@derive`, and the compiler generates the rest from their signature. The three files are a small
working service: an invoice is paid or refunded. Read them first (about 100 lines in all), then replace their contents with yours.

Run `make setup` once to install the compiler and fetch the SDK. After that, `make try` is the only command you need while you work.

## The steps

1. **Learn what the task needs** from [`tutorial/`](tutorial/README.md): one short file for each idea, with code and tests that
   run. Read 1 to 5 if this is new to you, and then those that are about your task: state, several callers, polling, people and
   deadlines, cancellation, sending for later and again and again, long chains.
2. **The signatures** of the actions and handlers, and the types, from the task. For now the body of a handler may be
   `fail .Failed(..)`, and that of an action `fail .ForGood(..)`.
3. **The laws, before the handlers**, from the task as well: a protocol for each thing that has a life of its own, such
   as the money, and laws for what several do together. With `durable.Anything` all that comes from outside may be any
   small value of its type; write a world of your own only for what has to fit the input.
4. **The handlers.** Then run `make try` until it is quiet. It reports
   - the simplest story that breaks a law. Read it as a bug report, and decide which is wrong, the handler or the law.
     Never drop a law to get green;
   - `no law would notice: Shop/checkout leaves out: refund`: say what the refund is for, with a rule or a law;
   - `no law would notice: Stock/add leaves out: read count`: it goes on as if nothing was there. Often the test starts with one, so that none
     is left when it comes back: start with two;
   - `no law would notice: Shop/checkout gets it wrong: charge.cents (such as 1501 instead of 1500)`: the same for what
     it says. When that may really be anything, such as the wording of a mail, name it: `whatever: ["send.text"]`;
   - `nobody hears leave when it comes while charge`: somebody answers while the handler does something else, and it never
     looks at that again. Listen once more, or declare it, with a comment that says why: `too_late: ["leave while charge"]`;
   - `no test gets to Shop.cancel`: a handler or an action that isn't in any story. It may be green and do nothing right;
   - rules that are never used, functions that are in no bundle, names that are used twice, and finally style.
5. **The bodies of the actions**, with a test of their own. One that asks a server over HTTP returns the request, made with
   `durable.post`, and the SDK sends it. A test looks at the request, and `make try` tells which of them no test looks at.
6. **Look for what you missed.** Does the task say something that no law does? What if somebody cancels, or comes back, or two come at once?
   When you are done, say what you decided where the task didn't, and what no test here can tell: see below.

## What goes wrong

- **An action can run again although it worked**: the service crashed before Restate had the result, so nothing was journaled. Pass
  `once` to the other side as an idempotency key; `durable.post` does.
- **It can fail for good although it worked**: it worked, crashed before that was journaled, and the next try was refused. So undo it even when
  it failed, with an action that is `ActForever`, and say so before you do it:
  `errdefer { refund.run(order.id) ?? () }`, and then `charge.run(order)?`.
- **`errdefer` is for undoing**, and `defer` for what has to happen in any case. It runs whatever fails from there on, the last one first, and
  the handler fails with the first failure. What should no longer be undone once a step worked goes with that step in a function of its own,
  unless nothing after it can fail.
  When the attempt is only interrupted it does nothing: the next one gets there again.
- **For money with a "no" as an answer, use `ActForever` and an enum**, such as `Payout { Paid { id: str }, Closed }`: then it is
  always known whether it moved. Failing with `.ForGood` there is a mistake: it is tried again.
- **A cancellation comes once**, as `.Failed(why)` with `why == durable.CANCELLED`, from the next thing the handler waits
  for. Undo what was done, and end; waits after that work as ever. An `ActForever` and the state
  aren't interrupted. A call isn't either: the callee is cancelled, and its answer says what it did.
- **A call or a `send` that is cancelled before it starts never does**, and after a `send` nobody hears of it. What has to
  happen, such as giving back what was taken, is `Stock.add.until_done("book", 1)`: it asks again when it was
  cancelled. `dropped: 1` looks for this.
- **To go on although an action failed, don't go on when it was cancelled**, as nothing says so again:
  `let told = try notify.run(id)`, and then `if !(told is .Err(.Failed(why)) && why != durable.CANCELLED) { told? }`.
- **`.Interrupted` isn't yours to handle**: to go on after a failure, catch `durable.Stop.Failed(why)`, and pass on the rest with `_ => ?`.
- **Two calls are two invocations**, also with the same input. For once per order, make it a workflow with
  the order's id as key: the second fails, with the code 409. That holds while Restate remembers the first, a day after it ended unless
  you set another time: what has to stay used for longer goes in the state of an object. Where the second has to get the same answer, make it an
  exclusive handler of an object, that remembers in its state what it did.
- **Objects that wait for each other**, or one that waits for itself, wait forever: `.send` instead.
- **In `first`, list what must win first**: an answer before its deadline. Of those that came before an earlier wait
  was over, it gives the one that is listed first.
- **A promise that is resolved just before a deadline may arrive just after it**, and whoever resolved it was told that it worked. So look
  once more when the time is over: `loan.decision.peek()?`.
- **An id from outside** has to be checked with `is_id` before it is kept.
- **An answer can come while the handler does something else**: `durable.first([link.future.slot(), durable.timer(0)?])? == 0`
  tells whether it is there already.
- **Actions that are started run at the same time**: `start` each, then `wait` for each, or take the `first`. One with `at_most`
  runs alone, except in an actor.
- **A type that changes** still has to read what is stored of the old one, such as with a new field that has a default. A handler that can't
  read a result is run again, until a version comes that can.
- **A deadline doesn't stop a slow action**: the handler goes on, and the action still does what it does. If that is a payment, undo it.
- **A killed invocation undoes nothing**, and no test here tells.
- **New code can't replay the journals of old code**, and no test here tells. Serve each version at its own address and register that:
  Restate finishes a run on the version it started on.
- **Whoever holds an object makes everybody else wait**: an exclusive handler that runs an action nobody answers has it
  forever, as trying again has no end. Give such an action `at_most`, or pass it on with `.send`. No test here tells.
- **Time passes while anything goes on**, not only in `sleep`: whatever is compared with `now()` may be over after the
  next action. A cancellation doesn't interrupt `now()`.
- **A timer is never early, and may be late by any amount**: Restate or the service may have been down. Look at `now()` when that matters.

## Long workflows

Each handler and each person who takes part multiplies the number of stories, and `check` goes through all of them again for each mistake
it plants. So:

- **`check` each handler alone**, with all its laws, and answer for those it calls: `call.on_call(HANDLER) { input => answer }`. For a handler that
  gets the id of an awakeable, `AWAKEABLE.example_id()` is one, and `end.resolved(AWAKEABLE)` what it was told.
- **`explore` the whole chain once**, and any other situation, with little input, for what no part can promise. `stories.endings.len()` is the number of
  stories: hundreds are fast, thousands take seconds.
- **Give the world a parameter**, such as the period in which the card is declined: `priv layer World(bad: u64): durable.Actions`.
  Check each, with a protocol that has the same parameter.
- **For a course of events**, such as three bids in a row, write a handler in the tests that makes these calls, with
  `@derive(durable.Handler)` and its `.Serves` in the `provide` of the test.
- **A law for several tests** is a function: `priv fn expect_fair<Out: std.Json + std.Show>(mut stories: durable.Stories<Out>) needs { std.test.Asserts, std.sys.Stdio }`,
  and `expect_fair(mut stories)` uses it.
- **Write numbers of the task out again in the tests**, or nobody notices a wrong constant.
- **`check` leaves out steps and looks, and changes values. It doesn't leave out an `if`**: for a guard, start a test from the state in which it has to say no.
- **A law sees stories that can't be**, as `check` leaves steps out: don't subtract or index in it without looking first.

## When the compiler says

| | |
| --- | --- |
| `moved_read_param`, `use_after_move` | values move into lists, structs and enums: `[order.clone()]`, `.Some(id.clone())` |
| `type_mismatch` at a list, `expected Vec, found [..; 2]` | say what it is: `let held: Vec<durable.Held> = [..]` |
| `untyped_literal`, `expected u32, found u64` | `0u64`; the bounds of `Start` are `u32` |
| `invalid_inout_argument` | `expect_..` changes what it asks: `let stories = ..` first |
| `a closure is second-class` | a closure in a closure can't use what the outer one has: make it a function. Or a local hides a function of that name |
| `unsupported word in this position`, after `match f(x) {` | the `{` is taken for an argument of `f`: `let found = f(x)` first |
| `duplicate_definition: ..Handler_for_run` | two handlers with the same last name, `Shop.run` and `Stock.run`: one needs another, or a namespace of its own |
| `this call needs durable.Writes` | only a handler that `needs { durable.Exclusive }` writes state. The same for `Reads`, `Promises` and `Commits`: see "What is derived" |
| `` no impl of `durable.Part` for `u64` `` | what an object keeps is a `durable.State<u64>`, a `durable.Cell<u64>` in an actor, a `durable.Promise<bool>` or `sql.Tables` |
| `this call needs durable.RunsTwice` | a workflow runs once, so there is no `until_done` for it: `call` |
| `a refined field without its own Draw impl` | the line for the tests: `impl std.Draw for Cents { fn draw(mut tape: std.Tape) -> Cents { Cents.check(tape.draw<u64>()) ?? 1 } }` |
| `service_wiring .. std.sys.Stdio` at `expect_..` | keep it inside the `provide` with `durable.Anything` or `durable.Journal.Model` |
| `call_aliases` at `call.completes` | not inside an `on`, but after it: see [`tutorial/09_people.blood`](tutorial/09_people.blood) |
| `expected durable.Nothing, found ()`, or `found durable.Future<durable.Nothing>` | an answer without a value is `durable.Nothing {}`: `let _ = future.wait()?` for a future of that. `.call(..)?` and `.run(..)?` give nothing |
| `syntax_error` in a bundle | a layer with arguments, such as `durable.Settings.Of([])`, goes in each `provide` |

`blood guide language` is the reference of the language, and `blood guide std` of its library. Larger services, with their tests, are the
[examples of the SDK](https://github.com/igalshilman/durableblood/tree/main/examples): stock and payments, escrow, a lock, an AI agent.

## Running it

`make serve` serves it at `PORT`, or 9080. It takes a Restate server that speaks protocol V7 or later, such as 1.8:

    make restate     # one of your own, from npm. What it knows is in .restate: delete that to start over
    make register    # tells it where the service is, again whenever its handlers change
    curl localhost:8080/Invoice/pay --json '{"id":"1","cents":1500}'

With actors it takes a server that knows them, and there is only an image of that yet: `ghcr.io/restatedev/restate:1.8.2-actors`,
in place of `make restate`. Any other server refuses a service that has an actor: `make register` then
prints ``unknown field `explicitRecoveryProtocol` ``.

The service speaks HTTP/2 only. To see whether it is up: `curl --http2-prior-knowledge localhost:9080/health`.

The service answers whoever reaches its port. Where others can, let it answer your Restate server alone: the server signs its requests, and
the service checks that with the public key, in an environment variable.

    openssl genpkey -algorithm ed25519 -out private.pem       # keep it out of git
    export RESTATE_REQUEST_IDENTITY_PRIVATE_KEY_PEM_FILE=..   # for the server, which logs its public key: publickeyv1_..
    export RESTATE_IDENTITY_KEYS=publickeyv1_..               # for the service, with commas between several

Anyone else then gets a 401, and only `/health` stays open. A value that isn't a key stops the service at the start. Restate Cloud has a key already, and
shows the public one under Developers > Security. A signature is good for a minute and says nothing of the body: where others can read or change the
traffic, put something with TLS in front of the service.

Any number of handlers can wait at the same time, and one that waits takes no thread. Handlers have as many threads as there are cores, so a long computation belongs in an action: that keeps the cores for the others, and its result is stored.

On SIGTERM or Ctrl-C a service finishes the actions that are running, for up to 9 seconds, and ends.

A handler or action that divides by zero, or reads past the end of a list, takes its process with it. The service runs in two for that
reason: the one you start only starts the other again when it crashes, and Restate has everything that was running continue there. Restate
also tries the handler that crashed again, until you deploy a fix or kill it in the Restate UI, and each time the others are interrupted for
a moment. So use `checked_add`, `get` and the like on what comes from outside. `main` runs in both processes up to `durable.serve`, so open no
port and take no lock before it. Don't keep anything in memory between requests: state belongs in an object.

Addresses and keys come from the environment, by `durable.Settings.get("BANK")` in an action with `needs { durable.Settings }`. Never write
a key in a file here. In a test, `durable.Settings.Of([("BANK", "http://bank")])` says what is set. `std.sys.Env` is refused in actions, as it
can't be used by several at the same time.

## What an action can do

An action that returns a `durable.Request` takes a connection while the server thinks, and no thread. So thousands can go on at once: as
many as the system lets a process have connections (`ulimit -n`), and more wait for their turn. Any other action has a thread while it
runs, and can wait in it. About 250 of those run at once, of all handlers together. `durable.serve(9080, 8)` makes it 8 of each, if
whoever they ask can't take more.

An action can also ask several servers, one after the other or at the same time, and takes no thread either:

    @derive(durable.Act)
    pub fn charge(order: Order, once: str) -> str needs { durable.Http } fails { durable.Trouble } {
        let token: str = durable.ask(durable.post("https://bank/login", "shop", "$once/login"))?
        durable.ask(durable.post<Order, str>("https://bank/charges", order, once).header("authorization", "Bearer $token")?)?
    }

`let answer = request.start()` sends one and goes on, and `answer.wait()?` waits for it. `if`, loops and `catch` work as anywhere. The function is
called again from its first line whenever an answer comes, so it may do nothing but ask, and the compiler refuses the rest. To Restate all of it is one step:
when a request fails, those before it are sent again. What must not be done again although it has the same key is an action of its own.
What an earlier answer says may have changed by then, such as a price, and what is sent after it under the same key with it: a server
that knows the key has to go by the first.

When only some refusals are for good, look at the code:

    match try durable.ask(transfer) {
        .Ok(receipt) => .Moved { receipt },
        .Err(.ForGood(why)) if why.code == 402 || why.code == 410 => .Closed,
        .Err(_) => fail .Retry("neither yes nor no"),
    }

Any other action can do several things at the same time, in tasks of its own. With `needs { std.tasks.Tasks }` it has all of `std.tasks`, such as `scope`, `fork` and `race`:

    @derive(durable.Act)
    pub fn widest(photos: Vec<str>, _once: str) -> u64 needs { Store, std.tasks.Tasks } fails { durable.Trouble } {
        let widths: [Result<u64, durable.Trouble>] = std.tasks.par_map(photos) { photo => try { width(Store.load(photo)?)? } }
        ..
    }

`Store` is a service of your own. Several tasks use it at once, so declare it as a `shareable service`. `main` stays as it is, and a test
that runs such an action provides `std.tasks.PoolTasks`. Only the result of the whole action is stored, and a retry does all
of it again. When each part should be stored by itself, `start` one action for each in the handler. These tasks have the same 250 threads as the
actions, and when all are taken they run one after another. If yours wait for each other, set a lower limit for the actions, so that there are threads left.

# Reference

## What is derived

| | For | Written as |
| --- | --- | --- |
| `@derive(durable.Handler)` | a handler: its name has the service | `fn Shop.checkout(order: Order) -> str needs { durable.Journal } fails { durable.Stop }` |
| `@derive(durable.Object)` | what an object keeps for each key | `struct Stock { count: durable.State<u64> }` |
| `@derive(durable.Handler)` | a handler of it: it takes the object first | `fn Stock.add(stock: Stock, more: u64) -> u64 needs { durable.Exclusive } ..` |
| `@derive(durable.PrivateHandler)` | a handler that only other handlers can call, and nobody from outside | the same |
| `@derive(durable.Act)` | an action, tried until it works or is refused | `fn charge(order: Order, once: str) -> str needs { .. } fails { durable.Trouble }` |
| `@derive(durable.ActForever)` | an action, tried until it works | the same |

Each function takes one value or none beside that, and gives one or none. An action has `once: str` after it, or `_once` when it doesn't use it;
`@durable.Act(at_most: 3) once: str` tries it so many times.

What a handler `needs` says what kind it is. The compiler holds it to that, also in the functions it calls:

| `needs` | The handler | What it may do |
| --- | --- | --- |
| `durable.Journal` | of a service, which keeps nothing | actions, calls, awakeables, timers, the time |
| `durable.Shared` | of an object, and runs beside its others | that, and read state |
| `durable.Exclusive` | of an object, one at a time for each key | that, and write state |
| `durable.Workflow` | the one of a workflow that runs, once for each key. Its others are shared | that, and use promises |
| `durable.Shared, durable.Promises` | a shared one of a workflow | read state, use promises |
| `durable.Actor` | of an actor, one at a time for each key: see "Actors" | read, commit, call and act |
| `durable.Committed` | of an actor, and runs beside its others | only read what was committed |

Give a helper the least that it needs, and more handlers can call it. One that `needs { durable.Reads }` or `{ durable.Writes }` only
touches state. It takes the object as well: `fn left(stock: Stock) -> u64 needs { durable.Reads } fails { durable.Stop }`.

| From a handler | From an action | |
| --- | --- | --- |
| `Shop.checkout.call(x)?` | `charge.run(x)?` | does it, and waits for the result |
| `Shop.checkout.until_done(x)?` | `ActForever` | the same, and again when that was cancelled: for undoing |
| `Shop.checkout.start(x)?` | `charge.start(x)?` | gives a future, to do several at once |
| `Shop.checkout.send(x)?`, `.send_later(x, delay_ms)?` | | doesn't wait for it at all |
| `Shop.checkout_handler` | `charge_action` | it as a value, for tests |
| `Shop.checkout.Serves` | `charge.Acts` | the layer of it: list it in the bundle, after `durable.Nobody` |

An object, and a workflow, takes the key first: `Stock.add.call("book", 1)?`, and in tests `Stock.add_handler.of("book")`.

## In a handler

```blood
// What an object keeps for each key. Its name and those of the fields are for Restate too.
@derive(durable.Object)
pub struct Stock { count: durable.State<u64> }

@derive(durable.Handler)
pub fn Stock.add(stock: Stock, more: u64) -> u64 needs { durable.Exclusive } fails { durable.Stop } {
    let count: u64 = (stock.count.get()? ?? 0).saturating_add(more)
    stock.count.set(count)?
    count
}

// A workflow also has promises: what its handlers tell each other, once, and it stays.
@derive(durable.Object)
pub struct Loan { stage: durable.State<Stage>, decision: durable.Promise<bool> }

// What somebody outside completes.
pub const APPROVAL: durable.Awakeable<bool> = durable.Awakeable { name: "approval" }
```

| | |
| --- | --- |
| `stock.count.get()?`, `.set(v)?`, `.clear()?` | what the object keeps. `get` gives `.None` when there is nothing yet |
| `AWAKEABLE.create()?` | `.id` to give away, `.future` to wait for; `AWAKEABLE.resolve(id, v)?`, `.reject(id, failure)?`, `.is_id(id)` |
| `loan.decision.future()?` | to wait for; `.peek()?` is `.None` when it isn't there yet. `.resolve(v)?`, `.reject(failure)?` from a shared handler, before or after: the second time fails, with the code 409 |
| `future.wait()?`, `future.wait_for(ms)?` | the result; `.None` when it takes longer. Both use the future up |
| `durable.first([a.slot(), b.slot(), durable.timer(ms)?])?` | the index of the first to come. The futures stay, and a timer runs from when it is made |
| `durable.sleep(ms)?`, `durable.now()?`, `durable.random()`, `durable.key()` | |
| `durable.header("x-tenant")` | of the request that began this, `.None` if there is none. Whom a handler calls gets no headers: say it in the input |
| `fail .Failed(durable.Failure { message, code })` | ends the invocation for good. Nothing else in a handler is a failure, and only actions are tried again |

Types of inputs and results have `@derive(durable.Value)`; `durable.Nothing` is for none. A rule goes in the type of a field, and whoever
calls with something else gets a 400: `type Cents = u64 where self >= 1`, with one line for the tests, as in
[`tutorial/14_real.blood`](tutorial/14_real.blood).

## Actors

An actor is an object without a journal. It keeps what it commits, and runs again from its first line when it crashes. Take one
for what lives long or changes often, such as an account or a session, and a handler with a journal for a course of steps, to undo or
to wait for people. [Lesson 16](tutorial/16_actors.blood) has it all. It takes a Restate that knows the protocol of actors.

```blood
@derive(durable.Object)
pub struct Wallet {
    money: durable.Cell<u64>,
    /// By the id of the payment.
    paid: durable.Cell<u64>,
}
```

| | |
| --- | --- |
| `wallet.money.get()?`, `wallet.paid.at(id).get()?`, `wallet.paid.ids()?` | what is committed: one value, one of many, and the ids of those |
| `durable.Actor.commit([wallet.money.set(v), wallet.paid.at(id).clear(), Shop.tell.message(x)])?` | all of it or nothing. `.message_later(x, delay_ms)` as well; for an object the key goes first |
| `Shop.checkout.call_as("name", x)?`, `charge.run_as("name", x)?` | calls it, or performs it, and waits. The name is unique in the handler, and the same when it runs again: then the answer of a call is, too, and an action gets the same `once`. Restate remembers the answer of a call for a day. In a handler with a journal it is `call` and `run` instead |
| `let paid = Bank.pay.start_as("name", x)?`, `let sent = post.start_as("name", x)?`, then `paid.wait()?`, `sent.wait()?` | several at the same time: start all of them, then wait for each. They are `durable.Pending<T>`, and a `Vec` of them will do. An action begins when the actor waits for one |
| `durable.Actor.first([paid.slot(), sent.slot()])?` | the index of the first to come. `wait` has its result, and the others go on |
| `durable.Actor.key()`, `.header("..")`, `.id()`, `.now()?`, `.is_cancelled()?` | the key, a header of the request, the id of the invocation, which is the same when it runs again, the time, which isn't, and whether somebody cancelled it |

- **Whatever comes before a commit happens again after a crash.** Look first at whether it is done: a cell, `.at(id)`, with the
  id of the request, or with `Actor.id()` for this invocation, written by the same commit.
- **A message in a commit is sent once for each commit**, a `call_as` once for each name. There is no other way to send.
- **To undo something, commit a message**: that isn't cancelled, and outlives the actor's crash.
- **Cancelled**, the next call or the one it waits for is cancelled too, and says what it did, until one fails with
  `durable.CANCELLED`. Commits and actions go on. An actor that calls nobody asks, `durable.Actor.is_cancelled()?`, where it can still stop.
- **Of actions at the same time, all are performed again after a crash**, and when one of them has to be tried again. They get the same `once`.
- **Not to wait for ever**, start a call of a handler with a journal that does nothing but `durable.sleep(ms)?`, and take the `first`: see `Family.may_buy` in
  [the wallet](https://github.com/igalshilman/durableblood/blob/main/examples/wallet/wallet.blood). After a crash another one may be the first. So decide by it, commit that, and go by what is committed.
- A handler of an actor that waits holds its key, as an exclusive one. Those that only need `durable.Committed` go on.

### SQL tables

An actor can keep its data in SQL tables: each key has an SQLite database of its own, which Restate stores. Uncomment the line for `sql` in `package.blood` and in
`workspace.blood`, and run `~/.blood/bin/blood pkg lock`. [The warehouse](https://github.com/igalshilman/durableblood/blob/main/examples/warehouse/warehouse.blood) is a whole example.

```blood
@derive(durable.Object)
pub struct Warehouse { stock: sql.Tables }

pub const SCHEMA: Vec<str> = ["CREATE TABLE items (sku TEXT PRIMARY KEY, qty INTEGER NOT NULL)"]
```

| | |
| --- | --- |
| `let db: sql.Db = warehouse.stock.open(SCHEMA)?` | the database as it was committed last |
| `db.query<Item>("SELECT sku, qty FROM items WHERE qty < ?", [sql.value(3)])?`, `.first<Item>(..)?` | the rows, or the first if there is one. `Item` derives `std.Json` and has a field for each column. `true` is stored as 1, so read it as a number |
| `db.commit([sql.run("UPDATE items SET qty = ? WHERE sku = ?", [sql.value(2), sql.value("pen")])])?` | runs the statements and commits what they did: all of it or none. From then on `db` shows it |
| `db.commit([..], [warehouse.seen.set(v), Shop.tell.message(x)])?` | the same, and what else belongs in that commit |
| `state: Warehouse.of("north").stock.holding(SCHEMA, [sql.run("INSERT ..")])?` | in a test, for `Start`: what is there at the start |
| `Warehouse.of("north").stock.left(SCHEMA, end).rows<Item>("SELECT ..") == .Some([..])` | in a law: what is there at the end |

- **Read, decide, change, commit.** Nobody else writes while the handler runs, so you don't need a transaction to read first.
- **To change the tables, add a statement at the end of `SCHEMA`.** It runs once on each database. Never edit one that may have run.
- SQL that is wrong, or breaks a constraint, fails the handler for good. In SQL, `datetime('now')` is when the database was opened, and `random()` is refused.
- It is an SQLite written in Blood, and answers `unsupported SQLite feature` to some of what the other one can do: an index on an expression, `WITH RECURSIVE`, `RIGHT` and `FULL JOIN`, and many subqueries that look at a row outside of them. Write those as a join.
- SQLite reads the pages that a statement needs, when it needs them, so an index helps here as it does anywhere. A process remembers what it read, in memory (256 MiB, or `RESTATE_SQL_CACHE_MEMORY`) and in a temporary file (1 GiB, or `RESTATE_SQL_CACHE_DISK`). A commit writes what changed.
- Open the tables once in a handler: if it opens them twice and writes by both, the second commit fails. A commit that failed did nothing, and `db` goes on from what was committed before.
- A key can have 1 GiB. But what one commit changes is in memory until it is written, several times over, so change a lot in several commits, and leave `VACUUM` to small tables.
- A handler that only reads runs what is new in `SCHEMA` each time, until a handler commits.

### Testing actors

A test has an actor crash once, wherever it waits: `crashes: 1` in `Start`, unless you say `0`. `end.performed(..)` tells what
the world saw, twice after a crash, and `end.asked(..)` and `end.called(..)` count what goes by the same name once.

## In an action

| | |
| --- | --- |
| `fail .Retry(why)`, `fail .ForGood(failure)` | try again, or don't |
| `durable.post(url, input, once)` | a request to return, `-> durable.Request<Out>`, with JSON there and back: a 4xx is `.ForGood`, and so is a redirect, which isn't followed; busy (408, 409, 425, 429), broken, away or silent for a minute is tried again. Without an answer to read, `Out` is `durable.Nothing` |
| `durable.request(http.ClientRequest.get(url), once)` | any other request |
| `.header("authorization", "Bearer $key")?`, `.within(ms)`, `.or(404, value)` | what goes along (then it `fails { durable.Trouble }`), how long the server has, and what a status means |
| `charge(order, "key").asks`, `.answered(status, body)` | in a test: what is sent (`url`, `body`, `headers`), and what comes of an answer |
| `durable.ask(request)?`, `request.start()`, `answer.wait()?` | in an action that `needs { durable.Http }`: sends it and waits, or goes on in between. Each `post` needs a key of its own, such as `"$once/login"` |
| `provide { durable.Http.Answers([(200, "\"token\""), (402, "")]) }` | in a test: what servers say to one request after the other, for calling such a function. `durable.Asked.all()` is what they were asked, each with `url`, `body`, `headers` and `method` |
| `ACTION.perform(input, once)` | in a test that provides the real `Actions`: performs one that has a thread. `std.sys.Stdio.Capture` is a console, that `std.sys.Stdio.CaptureControl.stderr_text()?` reads |
| `stories.expect_performed_by_actions()` | in a test, with the real actions: each that the stories ask for is there |

## In the world of a test

`{ durable.Anything, Shop.Handlers }` needs no world: an action may give any small value of its type, which is each variant
of an enum, both `bool`s, 1 and then a million, one text, an empty list and one of one. Whoever gets the id of an awakeable
by an action completes it with any small value, sooner or later: but always in the end. To say more, write a layer
`World: durable.Actions`, for `{ durable.Journal.Model, Shop.Handlers, World }`. What it doesn't mention is as above.

```blood
priv layer World: durable.Actions {
    fn perform(mut call: durable.Performing) fails { durable.Trouble } {
        call.on(charge_action) { order, _ => if order.cents > 1000 { fail .ForGood(durable.Failure { message: "too much", code: 402 }) } else { "payment-1" } }?
    }
}
```

| | |
| --- | --- |
| `call.on(ACTION) { input, once => answer }` | always the same for the same input |
| `call.on_any(ACTION) { input => [a, b] }` | one or the other, such as when polling; `[]` is as if it weren't mentioned |
| `call.on(ACTION) { _, _ => fail .ForGood(failure) }?` | refuses; with `?` after it |
| `call.on_call(HANDLER) { input => answer }`, `call.any_call(HANDLER)` | instead of running that handler |
| `call.never(AWAKEABLE)` | nobody ever answers |
| `if call.input_of(ASK) is .Some(question) { call.completes(APPROVAL, question.approval, true) }` | with this, sooner or later; `.rejects(AWAKEABLE, id, failure)` as well. After the `on` of the action, not in it |

## What a test explores

`durable.check(HANDLER, input, start) { mut stories => .. }` goes through all stories, and then again with each step left
out, as if there was nothing whenever a handler looks (`.get`, `.ids`, `.peek`), with each value changed, also how long
a timer is, and once with answers of people that come at a bad time. If the test has a protocol, `check` also tries that somebody cancels, that a call is dropped, and that two
things fail, and asks the protocols alone about it. `let stories = durable.explore(HANDLER, input, start)` only does the first, for a narrow question.

| `durable.Start` | |
| --- | --- |
| `state: [Stock.of("book").count.holding(1)]` | what objects hold: each is a `durable.Held`. `Stock.of(..)` is for tests: a handler only gets at its own object, by the `stock` that it is given |
| `headers: [("x-tenant", "acme")]` | what the request says beside its input |
| `beside: [CHECKOUT.with(another)]` | who else calls at the same time: whenever two calls share an object |
| `whatever: ["send.text"]` | what may be anything: `ACTION.field`, `Service/handler.field`, a state or a cell with all its parts, `timer` for how long the waits are, or `returns` |
| `too_late: ["verdict while pay_out"]` | an answer that nobody has to hear any more at that time; `["verdict"]` is any time that it isn't heard |
| `cancellations: 1` | somebody cancels it while it waits, or whoever is `beside`. Off for laws unless you say so: do it for whatever has something to undo |
| `dropped: 1` | also off: a call or a `send` is cancelled before it starts, and never does |
| `early: 1` | also off: an answer or a deadline is there while the handler waits for something else. Use laws there: a protocol takes an answer for heard when it is there |
| `lost_answers`, `failures` | 1 unless you say so. For "too many stories", or many seconds, see "Long workflows" |

## Laws and protocols

| | |
| --- | --- |
| `stories.expect_follows(HANDLER, protocol)` | each invocation of it follows the protocol |
| `stories.expect_always("..") { end => .. }` | at each ending. Also fails for a handler that hangs, never ends, isn't deterministic, or never waits for an action it started |
| `stories.expect_at_any_moment("..") { now => .. }` | while things go on: "one at a time". Also between two writes, if a handler beside it could look. It doesn't mind who waits forever |
| `stories.expect_sometimes("..") { end => .. }` | the test gets where it matters |

| A law asks | |
| --- | --- |
| `end.outcome` | `.Returned(value)`, `.Failed(failure)`, or `.Running` at a moment before the end; a `match` needs `_ => ..` as well |
| `end.asked(ACTION)`, `end.called(HANDLER)` | the inputs the handlers decided on, once each: for "at most once", and "with this" |
| `end.performed(ACTION)` | the inputs the world saw: twice when it ran again after a crash, none when it failed before it did anything |
| `end.gave(ACTION)`, `end.failed(ACTION)` | the answers that came back, and the inputs of those that failed for good. One that was cancelled is in neither |
| `end.answers(AWAKEABLE)` | what people said, and the handler heard |
| `end.resolved(AWAKEABLE)`, `end.rejected(AWAKEABLE)` | what handlers told whoever waits for it |
| `end.returned(HANDLER)`, `end.outcomes(HANDLER)` | what callers got, and how every invocation ended: only this has those `beside` |
| `end.state(Stock.of("book").count)`, `end.promise(Loan.of("a1").decision)` | what an object holds, and what a promise was resolved with, if it was |
| `end.was_cancelled()`, `end.story()` | |
| `end.time()` | milliseconds since the start, which is 0. Timers that are over move the clock, and an actor that crashes, by a second |

Prefer evidence (`performed`, `state`) to what the handler says of itself. A law that needs a loop, or `all` with something
from outside, goes in a function: a closure in a closure can't use what the outer one does.

A protocol goes through the variants of an enum with `@derive(durable.States, Copy)`, from the first one on.

| In a protocol | |
| --- | --- |
| `ACTION.asked()`, `HANDLER.asked()` | the handler decided on it; `HANDLER.of(key)` for one object, `.asked().with(input)` for one input. `until_done` asks again after it was cancelled: with `dropped: 1` that takes a rule from the state to itself |
| `.gave()`, `.gave().with(value)`, `.failed()` | what came back, of an action, a call or an awakeable |
| `durable.passed(ms)` | a timer of that length is over: nobody answered in time |
| `.may_return([state, ..])`, `.may_fail([state, ..])` | where the handler may end; cancelled is failed |
| `.on(state, HANDLER.returned().with(value), next)` | where the handler that follows the protocol may itself return just this |

What a rule asks for with `asked` is forbidden in every state without such a rule, and so is ending where the protocol
doesn't say it may. Of the rules that fit, the first counts. Results and timers without a rule change nothing.

`blood test app_tests.blood --show-output` tells all of a long message.
