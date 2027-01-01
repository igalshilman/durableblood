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

**Nothing but the head ever changes**, as every name has a part that is never used again. So a process remembers the rest, and never has to ask whether that is
still right. Up to 256 MiB of it, for all actors, is in memory (`RESTATE_SQL_CACHE_MEMORY`). All of it also goes to a file, up to 1 GiB
(`RESTATE_SQL_CACHE_DISK`, and `0` for none), for when memory has no place for it any more. The file is in `TMPDIR`, or else in `/var/tmp` or `/tmp`.
It has no name there, so it is gone when the process is, and it is encrypted with a key that only this process has. A disk that is full or broken is
as good as none: whatever the file doesn't have comes from Restate. Opening tables that are remembered costs one read, of the head.

**What nobody needs any more** is cleared one checkpoint later than it could be. A view that opened the tables reads on from what it opened. If
two checkpoints go by meanwhile, it finds a page missing, and Restate runs it again. A view that takes longer than that each time, as handlers write all the
while, never gets done: have it read less, or keep what it asks for in a table of its own.

So up to twice the size of the tables is stored. After a `DELETE` and a `VACUUM` the old pages stay until the second checkpoint from then.

**A large change** is written in parts of 4 MiB, ahead of the commit that makes it visible. The head lists those parts, so if the process
crashes in between, the next commit clears them before it writes its own.

**A commit that fails** leaves nothing behind. Parts that were written ahead are cleared at once, and the handler's `Db` is what was committed last.

**What comes out of a query** is JSON: a blob is its base64, and `true`, which SQLite keeps as 1, is a number.

## What is checked

- `sql/file_tests.blood` writes, cuts off and commits at random, loses some of the commits, and compares every version with what was written. It also
  checks that no key is kept that none of the versions needs.
- `sql/tables_tests.blood` explores a handler that runs random statements with a crash at every point, and compares its tables with plain SQLite.
- `sql/reference_tests.blood` runs random tables, statements and queries, and expects what the original SQLite, in C, made of them. `make reference` makes
  new ones, and has the original open and check the files that come out. Some things are missing in Blood's, and it says so.
- `sdk/e2e/run.py` does it on a real server, and kills the process in the middle of 300 commits.

What a process remembers is right only if no name is ever written twice. The model refuses a `Cell.fixed` whose id has no name of
`Actor.unique` in it. The model itself remembers nothing, so these look at the rest:

- `sdk/memory_crowd_tests.blood` has others come in whenever one waits for the file, which loses things and may be full. Everybody is told what was
  written, the places in the file don't overlap, and there is no more than there may be. It needs no threads: the lock is free just then.
- `sql/tables_tests.blood` runs the random statements on the real state machine with hardly any memory, in a process that goes on and in new ones.
- The run on the server has hardly any memory for a while, too.

Left out of what the shared core does: large databases in an object store, and keeping a database open from one request to the next.

One thing to know if you restore processes from a memory snapshot: the names begin with a random number that is drawn at the first commit. Take
the snapshot before that, or two copies use the same names.
