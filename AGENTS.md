# Working here

- **A service**, with the SDK: read [`sdk/AGENTS.md`](sdk/AGENTS.md). `make new NAME=invoice`, then `make try NAME=invoice`.
  New to it? [`tutorial/`](tutorial) has a lesson for each idea.
- **The SDK or the VM**: [`docs/state-machine.md`](docs/state-machine.md) says what is where. `make fast` while you work, and `make verify` before
  every push. A bug that a test missed becomes a mutant in `mutants/`.
