#!/bin/sh
# Records what the Rust tests of the two VMs do, into tests/rust_tests.corpus and
# recovery/rust_tests.corpus. The crate isn't touched: a commit of it is copied to a temporary
# directory, which stays there, and in the copy the tests get VMs that write down every call.
#
# Usage: differential/recorder/record.sh <path of sdk-shared-core> [commit]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root="$here/../.."
copy=$(mktemp -d)
git -C "$1" archive -o "$copy/crate.tar" "${2:-HEAD}"
tar -x -C "$copy" -f "$copy/crate.tar"
tests="$copy/src/tests"

cp "$here/recorder.rs" "$tests/recorder.rs"
sed -i '0,/^mod async_result;/s//mod recorder;\nuse recorder::CoreVM;\n\nmod async_result;/' "$tests/mod.rs"
sed -i 's/^use crate::{CoreVM, /use super::CoreVM;\nuse crate::{/' "$tests/state.rs"
# Of several ephemeral results that are ready, Rust gives any: a HashMap decides. Here it is the
# first, or the recording would be another one each time.
sed -i 's/HashMap/BTreeMap/g' "$copy/src/vm/ephemeral_commands.rs"

cp "$here/recovery.rs" "$tests/explicit_recovery/recorder.rs"
sed -i '0,/^mod vm;/s//mod recorder;\nmod vm;/' "$tests/explicit_recovery/mod.rs"
sed -i 's/ CoreExplicitRecoveryVM, ExplicitRecoveryVM,/ ExplicitRecoveryVM,/; 0,/^use crate::/s//use super::recorder::CoreExplicitRecoveryVM;\nuse crate::/' "$tests/explicit_recovery/vm.rs"

cd "$copy"
if ! RECORD="$copy/vm.corpus" RECORD_RECOVERY="$copy/recovery.corpus" \
  cargo test --lib -- --test-threads 1 > "$copy/log" 2>&1; then
  tail -50 "$copy/log"
  exit 1
fi
grep "^test result" "$copy/log"
cp "$copy/vm.corpus" "$root/tests/rust_tests.corpus"
cp "$copy/recovery.corpus" "$root/recovery/rust_tests.corpus"
