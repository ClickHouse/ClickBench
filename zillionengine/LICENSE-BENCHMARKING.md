# ZillionEngine: benchmarking and evaluation licence

Publisher: 12117606 Canada Inc. (Gridzillion).

This licence covers the `gridz` command-line binary and its `gridz-worker` worker as downloaded by this folder's `install`
script (the "Software"), and the evaluation key that `install` writes: the release this version of `install` names, and every later release that a
later version of `install` names, corrections included. It does not cover the Gridzillion desktop app.

## 1. What you may do

Anyone may, free of charge:

- download, install and run the Software, with the evaluation key, to reproduce, check or extend this ClickBench entry,
  or to evaluate the Software on their own data and hardware;
- measure the Software, compare it with other systems, and **publish the results**, including results that are
  unfavourable to the Software, as long as the publication says which version of the Software and which machine were
  used and does not misstate how the measurement was made;
  For results of this entry in ClickBench's repository, on its website or taken from there, it is enough that `install`
  names the version; the results need not name it themselves.
- inspect how the running Software behaves, to check or reproduce results: change the queries and the data, look at the files
  it writes, compare its answers, trace it, profile it, time it, run it under a debugger or tools such as `strace` and
  `perf`, and watch the memory it uses;
- share this folder's scripts and the results.

No registration and no contact with us is needed for any of this.

## 2. What you may not do

- Decompile or disassemble the Software's binaries, or otherwise reverse engineer their code, except where the law
  allows it regardless of this licence. (Watching the running Software, as section 1 allows, is not reverse
  engineering here.)
- Modify the Software or redistribute it on its own. Point others to the `install` script or the download address
  instead.
- Use the evaluation key for anything other than the evaluation and benchmarking described in section 1, or for
  commercial or production use. The key lifts the row limit of the free edition for `gridz convert` (of local files)
  and `gridz sql` of the one release the key names, until the date it carries; every other command runs as the free
  edition. Production use needs a paid licence.
- Remove or change this licence or the Software's notices.

## 3. The evaluation key

The key in `install` is public. What it allows:

- **Commands:** `gridz convert` of LOCAL files (not web, cloud-storage or warehouse addresses) and read-only
  `gridz sql`, past the free edition's row limit. Every other command runs as the free edition; the desktop app
  refuses the key.
- **Release:** the one pinned release `install` downloads, both its x86_64 and its aarch64 build. Any other release
  refuses it.
- **Time:** 366 days from the date it was issued; it stops working on the date it carries, after which the Software
  runs as the free edition. Each new version of this entry carries a new key.
- **Purpose:** evaluation and benchmarking only, as in section 1; not commercial or production use.

`install` shows these terms once, through `gridz licence`; the first `gridz convert` on a machine that uses the key shows
them on standard error too. After that, every `gridz convert` and `gridz sql` that uses the key prints one line on
standard error, after its answer. The notice never asks for anything and never stops a command.

## 4. The scripts

The scripts in this folder (`install`, `load`, `query`, `benchmark.sh` and the others) are under the MIT licence:

> Copyright (c) 2026 12117606 Canada Inc. (Gridzillion)
>
> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation
> files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy,
> modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
> Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
> Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
> WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
> COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
> OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

In this quoted text alone, "Software" means the scripts; everywhere else it means the `gridz` programs.
The Software itself is not open source: only the rights in sections 1 and 3 are granted.

## 5. No warranty

The Software and the key are provided "as is", without warranty of any kind. To the extent the law allows, the
authors are not liable for any damage arising from their use.

## 6. Contact

12117606 Canada Inc. (Gridzillion). Contact: licensing@gridzillion.com
