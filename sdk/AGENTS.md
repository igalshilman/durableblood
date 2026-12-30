# Writing a service with `durable`

A service is one contract and two layers. Start from the example that is closest:

| `examples/` | shows |
| --- | --- |
| `transfer` | calls between objects, and undoing them |
| `shop` | the same with an action that costs money, and a person who approves |
| `escrow` | money that is held until people decide, with deadlines, a dispute, and refunds |
| `signup` | waiting for days, with reminders |
| `lock` | an object that others wait for |
| `agent` | a loop with a model, tools at once, and a person who approves |

| Part | What it does | What it may touch |
| --- | --- | --- |
| **Contract**: constants | names each handler, action, state and awakeable once, with its types | nothing |
| **`Handlers`** layer | decides | the journal: a clock, a random number or a socket doesn't compile |
| **`Actions`** layer | does one thing to the world per action | whatever it `needs` |

```blood
pub const CHARGE: durable.Action<Order, str> = durable.Action { name: "charge" }
pub const CHECKOUT: durable.Handler<Order, str> = durable.Handler { service: "Shop", name: "checkout" }
// An object: one `.Exclusive` handler at a time for each key, and what it keeps.
pub const RESERVE: durable.Handler<durable.Nothing, bool> = durable.Handler { service: "Stock", name: "reserve", kind: .Exclusive }
pub const COUNT: durable.State<u64> = durable.State { service: "Stock", name: "count" }

priv fn checkout(order: Order) -> str needs { durable.Journal } fails { durable.Stop } {
    CHARGE.run(order)?
}

pub layer Shop.Handlers: durable.Handlers needs { durable.Journal } {
    fn serve(mut call: durable.Serving) fails { durable.Stop } { call.on(CHECKOUT) { order => checkout(order)? }? }
}
pub layer Shop.Actions: durable.Actions {
    fn perform(mut call: durable.Performing) fails { durable.Trouble } { call.on(CHARGE) { order, once => pay(order, once)? }? }
}
// in main
provide { Shop.Actions, durable.Live, Shop.Handlers } { durable.serve()? }
```

## What a handler can do

| | |
| --- | --- |
| `ACTION.run(x)?` | do it, once; `ACTION.start(x)?` gives a future, to do several at once |
| `HANDLER.call(x)?`, `.start(x)?`, `.send(x, delay_ms)?` | call another; `HANDLER.of(key)` for one of an object |
| `STATE.get()?`, `.set(v)?`, `.clear()?` | what the object keeps; only an `.Exclusive` handler writes |
| `AWAKEABLE.create()?` | `.id` to give away, `.future` to wait for; `AWAKEABLE.resolve(id, v)?`, `.reject(id, failure)?`, `.is_id(id)` |
| `future.wait()?`, `future.wait_for(ms)?` | the result; `.None` when it takes longer. Both use the future up |
| `durable.first([a.slot(), b.slot(), durable.timer(ms)?])?` | the index of the first to come. The futures stay |
| `durable.sleep(ms)?`, `durable.now()?`, `durable.random()`, `durable.key()` | |

- Types that cross the contract derive `std.Json`; use `durable.Nothing` for none.
- `fail .Failed(durable.Failure { message, code })` ends the invocation for good. In a handler nothing
  else is a failure, and nothing in it is retried but actions.
- To undo things, catch `durable.Stop.Failed(why) => ..` and pass the rest on with `_ => ?`:
  `.Interrupted` isn't yours to handle.
- An action fails with `.Retry(why)` or `.ForGood(failure)`. Its `retry` says how long it is tried:
  `.UntilRefused`, `.AtMost(n)`, or `.Forever` for what undoes things.
- An action can run again although it worked, when its answer got lost. Give `once` to the other side as
  an idempotency key. It can also fail for good although it worked: undo it all the same.
- `.Forever` is also for money, with a "no" as an answer, such as `enum Payout { Paid { id: str }, Closed }`:
  then it is always known whether it moved. Failing with `.ForGood` there is a mistake: it is tried again.
- A timer runs from `durable.timer(ms)?` on. Its slot can be waited for more than once, and beside others.
- `first` gives the one that came first. But of those that came before an earlier wait was over, it gives the
  one that is listed first: so list what must win, such as an answer, before the deadline.
- Two calls are two invocations, also with the same input. For once per order, make it an `.Exclusive` handler
  of an object with the order's id as key, that remembers in its state that it did.
- A cancellation comes once, as `.Failed(why)` with `why == durable.CANCELLED`, from the next thing the
  handler waits for. An action that is tried `.Forever` and the state aren't interrupted. A call isn't
  either: the callee is cancelled, and its answer says what it did all the same. So undo what was done, and
  end; waits after that work as ever.
- An object that waits for itself, or two that wait for each other, wait forever: `.send` instead.
- Check an id that comes from outside with `is_id` before you keep it. Restate can't use any other.

## Work in this order

1. The contract: types and constants. `blood check` takes a second.
2. What has to hold, as a test: a protocol and laws. Write them from the task, not from the handler.
3. The handler. `blood test examples/NAME` tells the shortest story that breaks a law, the rules that are
   never used, and the steps of the handler that no law would miss.
4. Read the story, and decide which is wrong, the handler or the law. Never drop a law to get green.
5. The real `Actions` and `main`, then `blood lint` and `blood build NAME.main -o /tmp/NAME --dev`.

## Test it: every story, not an example

`durable.check` runs a handler through everything that can happen: a crash at any point, every order of
results, lost answers, failures, cancellations. The handlers it calls run too, each object with its state.
Then it does so again without each step the handlers take, one at a time: the laws have to break. No server,
no time that passes, milliseconds.

```blood
/// The world of the test: any small value of its type, for whatever isn't said here.
priv layer World: durable.Actions {
    fn perform(mut call: durable.Performing) fails { durable.Trouble } {
        call.on(CHARGE) { order, _ => "payment-${order.id}" }     // when the answer has to follow from the input
        call.any(REFUND)
        call.any(ASK)
        call.any_answer(APPROVAL)                                 // whoever got its id may complete it
    }
}

/// The states of what matters: here, the money of an order.
@derive(Copy, Eq, Show)
priv enum Money { Untouched, Asked, Paid, Back }

priv fn money() -> durable.Protocol<Money> {
    durable.protocol<Money>(.Untouched)
        .on(.Untouched, CHARGE.asked(), .Asked)
        .on(.Asked, CHARGE.gave(), .Paid)
        .on(.Asked, REFUND.asked(), .Back)                        // cancelled: nobody knows whether it is paid
        .may_return(.Paid)
        .may_fail(.Untouched)
        .may_fail(.Back)
}

test "money and goods change hands together, or not at all" {
    provide { durable.Journal.Model, Shop.Handlers, World } {
        durable.check(CHECKOUT, order, durable.Start {
            state: [COUNT.of("book").holding(1)],
            beside: [CHECKOUT.with(another)],                     // at the same time
            bounds: durable.Bounds { cancellations: 1 },
        }) { mut stories =>
            stories.expect_follows(CHECKOUT, money())
            stories.expect_always("sold, or still there") { end => sold(end) + (end.state(COUNT.of("book")) ?? 0) == 1 }
            stories.expect_sometimes("a refund") { end => !end.performed(REFUND).is_empty() }
        }
    }
}
```

| In a protocol | |
| --- | --- |
| `ACTION.asked()`, `HANDLER.asked()` | the handler decided on it; `HANDLER.of(key)` for one object, `.asked(.Some(input))` for one input |
| `.gave()`, `.gave(.Some(value))`, `.failed()` | what came back; also of an awakeable |
| `durable.passed(ms)` | a timer of that length is over: nobody answered in time |
| `.may_return(state)`, `.may_fail(state)` | where the handler may end; cancelled is failed |
| `.on(state, HANDLER.returned(.Some(value)), next)` | where it may return just this |

What a rule asks for with `asked` is forbidden in every state without such a rule, for any input and any object;
and so is ending where the protocol doesn't say it may. Of the rules that fit, the first counts. Results and
timers without a rule change nothing. A rule that is never used fails the
test: either it is wrong, or the test doesn't get there. Use one protocol for each thing that has a life of its
own, such as the money and the approval. Each invocation follows it by itself; what several do together is for
laws.

| The world | |
| --- | --- |
| `call.on(ACTION) { input, once => answer }` | always the same for the same input |
| `call.on_any(ACTION) { input => [a, b] }` | one or the other, such as when polling |
| `call.any(ACTION)`, `call.any_call(HANDLER)` | any small value: each variant of an enum, both `bool`s, one number, one text, an empty list and one of one. The type derives `std.Draw` |
| `call.on(ACTION) { _, _ => fail .ForGood(failure) }?` | refuses; with `?` after it |
| `call.on_call(HANDLER) { input => answer }` | instead of running that handler |
| `call.any_answer(AWAKEABLE)` | whoever gets the id by an action completes it, with any small value, sooner or later: but always in the end. Leave it out for somebody who never answers |
| `call.completes(AWAKEABLE, id, value)`, `.rejects(AWAKEABLE, id, failure)` | with this |

| A law can ask | |
| --- | --- |
| `end.outcome` | `.Returned(value)` or `.Failed(failure)`; a `match` needs `_ => ..` as well, for what can't be in a law |
| `end.asked(ACTION)`, `end.called(HANDLER)` | the inputs the handlers decided on, once each, of all invocations: for "at most once" |
| `end.performed(ACTION)` | the inputs the world saw: again when an answer got lost, none when it failed before |
| `end.failed(ACTION)`, `end.answers(AWAKEABLE)` | the inputs of those that failed for good, what people said |
| `end.returned(HANDLER)` | the answers that callers got |
| `end.outcomes(HANDLER)` | how every invocation of it ended; `HANDLER.of(key)` for one object |
| `end.state(STATE.of(key))`, `end.time()`, `end.was_cancelled()`, `end.story()` | |

- `expect_always` also fails for a handler that hangs, never ends, isn't deterministic, or never waits for
  an action it started. That somebody could cancel it is no way out. It prints the simplest story that breaks
  the law: read it as the bug report.
- `expect_at_any_moment` checks a law while things go on: "one at a time" is about moments, not endings.
  It doesn't mind who waits forever: "no money moves until the arbiter decides", in a world where nobody does.
- `expect_sometimes` sees to it that the tests get where it matters: a law about what never happens proves
  nothing.
- "no law would notice: X leaves out: Y": say what Y is for, with a rule or a law. A timer that is left out
  is never over: so this is how a deadline is tested. What isn't left out are reads and awakeables. Laws about evidence
  (`performed`, `state`) are better than laws about what the handler says of itself.
- `durable.explore(HANDLER, input, start)` gives the same `stories` without leaving anything out, for a
  narrow question. Bind them to a name first: `let stories = ..`.
- Explore with `early: 1` when the handler waits for one thing after the other: then an answer, or a deadline,
  may be there while it waits for something else. It shows who no longer listens to an answer
  (`end.answers(AWAKEABLE)`), and who lists a deadline before the answer. Use laws there: a protocol takes an
  answer for heard when it is there.
- Check with `cancellations: 1`, and with `beside` whenever two calls share an object.
- A law that needs a loop goes in a function of its own.
- The real `Actions` have a test as well: `ACTION.perform(input)` performs one, and
  `stories.expect_performed_by_actions()`, where they are provided, sees that none is missing.
- "Too many stories", or seconds: make the input smaller, or check twice, each time with other bounds at 0
  (`lost_answers` and `failures` are 1 unless you say so, `cancellations` and `early` 0).
- What it doesn't tell: whether new code can replay the journals that old code wrote. Let invocations end
  on the old deployment, as with any Restate SDK.

## Commands

`blood check`, `blood test` (`--show-output` for all of a long message), `blood lint`, `blood run shop.main` (at `PORT`, or 9080). Then register it with
Restate: `restate deployments register --use-http1.1 http://localhost:9080`. It needs a server that
speaks version 9 of the service protocol. `blood guide language` is the reference of the language.
