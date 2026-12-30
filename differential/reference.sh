#!/bin/sh
# Makes the Rust crate that the port is compared with, in a new directory: a commit of
# sdk-shared-core with patches/ applied. The patches are all there is that the port does on purpose
# otherwise than Rust. The crate itself isn't touched.
#
# Usage: differential/reference.sh <path of sdk-shared-core> <commit> <new directory>
set -eu
here=$(cd "$(dirname "$0")" && pwd)
mkdir "$3"
git -C "$1" archive "$2" | tar -x -C "$3"
for patch in "$here"/patches/*.patch; do
  patch --quiet -p1 -d "$3" < "$patch"
done
