# Learning `durable`

There are sixteen lessons. Each is one file that you read from top to bottom: it explains an idea, shows the code, and then tests it. At the
end there's a small change to try, which breaks something, so that you see what a failure looks like.

Run the tests of a lesson with `make lesson N=3`.

| Lesson | The code shows | The tests show |
| --- | --- | --- |
| [1. Hello](01_hello.blood) | a handler | `explore`, and what a law is |
| [2. Actions](02_actions.blood) | an action, and its key `once` | crashes and failures, and `expect_sometimes` |
| [3. Undoing](03_undo.blood) | `errdefer`, and `ActForever` | why a law covers more than an example |
| [4. Testing the tests](04_doubt.blood) | nothing new | `check`, which finds missing laws |
| [5. In the right order](05_protocol.blood) | nothing new | protocols, for steps that must come in order |
| [6. Remembering](06_state.blood) | objects with state | starting a test from any state |
| [7. Several callers at once](07_together.blood) | handlers that call others | finding races with `beside` and `expect_at_any_moment` |
| [8. Deciding what the world answers](08_world.blood) | a loop over pages | a world of your own |
| [9. Waiting for people](09_people.blood) | awakeables and timeouts | answers that come late, or never |
| [10. Taking the first answer](10_at_once.blood) | `start` and `first` | every order in which answers can come |
| [11. Being cancelled](11_cancel.blood) | `until_done` | `cancellations` and `dropped` |
| [12. Doing something later](12_later.blood) | `send_later` | situations that take several calls to get to |
| [13. Testing in parts](13_parts.blood) | a handler that answers another one | testing each handler alone, then all of them once |
| [14. Calling a real service](14_real.blood) | HTTP, and types with a rule | testing the actions themselves |
| [15. Workflows](15_workflow.blood) | handlers that run once for each key, and promises | your own handlers as `beside` |
| [16. Actors](16_actors.blood) | commits instead of a journal | crashes at any point |

## Which test finds what

| | It finds | It doesn't find |
| --- | --- | --- |
| The compiler | handlers that touch the outside world, and errors that nobody handles | logic that is wrong |
| `explore` | handlers that hang, never finish, or do something different when they run again. It also gives your laws every story to check: failures, delays and crashes | mistakes that no law is about |
| `expect_always` | a wrong result, however it came about | something that was wrong on the way and right again at the end |
| `expect_at_any_moment` | something that is wrong only for a moment, such as two guests on one seat | |
| `expect_sometimes` | a test that never gets to the case it's meant for | |
| A protocol | a step that comes too early, twice, or never | problems between several calls. Use laws for those |
| `check` | steps and values that no law covers, and answers that nobody listens to | a misunderstanding of the task. The laws have to come from the task |
| `beside` | races between callers | races that take more callers than you gave it |
| `cancellations`, `dropped` | things that aren't undone after a cancellation | |
| Tests of actions, that look at the request | a wrong address, body or key, and a refusal that is retried | whether the other service agrees with you |
| `make try` | handlers and actions that no test reaches, and names that are used twice | |

For each handler, start with `check` and one or two laws. Add a protocol where the order matters, as with money. Use `beside` for everything
that several callers share, and `cancellations: 1, dropped: 1` as soon as there is something to undo. If a test takes more than a few
seconds, split it as lesson 13 does.

When you're ready to write your own service, [`AGENTS.md`](../AGENTS.md) has the steps and the reference.
