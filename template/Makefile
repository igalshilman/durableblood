# `make setup` once, and `make try` while you work.

SHELL := /bin/bash
.SHELLFLAGS := -e -o pipefail -c
export PATH := $(HOME)/.blood/bin:$(PATH)

BLOOD_VERSION := $(shell sed -n 's/^ *toolchain: "\(.*\)"/\1/p' workspace.blood)
PORT ?= 9080
export PORT

.PHONY: try lesson setup serve restate register

# What is wrong with it, or nothing.
try:
	@python3 service.py try

# The tests of one lesson of tutorial/: `make lesson N=3`.
lesson:
	@python3 service.py lesson $(N)

# The compiler, in ~/.blood, and the SDK, as package.lock pins it. The installer checks its SHA-256. It takes Clang 16 or later to link.
setup:
	@if [ "$$(blood --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)" != "$(BLOOD_VERSION)" ]; then \
		installer=$$(mktemp); \
		curl -fsSL --retry 3 -o "$$installer" https://raw.githubusercontent.com/anomalyco/blood/v$(BLOOD_VERSION)/tools/install/install.sh; \
		sh "$$installer" --version $(BLOOD_VERSION); \
	fi
	@command -v clang > /dev/null || echo "clang isn't there: install version 16 or later"
	blood pkg fetch

serve:
	@echo "at http://localhost:$(PORT), for Restate to call"
	@blood build app.main -o .blood/app --dev
	@exec .blood/app

restate:
	@mkdir -p .restate
	cd .restate && RESTATE_BIND_IP=127.0.0.1 npx --yes @restatedev/restate-server@1.8.2

# Restate talks to actors while they run: over HTTP/2.
register:
	@if grep -q '^@derive(durable\.Actor' *.blood; then old=false; else old=true; fi; \
	curl -fsS localhost:9070/deployments --json '{"uri":"http://localhost:$(PORT)","use_http_11":'$$old',"force":true}'
