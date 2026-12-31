# `make fast` while you work and before a commit: seconds. `make verify` before a push: it adds the
# simulations, when what they run changed. CI does the rest: `e2e`, `differential` and `recorded` for every
# push, and `mutants` once a week.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
export PATH := $(HOME)/.blood/bin:$(PATH)

BLOOD_VERSION := $(shell sed -n 's/^ *toolchain: "\(.*\)"/\1/p' workspace.blood)

# The Rust crate this is a port of. Cargo and the scripts look for it next to this repository.
SHARED_CORE := ../sdk-shared-core
SHARED_CORE_COMMIT := 6037dc30cc2aa3c581b28cd84cab153a8da124aa

# Mutants tested at the same time. Each uses more than one core.
JOBS ?= 2
# Which part of the mutants, of how many.
SHARD ?= 1/1
# Of the random scripts for `make differential`.
SEED ?= $(shell date +%s)
SCRIPTS ?= 2000

# For `make e2e`, which gets one from npm.
RESTATE_SERVER ?= .e2e/node_modules/.bin/restate-server

# The simulations are slow. Whatever else has tests is fast.
FAST = $(filter-out sim/,$(sort $(dir $(wildcard */*_tests.blood)))) examples/ tutorial/
SIMULATED = $(wildcard core/*.blood wire/*.blood log/*.blood inbox/*.blood vm/*.blood pb/*.blood sim/*.blood) package.blood package.lock workspace.blood

EXAMPLES = $(patsubst examples/%/package.blood,%,$(wildcard examples/*/package.blood))

.PHONY: new try lesson fast verify slow all hooks deps build lint test e2e mutants differential recorded shared-core toolchain

# For who writes a service: `make new NAME=invoice` makes one, and `make try NAME=invoice` tells what is wrong with it.
new:
	@python3 sdk/service.py new $(NAME)

try:
	@python3 sdk/service.py try $(NAME)

# The tests of one lesson of tutorial/: `make lesson N=1`.
lesson:
	@python3 sdk/service.py test tutorial/$$(printf %02d $$((10#$(N))))_*.blood

fast: lint test

verify: fast slow

# Has git run `make fast` before a commit, and `make verify` before a push.
hooks:
	git config core.hooksPath .githooks

all: verify e2e differential recorded mutants

# Blood's own `proto` and `verify`, as package.lock pins them. Doesn't need the network for what it has.
deps:
	blood pkg fetch

# A library has no entry to link: this type checks all of it, and `test` compiles it to native code.
build: deps
	blood check

# The slices know neither the VM nor the effect of writing: only so can they be tested alone.
# The VMs do no IO: `caps: []` would say so, but it holds for a whole workspace. Then,
# whatever `blood lint` finds, but for what is in dependencies and generated code, and that a future doesn't copy.
lint: build
	@if grep -n 'CoreVm\|Wire\|needs {' core/*.blood log/*.blood inbox/*.blood | grep -v '^[^:]*:[0-9]*: *//\|needs { std.test.Asserts }'; then echo "a slice reaches into the VM"; exit 1; fi
	@if grep -n 'std\.sys\.' $(filter-out %_tests.blood,$(wildcard core/*.blood log/*.blood inbox/*.blood wire/*.blood vm/*.blood recovery/*.blood)); then echo "the VMs touch the world"; exit 1; fi
	@python3 sdk/service_tests.py && python3 sdk/service.py lint
	@out=$$(blood lint 2>&1) || failed=yes; \
	names=$$(echo restate durable tutorial $(EXAMPLES) | tr ' ' '|'); \
	found=$$(grep -E "^($$names)\.|^[a-z]+/|^error" <<< "$$out" | grep -v 'restate\.pb\|unmarked_copy. (durable\.Future)' || true); \
	if [ -n "$$found" ]; then echo "$$found"; exit 1; fi; \
	if [ -n "$${failed:-}" ]; then echo "$$out"; exit 1; fi; echo "ok: lint"

test: build
	@python3 sdk/service.py test $(FAST)

# The real VM in a simulated Restate, through every order of events. It takes over 30 s, the default limit
# of a test, on a slow machine. Blood remembers no test that has a layer with a state, so make does.
slow: build .blood/simulated .blood/refused

.blood/simulated: $(SIMULATED)
	blood test sim/ --timeout 120
	@touch $@

# What must not compile, and has to say why.
.blood/refused: $(wildcard sdk/*.blood sdk/refused/*) sdk/refused.py
	@python3 sdk/refused.py
	@touch $@

# The tutorial and the examples of the SDK, on a real restate-server, with each version of the protocol it speaks.
e2e: build
	@mkdir -p .e2e
	@if [ ! -e $(RESTATE_SERVER) ]; then npm install --silent --prefix .e2e @restatedev/restate-server@1.8.2; fi
	@for example in $(EXAMPLES); do blood build $$example.main -o .e2e/$$example --dev || exit 1; done
	@blood build tutorial.main -o .e2e/tutorial --dev
	for version in 7 8; do python3 sdk/e2e/run.py .e2e $(RESTATE_SERVER) $$version || exit 1; done

# Plants bugs in the VM and the SDK, one at a time: the tests have to catch each.
mutants: build
	python3 mutants/run.py --jobs $(JOBS) --shard $(SHARD)

# New random attempts, with what the Rust VM does in them. The same SEED gives the same attempts.
# The package and the Rust crate are copied to a temporary directory, which stays there.
differential: deps shared-core
	@copy=$$(mktemp -d); echo "SEED=$(SEED) SCRIPTS=$(SCRIPTS) in $$copy"; \
	differential/reference.sh $(SHARED_CORE) $(SHARED_CORE_COMMIT) "$$copy/sdk-shared-core"; \
	mkdir "$$copy/port"; tar -c --exclude=./.git --exclude=./.blood --exclude=./differential/target . | tar -x -C "$$copy/port"; \
	export CARGO_TARGET_DIR="$$PWD/differential/target"; cd "$$copy/port"; \
	generate="cargo run --release --locked --manifest-path differential/Cargo.toml"; \
	$$generate --bin differential -- $(SEED) $(SCRIPTS) > tests/differential.corpus; \
	$$generate --bin recovery -- $(SEED) $(SCRIPTS) > recovery/differential.corpus; \
	blood test 'restate.answers and writes what the Rust VM does' --timeout 120; \
	blood test 'restate.recovery.answers and writes what the Rust VM does' --timeout 120

# Whether the two rust_tests.corpus are still what the Rust crate's own tests do.
recorded: shared-core
	differential/recorder/record.sh $(SHARED_CORE) $(SHARED_CORE_COMMIT)
	git diff --exit-code -- tests/rust_tests.corpus recovery/rust_tests.corpus

shared-core:
	@if [ ! -e $(SHARED_CORE) ]; then \
		git clone --quiet https://github.com/restatedev/sdk-shared-core $(SHARED_CORE); \
		git -C $(SHARED_CORE) checkout --quiet $(SHARED_CORE_COMMIT); \
	fi

# Installs the version of Blood that package.blood pins, in ~/.blood. The installer checks its SHA-256.
toolchain:
	@installer=$$(mktemp); \
	curl -fsSL --retry 3 -o "$$installer" \
		https://raw.githubusercontent.com/anomalyco/blood/v$(BLOOD_VERSION)/tools/install/install.sh; \
	sh "$$installer" --version $(BLOOD_VERSION)
