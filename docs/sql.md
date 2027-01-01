# How the tables of an actor are kept

Each key of an actor has an SQLite database of its own, and Restate stores it as state of that key. SQLite works with pages of 4 KiB.
The layout follows that of Restate's shared core and of [restatedev/actors](https://github.com/restatedev/actors), in a smaller form. The code is
[`sql/file.blood`](../sql/file.blood).

| Key | What it has |
| --- | --- |
| the head | the version, the name of the last checkpoint, and the names of the commits since. The only key that is ever written twice |
| `index <checkpoint>` | for each page, which checkpoint wrote it |
| `page <i> <checkpoint>` | a page, compressed |
| `tail <commit>` | the bytes that one commit changed |

**A commit** writes one tail entry and the head, atomically. For a changed row that is a few hundred bytes, and a kilobyte or two where indexes change with it. After 128 commits, or sooner if
the tail gets long, a commit is a checkpoint instead: it writes the pages that changed since the last one, and a new index.

**To open the tables** is to read the head, then the index and the tail. Pages come when SQLite asks for them, several at a time if it reads
on, and all at once if there are no more than 16.

**Nothing but the head ever changes**, as every name has a part that is never used again. So a process remembers the rest, up to 256 MiB for all actors,
and never has to ask whether that is still right. If it has the key's pages, opening it costs one read.

**What nobody needs any more** is cleared one checkpoint later than it could be. A view that opened the tables reads on from what it opened. If
two checkpoints go by meanwhile, it finds a page missing, and Restate runs it again.

**A large change** is written in parts of 4 MiB, ahead of the commit that makes it visible. The head lists those parts, so if the process
crashes in between, the next commit clears them before it writes its own.

**A commit that fails** leaves nothing behind, neither in Restate nor in the handler's `Db`: that is then what was committed last.

## What is checked

- `sql/file_tests.blood` writes, cuts off and commits at random, loses some of the commits, and compares every version with what was written. It also
  checks that no key is kept that none of the versions needs.
- `sql/tables_tests.blood` explores a handler that runs random statements with a crash at every point, and compares its tables with plain SQLite.
- `sdk/e2e/run.py` does it on a real server, and kills the process in the middle of 300 commits.

The model knows nothing of what a process remembers. That part is tested on the real state machine in `sdk/acting_tests.blood` and by the run on the server.

Left out of what the shared core does: large databases in an object store, a cache on disk, and keeping a database open from one request to the next.

One thing to know if you restore processes from a memory snapshot: the names begin with a random number that is drawn at the first commit. Take
the snapshot before that, or two copies use the same names.
