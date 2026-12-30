# `make verify` is what has to pass before a push. `make all` adds what takes minutes.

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

.PHONY: verify all deps build lint test e2e mutants differential recorded shared-core toolchain

verify: build lint test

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
	@if grep -n 'CoreVm\|Wire\|needs {' core/*.blood log/*.blood inbox/*.blood | grep -v '^[^:]*:[0-9]*: *//'; then echo "a slice reaches into the VM"; exit 1; fi
	@if grep -n 'std\.sys\.' $(filter-out %_tests.blood,$(wildcard core/*.blood log/*.blood inbox/*.blood wire/*.blood vm/*.blood recovery/*.blood)); then echo "the VMs touch the world"; exit 1; fi
	@out=$$(blood lint 2>&1 || true); \
	found=$$(grep -E '^(restate|durable|shop)\.|^[a-z]+/|^error' <<< "$$out" | grep -v 'restate\.pb\|unmarked_copy. (durable\.Future)' || true); \
	if [ -n "$$found" ]; then echo "$$found"; exit 1; fi; echo "ok: lint"

# Two tests go through every order of events: that takes over 30 s, the default limit, on a slow machine.
test: build
	blood test --timeout 120

# The example of the SDK, on a real restate-server.
e2e: build
	@mkdir -p .e2e
	@if [ ! -e $(RESTATE_SERVER) ]; then npm install --silent --prefix .e2e @restatedev/restate-server@1.8.2; fi
	blood build shop.main -o .e2e/shop --dev
	python3 sdk/e2e/run.py .e2e/shop $(RESTATE_SERVER)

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
