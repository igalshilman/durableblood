# A service that survives

A small service on [Restate](https://restate.dev), written in [Blood](https://github.com/anomalyco/blood). Restate journals each step and runs the service again
after a crash, from where it was. The tests try every way that can go, on a model, without a server.

    make setup         # installs the compiler and the SDK
    make try           # tests everything
    make lesson N=1    # the first lesson of tutorial/

To see what a bug looks like, take the refund out of `app.blood` and run `make try` again.

- [`app.blood`](app.blood) makes the decisions, [`main.blood`](main.blood) talks to the outside world, and [`app_tests.blood`](app_tests.blood) says what must always be true.
- [`AGENTS.md`](AGENTS.md) is the guide, for people and coding agents. It has the steps, the reference, and how to run the service.
- [`tutorial/`](tutorial/README.md) has a short lesson on each idea. Your service doesn't need it. To remove it, delete the directory
  and its name in `workspace.blood`.
