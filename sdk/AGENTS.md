# Writing a service with `durable`

A service is one contract and two layers. Copy `examples/shop`: it shows everything below.

| Part | What it does | What it may touch |
| --- | --- | --- |
| **Contract**: constants | names each handler, action, state and awakeable once, with its types | nothing |
| **`Handlers`** layer | decides | the journal: a clock, a random number or a socket doesn't compile |
| **`Actions`** layer | does one thing to the world per action | whatever it `needs` |

```blood
pub const CHARGE: durable.Action<Order, str> = durable.Action { name: "charge" }
pub const CHECKOUT: durable.Handler<Order, str> = durable.Handler { service: "Shop", name: "checkout" }

priv fn checkout(order: Order) -> str needs { durable.Journal } fails { durable.Stop } {
    CHARGE.run(order)?
}

pub layer Shop.Handlers: durable.Handlers needs { durable.Journal } {
    fn serve(mut call: durable.Serving) fails { durable.Stop } { call.on(CHECKOUT) { order => checkout(order)? }? }
}
priv layer Shop.Actions: durable.Actions {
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
| `AWAKEABLE.create()?` | `.id` to give away, `.future` to wait for; `AWAKEABLE.resolve(id, v)?`, `.reject(id, failure)?` |
| `future.wait()?`, `future.wait_for(ms)?` | the result; `.None` when it takes longer |
| `durable.first([a.slot(), b.slot(), durable.timer(ms)?])?` | the index of the first to come |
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
- The state, or an action that is tried `.Forever`, isn't interrupted by a cancellation. Any other wait is,
  with code 409.

## Test it: every story, not an example

`durable.explore` runs a handler through everything that can happen: every order of results, a lost
answer, a failure, a cancellation. The `Actions` layer of a test says what the world answers; its answers
have to follow from the input. Then state laws.

```blood
priv layer World: durable.Actions {
    fn perform(mut call: durable.Performing) fails { durable.Trouble } {
        call.on(CHARGE) { order, _ => "payment-${order.id}" }     // an action
        call.on_call(RESERVE) { _ => true }                       // another handler
        call.on(ASK) { _, _ => durable.Nothing {} }               // an awakeable that comes back
        if call.input_of(ASK) is .Some(question) { call.completes(APPROVAL, question.approval, true) }
    }
}

test "what is paid is delivered, or refunded" {
    provide { durable.Journal.Model, Shop.Handlers, World } {
        let start = durable.Start { bounds: durable.Bounds { cancellations: 1 } }
        let stories: durable.Stories<str> = durable.explore(CHECKOUT, order, start)
        stories.expect_always("delivered or refunded") { end =>
            end.outcome is .Returned(_) || end.performed(CHARGE).is_empty() || !end.performed(REFUND).is_empty() }
        stories.expect_sometimes("a refund") { end => !end.performed(REFUND).is_empty() }
    }
}
```

- Ask an ending for `outcome`, `performed(ACTION)` (inputs, tries included), `called(HANDLER)`,
  `returned(HANDLER)`, `state(STATE)`. `Start { state: [STATE.holding(v)] }` begins with some.
- `expect_always` also fails for a handler that hangs, never ends, isn't deterministic, or never waits for
  an action it started. It prints the shortest story that breaks the law: read it as the bug report.
- Pair each `expect_always` with an `expect_sometimes`: a law about what never happens proves nothing.
- Always explore with `cancellations: 1`. More than 100,000 stories is an error: make the input smaller.

## Commands

`blood check`, `blood test`, `blood lint`, `blood run shop.main` (port 9080). Then register it with
Restate: `restate deployments register --use-http1.1 http://localhost:9080`. It needs a server that
speaks version 9 of the service protocol. `blood guide language` is the reference of the language.
