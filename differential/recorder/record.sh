#!/bin/sh
# Records what the Rust tests of the two VMs do, into restate/tests/rust_tests.corpus and
# restate/recovery/rust_tests.corpus: in a copy of the crate, the tests get VMs that write down every call.
#
# Usage: differential/recorder/record.sh <path of sdk-shared-core> <commit>
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root="$here/../.."
copy="$(mktemp -d)/sdk-shared-core"
"$here/../reference.sh" "$1" "$2" "$copy"
tests="$copy/src/tests"

cp "$here/recorder.rs" "$tests/recorder.rs"
sed -i '0,/^mod async_result;/s//mod recorder;\nuse recorder::CoreVM;\n\nmod async_result;/' "$tests/mod.rs"
sed -i 's/^use crate::{CoreVM, /use super::CoreVM;\nuse crate::{/' "$tests/state.rs"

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
cp "$copy/vm.corpus" "$root/restate/tests/rust_tests.corpus"
cp "$copy/recovery.corpus" "$root/restate/recovery/rust_tests.corpus"
