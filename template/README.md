# A service that survives

It decides with [Restate](https://restate.dev), in [Blood](https://github.com/anomalyco/blood), and its tests go through every
way things can go: answers that get lost, people who don't answer, several at once.

    make setup         # the compiler and the SDK
    make try           # what is wrong with it: nothing, to begin with
    make lesson N=1    # the first lesson of tutorial/

Break it, to see what that looks like: leave out the refund in `app.blood`, and `make try` again.

- [`app.blood`](app.blood) decides, [`main.blood`](main.blood) does things to the world, and [`app_tests.blood`](app_tests.blood) says what has to hold.
- [`AGENTS.md`](AGENTS.md) is the guide, for people and coding agents: the steps, the reference, and how to run it.
- [`tutorial/`](tutorial/README.md) has a lesson for each idea. Your service doesn't need it: to be rid of it, delete the directory
  and its name in `workspace.blood`.
