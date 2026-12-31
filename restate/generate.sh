#!/bin/sh
# Regenerates pb/ with Blood's bproto, from the schemas in a checkout of sdk-shared-core, by
# default the one next to this repository.
#
#   BPROTO=/path/to/bproto SHARED_CORE=/path/to/sdk-shared-core restate/generate.sh
#
# Build bproto from a checkout of anomalyco/blood at the tag package.blood pins:
#   blood build bproto.main -o bproto
#
# The schemas are used as they are, but for two renames that never reach the wire:
#  - the packages, as `service` is a Blood keyword and paths are always written in full;
#  - COMBINATOR_TYPE_UNKNOWN, whose variant would collide with the `Unknown(i32)` that
#    bproto gives every open enum.
set -eu
cd "$(dirname "$0")"
bproto=${BPROTO:-bproto}
schemas=${SHARED_CORE:-../../sdk-shared-core}/service-protocol/dev/restate/service
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for f in protocol explicit_recovery; do
  sed -e 's/^package dev\.restate\.service\.protocol;/package restate.pb;/' \
      -e 's/^package dev\.restate\.service\.explicitrecovery;/package restate.pb.recovery;/' \
      -e 's/dev\.restate\.service\.protocol\./restate.pb./g' \
      -e 's/COMBINATOR_TYPE_UNKNOWN/COMBINATOR_TYPE_UNSPECIFIED/' \
      "$schemas/$f.proto" > "$tmp/$f.proto"
done
mkdir -p pb
"$bproto" "${1:-generate}" --out pb --proto-path "$tmp" protocol.proto explicit_recovery.proto
