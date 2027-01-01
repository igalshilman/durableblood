# `make fast` while you work, and before a push. `make verify`, which adds the simulations, before a big one.
# CI does that for every push, with `e2e`, `e2e-actors`, `differential`, `reference` and `recorded`. And `mutants` once a week.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
export PATH := $(HOME)/.blood/bin:$(PATH)

# By its path: the make of a Mac looks for a command in the PATH it was started with, and not in ours.
BLOOD := $(HOME)/.blood/bin/blood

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
# For `make e2e-actors`, which gets one from an image.
ACTORS_SERVER ?= .e2e/actors-server

# The simulations are slow. Whatever else has tests is fast.
FAST = $(filter-out restate/sim/,$(sort $(dir $(wildcard restate/*/*_tests.blood)))) pulse/ sdk/ sql/ examples/
SIMULATED = $(foreach part,core wire log inbox vm pb sim,$(wildcard restate/$(part)/*.blood)) restate/package.blood package.lock workspace.blood

OF_ACTORS = wallet warehouse
EXAMPLES = $(patsubst examples/%/package.blood,%,$(wildcard examples/*/package.blood))

.PHONY: fast fmt bench template verify slow all hooks deps build lint test e2e e2e-actors mutants differential reference recorded shared-core toolchain

fast: lint test template

verify: fast slow

# Has git run `make fast` before a commit.
hooks:
	git config core.hooksPath .githooks

all: verify e2e e2e-actors differential reference recorded mutants

# Blood's own `proto` and `verify`, as package.lock pins them. Doesn't need the network for what it has.
deps:
	$(BLOOD) pkg fetch

# A library has no entry to link: this type checks all of it, and `test` compiles it to native code.
build: deps
	$(BLOOD) check

# Lays out the files in the same way everywhere, or `make lint` refuses them.
fmt:
	@python3 sdk/layout.py

# The slices know neither the VM nor the effect of writing: only so can they be tested alone.
# The VMs do no IO: `caps: []` would say so, but it holds for a whole workspace. Then,
# whatever `blood lint` finds, but for what is in dependencies and generated code, and that a future doesn't copy.
lint: build
	@python3 sdk/layout.py --check
	@if grep -n 'CoreVm\|Wire\|needs {' restate/core/*.blood restate/log/*.blood restate/inbox/*.blood | grep -v '^[^:]*:[0-9]*: *//\|needs { std.test.Asserts }'; then echo "a slice reaches into the VM"; exit 1; fi
	@if grep -n 'std\.sys\.' $(filter-out %_tests.blood,$(foreach part,core log inbox wire vm recovery,$(wildcard restate/$(part)/*.blood))); then echo "the VMs touch the world"; exit 1; fi
	@python3 sdk/service_tests.py && python3 template/service.py lint && python3 mutants/run.py --stale
	@out=$$($(BLOOD) lint 2>&1) || failed=yes; \
	names=$$(echo restate pulse pulse_bench durable sql $(EXAMPLES) | tr ' ' '|'); \
	found=$$(grep -E "^($$names)\.|^[a-z]+/|^error" <<< "$$out" | grep -v 'restate\.pb\|unmarked_copy. (durable\.\(Future\|Pending\))' || true); \
	if [ -n "$$found" ]; then echo "$$found"; exit 1; fi; \
	if [ -n "$${failed:-}" ]; then echo "$$out"; exit 1; fi; echo "ok: lint"

test: build
	@python3 template/service.py test $(FAST)

# How fast the runtime is by itself, without Restate. Under a minute, on a machine that does nothing else.
bench: build
	@mkdir -p .e2e
	@$(BLOOD) build pulse_bench.main -o .e2e/pulse_bench --release
	@.e2e/pulse_bench

# template/, as whoever clones it has it: alone, and with the SDK fetched by Git. The service it starts with, and the tutorial.
template:
	@python3 sdk/as_fetched.py .fetched python3 service.py try . tutorial

# The real VM in a simulated Restate, through every order of events. It takes over 30 s, the default limit
# of a test, on a slow machine. Blood remembers no test that has a layer with a state, so make does.
slow: build .blood/simulated .blood/refused .blood/repeated

.blood/simulated: $(SIMULATED)
	$(BLOOD) test restate/sim/ --timeout 120
	@mkdir -p .blood && touch $@

# More of the random actors, and threads that remember at the same time, watched for what two of them touch without a lock.
.blood/repeated: $(wildcard sdk/*.blood restate/recovery/*.blood)
	$(BLOOD) test sdk/acting_tests.blood -k 'and so is what happens to one' --trials 200 --timeout 120
	$(BLOOD) test 'durable.four threads remember and recall at once, and each is told what was written' --tsan
	@mkdir -p .blood && touch $@

# What must not compile, and has to say why.
.blood/refused: $(wildcard sdk/*.blood sdk/refused/*) sdk/refused.py
	@python3 sdk/refused.py
	@mkdir -p .blood && touch $@

# The template, its tutorial and the examples, on a real restate-server, with each version of the protocol it speaks.
e2e: build
	@mkdir -p .e2e
	@if [ ! -e $(RESTATE_SERVER) ]; then npm install --silent --prefix .e2e @restatedev/restate-server@1.8.2; fi
	@for example in $(filter-out $(OF_ACTORS),$(EXAMPLES)); do $(BLOOD) build $$example.main -o .e2e/$$example --dev || exit 1; done
	@python3 sdk/as_fetched.py .fetched blood build app.main -o ../../.e2e/app --dev
	@python3 sdk/as_fetched.py .fetched blood build tutorial.main -o ../../.e2e/tutorial --dev
	for version in 7 8; do python3 sdk/e2e/run.py .e2e $(RESTATE_SERVER) $$version || exit 1; done

# The actors, on a restate-server that knows them. None of those is on npm, so it comes from an image.
e2e-actors: build
	@mkdir -p .e2e
	@if [ ! -s $(ACTORS_SERVER) ]; then docker run --rm --entrypoint cat ghcr.io/restatedev/restate:1.8.2-actors /usr/local/bin/restate-server > $(ACTORS_SERVER) && chmod +x $(ACTORS_SERVER); fi
	@for example in $(OF_ACTORS); do $(BLOOD) build $$example.main -o .e2e/$$example --dev || exit 1; done
	python3 sdk/e2e/run.py .e2e $(ACTORS_SERVER) actors
	$(BLOOD) test examples/wallet/history_tests.blood

# Plants bugs in the VM and the SDK, one at a time: the tests have to catch each.
mutants: build
	python3 mutants/run.py --jobs $(JOBS) --shard $(SHARD)

# New random attempts, with what the Rust VM does in them. The same SEED gives the same attempts.
# The package and the Rust crate are copied to a temporary directory, which stays there.
differential: deps shared-core
	@copy=$$(mktemp -d); echo "SEED=$(SEED) SCRIPTS=$(SCRIPTS) in $$copy"; \
	differential/reference.sh $(SHARED_CORE) $(SHARED_CORE_COMMIT) "$$copy/sdk-shared-core"; \
	mkdir "$$copy/port"; tar -c --exclude=./.git --exclude=./.blood --exclude=./.fetched --exclude=./.e2e --exclude=./differential/target . | tar -x -C "$$copy/port"; \
	export CARGO_TARGET_DIR="$$PWD/differential/target"; cd "$$copy/port"; \
	generate="cargo run --release --locked --manifest-path differential/Cargo.toml"; \
	$$generate --bin differential -- $(SEED) $(SCRIPTS) > restate/tests/differential.corpus; \
	python3 differential/mangle.py $(SEED) < restate/tests/differential.corpus > "$$copy/mangled"; \
	$$generate --bin differential -- replay < "$$copy/mangled" >> restate/tests/differential.corpus; \
	$$generate --bin recovery -- $(SEED) $(SCRIPTS) > restate/recovery/differential.corpus; \
	$(BLOOD) test 'restate.answers and writes what the Rust VM does' --timeout 120; \
	$(BLOOD) test 'restate.recovery.answers and writes what the Rust VM does' --timeout 120

# New random tables and statements, with what the real SQLite does, and whether that can read the files of ours.
reference: build .blood/apsw/bin/python
	@copy=$$(mktemp -d); python="$$PWD/.blood/apsw/bin/python"; echo "SEED=$(SEED) in $$copy"; \
	tar -c --exclude=./.git --exclude=./.blood/apsw --exclude=./.blood/store-main --exclude=./.fetched --exclude=./.e2e --exclude=./differential/target . | tar -x -C "$$copy"; \
	cd "$$copy" && "$$python" sql/reference.py $(SEED) 1500 > sql/reference.corpus && touch .blood/tables && \
	$(BLOOD) test sql/reference_tests.blood --timeout 300 && "$$python" sql/reference.py check .blood/tables

.blood/apsw/bin/python:
	python3 -m venv .blood/apsw && .blood/apsw/bin/pip install --quiet apsw==3.55.0.0

# Whether the two rust_tests.corpus are still what the Rust crate's own tests do.
recorded: shared-core
	differential/recorder/record.sh $(SHARED_CORE) $(SHARED_CORE_COMMIT)
	git diff --exit-code -- restate/tests/rust_tests.corpus restate/recovery/rust_tests.corpus

shared-core:
	@if [ ! -e $(SHARED_CORE) ]; then \
		git clone --quiet https://github.com/restatedev/sdk-shared-core $(SHARED_CORE); \
		git -C $(SHARED_CORE) checkout --quiet $(SHARED_CORE_COMMIT); \
	fi

# Installs the version of Blood that workspace.blood pins, in ~/.blood. The installer checks its SHA-256.
toolchain:
	@installer=$$(mktemp); \
	curl -fsSL --retry 3 -o "$$installer" \
		https://raw.githubusercontent.com/anomalyco/blood/v$(BLOOD_VERSION)/tools/install/install.sh; \
	sh "$$installer" --version $(BLOOD_VERSION)
