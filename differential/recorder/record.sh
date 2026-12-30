#!/bin/sh
# Records what the Rust tests of the VM do into tests/rust_tests.corpus. The crate isn't touched:
# its last commit is copied, and in the copy the tests get a VM that writes down every call.
#
# Usage: differential/recorder/record.sh <path of sdk-shared-core> [commit]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
corpus="$here/../../tests/rust_tests.corpus"
copy=$(mktemp -d)
trap 'rm -rf "$copy"' EXIT
git -C "$1" archive "${2:-HEAD}" | tar -x -C "$copy"
cp "$here/recorder.rs" "$copy/src/tests/recorder.rs"
sed -i '0,/^mod async_result;/s//mod recorder;\nuse recorder::CoreVM;\n\nmod async_result;/' "$copy/src/tests/mod.rs"
sed -i 's/^use crate::{CoreVM, /use super::CoreVM;\nuse crate::{/' "$copy"/src/tests/state.rs
cd "$copy"
RECORD="$copy/corpus" cargo test --lib -- --test-threads 1 | tail -2
mv "$copy/corpus" "$corpus"
