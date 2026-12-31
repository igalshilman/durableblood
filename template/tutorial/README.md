# Learning `durable`

Each lesson is one file, to read from top to bottom: something new in the code, something new in testing, and a change to try.
`make lesson N=3` runs its tests, and tells what breaks and how.

| Lesson | In the code | In testing |
| --- | --- | --- |
| [1. Hello](01_hello.blood) | a handler | `explore`, and a law |
| [2. Actions](02_actions.blood) | an action, and its key `once` | lost answers and failures; `expect_sometimes` |
| [3. Undoing](03_undo.blood) | catching a failure, and `ActForever` | laws instead of examples |
| [4. Doubt](04_doubt.blood) | | `check` tests the tests |
| [5. Protocol](05_protocol.blood) | | the order of things |
| [6. State](06_state.blood) | objects | starting anywhere |
| [7. Together](07_together.blood) | handlers that call others | `beside`, and `expect_at_any_moment` |
| [8. World](08_world.blood) | a loop over pages | a world of your own |
| [9. People](09_people.blood) | awakeables and timers | time, silence, and answers that come too late |
| [10. At once](10_at_once.blood) | `start`, and whoever is first | every order of answers |
| [11. Cancel](11_cancel.blood) | `until_done` | `cancellations` and `dropped` |
| [12. Later](12_later.blood) | `send_later`, and an object that sends to itself | a course of events |
| [13. Parts](13_parts.blood) | a handler that resolves an awakeable | long chains: each part alone, and all of it once |
| [14. Real](14_real.blood) | HTTP | actions, alone |
| [15. Workflow](15_workflow.blood) | once for each key, and promises | handlers of ours that answer, by `beside` |
| [16. Actors](16_actors.blood) | commits instead of a journal | crashes |

## What each kind of test is for

| | It finds | It doesn't see |
| --- | --- | --- |
| The compiler | a handler that touches the world, or an answer that nobody looks at | whether what it does is right |
| `explore` | what goes wrong when an answer is lost, late or a failure, and handlers that hang, never end, or do something else in a replay | what no law speaks of |
| `expect_always` | a wrong end, however it came about | what was wrong on the way, and put right |
| `expect_at_any_moment` | what is wrong for a moment, such as two at once | |
| `expect_sometimes` | tests that never get where they should | |
| a protocol | a step that comes too early, twice, or not at all | how several invocations get along: that is for laws |
| `check` | steps and values that no law is about, and answers that nobody hears | mistakes in the task: the laws have to come from there |
| `beside` | races | more callers than you gave it |
| `cancellations`, `dropped` | what isn't undone when somebody cancels | |
| a test of an action, with `http.Client.Stub` | a wrong address, body or key, and a "no" that is tried again | whether the other side agrees |
| `make try` | handlers and actions that no test gets to, and names that are taken twice | |

Begin with `check` and a law or two for each handler. Add a protocol for money and the like, `beside` for what several share, and
`cancellations: 1, dropped: 1` as soon as there is something to undo. When that takes more than a few seconds, test in parts.

Then [`AGENTS.md`](../AGENTS.md) has the steps to a service of your own, and the reference.
