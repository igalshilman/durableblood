# Writing a service with `durable`

A service is one contract and two layers. Start from the example that is closest:

| `examples/` | shows |
| --- | --- |
| `transfer` | calls between objects, and undoing them |
| `shop` | the same with an action that costs money, and a person who approves |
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
  an idempotency key.
- A cancellation comes once, as `.Failed(why)` with `why == durable.CANCELLED`, from the next thing the
  handler waits for. An action that is tried `.Forever` and the state aren't interrupted. A call isn't
  either: the callee is cancelled, and its answer says what it did all the same. So undo what was done, and
  end; waits after that work as ever.
- An object that waits for itself, or two that wait for each other, wait forever: `.send` instead.
- Check an id that comes from outside with `is_id` before you keep it. Restate can't use any other.

## Test it: every story, not an example

`durable.explore` runs a handler through everything that can happen: a crash at any point, every order of
results, lost answers, failures, cancellations. The handlers it calls run too, each object with its state.
Only actions need an answer, from the `Actions` layer of the test. Then state laws.

```blood
priv layer World: durable.Actions {
    fn perform(mut call: durable.Performing) fails { durable.Trouble } {
        call.on(CHARGE) { order, _ => "payment-${order.id}" }
        call.on(REFUND) { _, _ => durable.Nothing {} }
        call.on(ASK) { _, _ => durable.Nothing {} }               // and somebody answers, some day:
        if call.input_of(ASK) is .Some(question) { call.completes(APPROVAL, question.approval, true) }
    }
}

test "the last book is sold once" {
    provide { durable.Journal.Model, Shop.Handlers, World } {
        let stories: durable.Stories<str> = durable.explore(CHECKOUT, first, durable.Start {
            state: [COUNT.of("book").holding(1)],
            beside: [CHECKOUT.with(second)],                      // at the same time
            bounds: durable.Bounds { cancellations: 1 },
        })
        stories.expect_always("sold, or still there") { end => sold(end) + (end.state(COUNT.of("book")) ?? 0) == 1 }
        stories.expect_sometimes("a refund") { end => !end.performed(REFUND).is_empty() }
    }
}
```

| The world | |
| --- | --- |
| `call.on(ACTION) { input, once => answer }` | always the same for the same input |
| `call.on_any(ACTION) { input => [a, b] }` | one or the other, such as when polling |
| `call.on(ACTION) { _, _ => fail .ForGood(failure) }?` | refuses; with `?` after it |
| `call.on_call(HANDLER) { input => answer }` | instead of running that handler |
| `call.completes(AWAKEABLE, id, value)`, `.rejects(AWAKEABLE, id, failure)` | sooner or later |

| A law can ask | |
| --- | --- |
| `end.outcome` | `.Returned(value)` or `.Failed(failure)` |
| `end.performed(ACTION)`, `end.called(HANDLER)` | the inputs, of all invocations; an action again when it was tried again |
| `end.returned(HANDLER)` | the answers that callers got |
| `end.outcomes(HANDLER)` | how every invocation of it ended; `HANDLER.of(key)` for one object |
| `end.state(STATE.of(key))`, `end.time()`, `end.was_cancelled()`, `end.story()` | |

- `expect_always` also fails for a handler that hangs, never ends, isn't deterministic, or never waits for
  an action it started. It prints the shortest story that breaks the law: read it as the bug report.
- `expect_at_any_moment` checks a law while things go on: "one at a time" is about moments, not endings.
- Pair each law with an `expect_sometimes`: a law about what never happens proves nothing.
- Explore with `cancellations: 1`, and with `beside` whenever two calls share an object.
- A law that needs a loop goes in a function of its own.
- The real `Actions` have a test as well: `ACTION.perform(input)` performs one, and
  `stories.expect_performed_by_actions()`, where they are provided, sees that none is missing.
- "Too many stories": make the input smaller, or explore twice, each time with other bounds at 0.
- What it doesn't tell: whether new code can replay the journals that old code wrote. Let invocations end
  on the old deployment, as with any Restate SDK.

## Commands

`blood check`, `blood test`, `blood lint`, `blood run shop.main` (at `PORT`, or 9080). Then register it with
Restate: `restate deployments register --use-http1.1 http://localhost:9080`. It needs a server that
speaks version 9 of the service protocol. `blood guide language` is the reference of the language.
