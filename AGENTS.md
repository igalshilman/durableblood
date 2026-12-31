# Working here

- **A service**, with the SDK: that isn't done here, but in a copy of [`template/`](template):
  `npx degit igalshilman/durableblood/template my-service`. [`template/AGENTS.md`](template/AGENTS.md) is the guide.
- **The SDK, the template or the VM**: [`docs/state-machine.md`](docs/state-machine.md) says what is where. `make fast` while you work
  and before every push, and `make verify` before you push something big: the VM, the runtime, or another compiler. CI runs the rest. A bug that a test missed becomes a mutant in `mutants/`.
