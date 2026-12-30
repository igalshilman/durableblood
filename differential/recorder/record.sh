#!/bin/sh
# Records what the Rust tests of the VM do into tests/rust_tests.corpus. The crate isn't touched:
# a commit of it is copied to a temporary directory, which stays there, and in the copy the tests
# get a VM that writes down every call.
#
# Usage: differential/recorder/record.sh <path of sdk-shared-core> [commit]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
corpus="$here/../../tests/rust_tests.corpus"
copy=$(mktemp -d)
git -C "$1" archive -o "$copy/crate.tar" "${2:-HEAD}"
tar -x -C "$copy" -f "$copy/crate.tar"
cp "$here/recorder.rs" "$copy/src/tests/recorder.rs"
sed -i '0,/^mod async_result;/s//mod recorder;\nuse recorder::CoreVM;\n\nmod async_result;/' "$copy/src/tests/mod.rs"
sed -i 's/^use crate::{CoreVM, /use super::CoreVM;\nuse crate::{/' "$copy/src/tests/state.rs"
cd "$copy"
if ! RECORD="$copy/corpus" cargo test --lib -- --test-threads 1 > "$copy/log" 2>&1; then
  tail -50 "$copy/log"
  exit 1
fi
grep "^test result" "$copy/log"
cp "$copy/corpus" "$corpus"
