# Writing a service with `durable`

A service decides what happens, and survives whatever does: a crash, a lost answer, a person who takes a week.
You write functions, and the laws that have to hold; `make try` explores every way it can go, in seconds, without a
server. New to it? `../tutorial/` has a lesson for each idea.

| Part | File | What it does | What it may touch |
| --- | --- | --- | --- |
| **Handlers** | `NAME.blood` | decide | the journal: a clock, a random number or a socket doesn't compile |
| **Actions** | `main.blood` | do one thing to the world each | whatever they `need` |
| **Laws** | `NAME_tests.blood` | say what has to hold, however things go | a world that you make up |

Both are functions with a `@derive`, and the compiler makes the rest from their signature.

## The steps

1. **`make new NAME=invoice`** makes `examples/invoice`, with all three. It compiles, and its test asks for a law.
   Read the example that is closest:
   `transfer` (calls between objects, and undoing them), `shop` (money over HTTP, stock, a person who approves),
   `escrow` (money that is held until people decide, deadlines, refunds), `signup` (waiting for days, reminders),
   `lock` (an object that others wait for), `agent` (a loop with a model, tools at once, a person who approves).
2. **The signatures** of the actions and handlers, and the types, from the task. A body may `fail .ForGood(..)` for now.
3. **The laws, before the handler**, from the task as well: a protocol for each thing that has a life of its own, such
   as the money, and laws for what several do together. With `durable.Anything` all that comes from outside may be any
   small value of its type; write a world of your own only for what has to fit the input.
4. **The handlers.** Then `make try NAME=invoice`, again and again. It tells
   - the simplest story that breaks a law. Read it as a bug report, and decide which is wrong, the handler or the law.
     Never drop a law to get green;
   - `no law would notice: Shop/checkout leaves out: refund`: say what the refund is for, with a rule or a law;
   - `no law would notice: Shop/checkout gets it wrong: charge.cents (such as 1501 instead of 1500)`: the same for what
     it says. When that may really be anything, such as the wording of a mail, name it: `whatever: ["send.text"]`;
   - `nobody hears leave when it comes while charge`: somebody answers while the handler does something else, and it never
     looks at that again. Listen once more, or declare it, with a comment that says why: `too_late: ["leave while charge"]`;
   - `no test gets to Shop.cancel`: a handler or an action that isn't in any story. It may be green and do nothing right;
   - rules that are never used, functions that no bundle has, and names that are taken twice.
5. **The bodies of the actions**, with a test of their own (`shop` has one). `durable.post` asks a server over HTTP, and
   `make try` tells which of these no test performs.
6. **`make fast`**, for everything here. `blood run invoice.main` serves it at `PORT`, or 9080; then
   `restate deployments register --use-http1.1 http://localhost:9080`. That needs a server with protocol V7 to V9,
   such as 1.8.

```blood
// invoice.blood: what the handlers decide
@derive(durable.Service)
pub fn Invoice.pay(order: Order) -> str needs { durable.Journal } fails { durable.Stop } {
    charge.run(order) catch {
        // It may be paid all the same: when its answer got lost, or this is a cancellation.
        durable.Stop.Failed(why) => { refund.run(order.id)?; fail .Failed(why.clone()) },
        _ => ?,
    }
}

pub bundle Invoice.Handlers = { durable.Nobody.Serves, Invoice.pay.Serves }

// main.blood: what the actions do
provide { http.DnsLookup, http.ClientFetch(durable.ANY_SERVER), Invoice.Actions, durable.Live, Invoice.Handlers } { durable.serve()? }

@derive(durable.Act)
pub fn charge(order: Order, once: str) -> str needs { http.Client } fails { durable.Trouble } { durable.post<Order, str>("https://bank/charges", order, once)? }

@derive(durable.ActForever)
pub fn refund(id: str, once: str) needs { http.Client } fails { durable.Trouble } { let _ = durable.post<str, durable.Nothing>("https://bank/refunds", id, once)? }

pub bundle Invoice.Actions = { durable.Nobody.Acts, charge.Acts, refund.Acts }

// invoice_tests.blood: what has to hold
priv bundle Test = { durable.Anything, Invoice.Handlers }

@derive(durable.States, Copy)
priv enum Money { Untouched, Asked, Paid, Back }

priv fn money() -> durable.Protocol<Money> {
    durable.protocol<Money>()
        .on(.Untouched, charge_action.asked(), .Asked)
        .on(.Asked, charge_action.gave(), .Paid)
        .on(.Asked, refund_action.asked(), .Back)
        .may_return([.Paid])
        .may_fail([.Back])
}

test "who pays has it, and who doesn't has the money" {
    provide { Test } {
        durable.check(Invoice.pay_handler, order, durable.Start { cancellations: 1 }) { mut stories =>
            stories.expect_follows(Invoice.pay_handler, money())
            stories.expect_always("it is this order") { end => end.asked(charge_action) == [order.clone()] && (end.asked(refund_action).is_empty() || end.asked(refund_action) == [order.id.clone()]) }
            stories.expect_always("and its payment") { end => if end.outcome is .Returned(id) { end.gave(charge_action) == [id.clone()] } else { true } }
        }
    }
}
```

## What goes wrong

- **An action can run again although it worked**, when its answer got lost. Give `once` to the other side as an
  idempotency key; `durable.post` does.
- **It can fail for good although it worked.** Undo it all the same, by an action that is `ActForever`.
- **For money with a "no" as an answer, use `ActForever` and an enum**, such as `Payout { Paid { id: str }, Closed }`: then it is
  always known whether it moved. Failing with `.ForGood` there is a mistake: it is tried again.
- **A cancellation comes once**, as `.Failed(why)` with `why == durable.CANCELLED`, from the next thing the handler waits
  for. Undo what was done, and end; waits after that work as ever. An `ActForever` and the state
  aren't interrupted. A call isn't either: the callee is cancelled, and its answer says what it did.
- **A call or a `send` that is cancelled before it starts never does**, and after a `send` nobody hears of it. What has to
  happen, such as giving back what was taken, is `Stock.add.until_done("book", 1)?`: it asks again when it was
  cancelled. `dropped: 1` looks for this.
- **`.Interrupted` isn't yours to handle**: catch `durable.Stop.Failed(why)`, and pass on the rest with `_ => ?`.
- **Two calls are two invocations**, also with the same input. For once per order, make it an `Exclusive` handler of
  an object with the order's id as key, that remembers in its state that it did.
- **Objects that wait for each other**, or one that waits for itself, wait forever: `.send` instead.
- **In `first`, list what must win first**: an answer before its deadline. Of those that came before an earlier wait
  was over, it gives the one that is listed first.
- **An id from outside** has to be checked with `is_id` before it is kept.
- **Blood moves values into lists, structs and enums**: `[order.clone()]`, `.Some(id.clone())`.
- **An answer can come while the handler does something else**: `durable.first([link.future.slot(), durable.timer(0)?])? == 0`
  tells whether it is there already.
- **A killed invocation undoes nothing**, and no test here tells.
- **New code can't replay the journals of old code**, and no test here tells. Let invocations end on the old deployment.

- **Whoever holds an object makes everybody else wait**: an `Exclusive` handler that runs an action nobody answers has it
  forever, as trying again has no end. Give such an action `at_most`, or pass it on with `.send`. No test here tells.
- **Time passes while anything goes on**, not only in `sleep`: whatever is compared with `now()` may be over after the
  next action. A cancellation doesn't interrupt `now()`.

## Long workflows

Three periods with three tries each, a person and a cancellation are too many stories for one test. So:

- **Give the world a parameter**, such as the period in which the card is declined: `priv layer World(bad: u64): durable.Actions`.
  Check each, with a protocol that has the same parameter.
- **Check the handlers of an object alone**, and answer for them in the test of who calls them: `call.on_call(HANDLER)`.
- **For a course of events**, such as three bids in a row, write a handler in the tests that makes these calls, with
  `@derive(durable.Service)` and its `.Serves` in the `provide` of the test.
- **Write numbers of the task out again in the tests**, or nobody notices a wrong constant.
- **A law sees stories that can't be**, as `check` leaves steps out: don't subtract or index in it without looking first.

# Reference

## What is derived

| | For | Its signature |
| --- | --- | --- |
| `@derive(durable.Service)` | a handler | `fn Shop.checkout(order: Order) -> str needs { durable.Journal } fails { durable.Stop }` |
| `@derive(durable.Exclusive)` | a handler of an object: one at a time for each key | `fn Stock.add(more: u64) -> u64 ..` |
| `@derive(durable.Shared)` | a handler beside those, that only reads | `fn Stock.left() -> u64 ..` |
| `@derive(durable.Act)` | an action, tried until it works or is refused | `fn charge(order: Order, once: str) -> str needs { .. } fails { durable.Trouble }` |
| `@derive(durable.ActForever)` | an action, tried until it works | the same |

Each takes one value or none, and gives one or none. An action has `once: str` after it, or `_once` when it doesn't use it;
`@durable.Act(at_most: 3) once: str` tries it so many times.

| From a handler | From an action | |
| --- | --- | --- |
| `Shop.checkout.call(x)?` | `charge.run(x)?` | does it, and waits for the result |
| `Shop.checkout.until_done(x)?` | `ActForever` | the same, and again when that was cancelled: for undoing |
| `Shop.checkout.start(x)?` | `charge.start(x)?` | gives a future, to do several at once |
| `Shop.checkout.send(x)?`, `.send_later(x, delay_ms)?` | | doesn't wait for it at all |
| `Shop.checkout_handler` | `charge_action` | it as a value, for tests |
| `Shop.checkout.Serves` | `charge.Acts` | the layer of it: list it in the bundle, after `durable.Nobody` |

An object takes the key first: `Stock.add.call("book", 1)?`, and in tests `Stock.add_handler.of("book")`.

## In a handler

```blood
// What an object keeps, and what somebody outside completes: the names are for Restate.
pub const COUNT: durable.State<u64> = durable.State { service: "Stock", name: "count" }
pub const APPROVAL: durable.Awakeable<bool> = durable.Awakeable { name: "approval" }
```

| | |
| --- | --- |
| `STATE.get()?`, `.set(v)?`, `.clear()?` | what the object keeps; only an `Exclusive` handler writes |
| `AWAKEABLE.create()?` | `.id` to give away, `.future` to wait for; `AWAKEABLE.resolve(id, v)?`, `.reject(id, failure)?`, `.is_id(id)` |
| `future.wait()?`, `future.wait_for(ms)?` | the result; `.None` when it takes longer. Both use the future up |
| `durable.first([a.slot(), b.slot(), durable.timer(ms)?])?` | the index of the first to come. The futures stay, and a timer runs from when it is made |
| `durable.sleep(ms)?`, `durable.now()?`, `durable.random()`, `durable.key()` | |
| `fail .Failed(durable.Failure { message, code })` | ends the invocation for good. Nothing else in a handler is a failure, and only actions are tried again |

Types of inputs and results have `@derive(durable.Value)`; `durable.Nothing` is for none.

## In an action

| | |
| --- | --- |
| `fail .Retry(why)`, `fail .ForGood(failure)` | try again, or don't |
| `durable.post<In, Out>(url, input, once)?` | JSON there and back: a 4xx is `.ForGood`, busy (408, 409, 425, 429), broken, away or silent for 20 s is `.Retry`. For an answer without a body `Out` is `durable.Nothing`. It `needs { http.Client }` |
| `ACTION.perform(input, once)` | in a test: performs one. `http.Client.Stub` is a server that isn't there |
| `stories.expect_performed_by_actions()` | in a test, with the real actions: each that the stories ask for is there |

## In the world of a test

`{ durable.Anything, Shop.Handlers }` needs no world: an action may give any small value of its type, which is each variant
of an enum, both `bool`s, one number, one text, an empty list and one of one. Whoever gets the id of an awakeable
by an action completes it with any small value, sooner or later: but always in the end. To say more, write a layer
`World: durable.Actions`, for `{ durable.Journal.Model, Shop.Handlers, World }`. What it doesn't mention is as above.

| | |
| --- | --- |
| `call.on(ACTION) { input, once => answer }` | always the same for the same input |
| `call.on_any(ACTION) { input => [a, b] }` | one or the other, such as when polling; `[]` is as if it weren't mentioned |
| `call.on(ACTION) { _, _ => fail .ForGood(failure) }?` | refuses; with `?` after it |
| `call.on_call(HANDLER) { input => answer }`, `call.any_call(HANDLER)` | instead of running that handler |
| `call.never(AWAKEABLE)` | nobody ever answers |
| `call.completes(AWAKEABLE, id, value)`, `.rejects(AWAKEABLE, id, failure)` | with this |

## What a test explores

`durable.check(HANDLER, input, start) { mut stories => .. }` goes through all stories, and then again with each step left
out and each value changed, and once with answers of people that come at a bad time. `let stories = durable.explore(HANDLER, input, start)` only does the first, for a narrow question.

| `durable.Start` | |
| --- | --- |
| `state: [COUNT.of("book").holding(1)]` | what objects hold: each is a `durable.Held` |
| `beside: [CHECKOUT.with(another)]` | who else calls at the same time: whenever two calls share an object |
| `whatever: ["send.text"]` | what may be anything: `ACTION.field`, `Service/handler.field`, a state, or `returns` |
| `too_late: ["verdict while pay_out"]` | an answer that nobody has to hear any more at that time; `["verdict"]` is any time that it isn't heard |
| `cancellations: 1` | somebody cancels it while it waits. Off unless you say so: do it for whatever has something to undo |
| `dropped: 1` | also off: a call or a `send` is cancelled before it starts, and never does |
| `early: 1` | also off: an answer or a deadline is there while the handler waits for something else. Use laws there: a protocol takes an answer for heard when it is there |
| `lost_answers`, `failures` | 1 unless you say so. "Too many stories", or seconds: make the input smaller, or check twice, with other bounds at 0 |

## Laws and protocols

| | |
| --- | --- |
| `stories.expect_follows(HANDLER, protocol)` | each invocation of it follows the protocol |
| `stories.expect_always("..") { end => .. }` | at each ending. Also fails for a handler that hangs, never ends, isn't deterministic, or never waits for an action it started |
| `stories.expect_at_any_moment("..") { now => .. }` | while things go on: "one at a time". It doesn't mind who waits forever |
| `stories.expect_sometimes("..") { end => .. }` | the test gets where it matters |

| A law asks | |
| --- | --- |
| `end.outcome` | `.Returned(value)` or `.Failed(failure)`; a `match` needs `_ => ..` as well |
| `end.asked(ACTION)`, `end.called(HANDLER)` | the inputs the handlers decided on, once each: for "at most once", and "with this" |
| `end.performed(ACTION)` | the inputs the world saw: again when an answer got lost, none when it failed before |
| `end.gave(ACTION)`, `end.failed(ACTION)` | the answers that came back, and the inputs of those that failed for good |
| `end.answers(AWAKEABLE)`, `end.returned(HANDLER)`, `end.outcomes(HANDLER)` | what people said, what callers got, how every invocation ended: also of those `beside` |
| `end.state(STATE.of(key))`, `end.was_cancelled()`, `end.story()` | |
| `end.time()` | milliseconds since the start, which is 0: only timers that are over move the clock |

Prefer evidence (`performed`, `state`) to what the handler says of itself. A closure in a closure can't use what the outer one does: a law that needs a loop, or `all` with
something from outside, goes in a function.

A protocol goes through the variants of an enum with `@derive(durable.States, Copy)`, from the first one on.

| In a protocol | |
| --- | --- |
| `ACTION.asked()`, `HANDLER.asked()` | the handler decided on it; `HANDLER.of(key)` for one object, `.asked().with(input)` for one input |
| `.gave()`, `.gave().with(value)`, `.failed()` | what came back; also of an awakeable |
| `durable.passed(ms)` | a timer of that length is over: nobody answered in time |
| `.may_return([state, ..])`, `.may_fail([state, ..])` | where the handler may end; cancelled is failed |
| `.on(state, HANDLER.returned().with(value), next)` | where it may return just this |

What a rule asks for with `asked` is forbidden in every state without such a rule, and so is ending where the protocol
doesn't say it may. Of the rules that fit, the first counts. Results and timers without a rule change nothing.

`blood guide language` is the reference of the language; `blood test examples/NAME --show-output` tells all of a long message.
