# Methodology

## What is measured
Wall-clock time for a tool to walk a directory tree and produce its total (or, for GUI apps, its export), measured with
[hyperfine](https://github.com/sharkdp/hyperfine) (`-N`, no shell) with JSON export. We report the **median** and
**standard deviation**; every individual run time is kept in the raw JSON. Peak resident memory comes from hyperfine 2's
per-run measurement and from a separate instrumented run (`/usr/bin/time -v` on Linux, `/usr/bin/time -l` on macOS,
`psutil` peak working set on Windows).

Each tool is run with its **default semantics** plus only the flags needed to (a) print a single machine-readable total,
(b) disable interactive/progress UI and (c) not skip files the others count (e.g. `erd -i --hidden`). The exact commands
are in [`bench/tools.py`](https://github.com/mikewirth/diskscan-bench/blob/main/bench/tools.py) and on the results page.
Authors may PR different flags; we document every change.

## Resource measurements

The [Resources page](resources.html) compares one additional, untimed scan per tool and dataset.
The runner finishes all hyperfine measurements on that dataset first. Resource-only runs skip
hyperfine entirely and write `resources.json` beside, or separately from, `results.json`.
These observations have no controlled cache state. They never enter speed scores, badges or timed medians.
Each pass uses the same absolute input tree, scanner flags and total checks as the timed benchmark.
The JSON records the tool version, command template, input manifest, sampling counts and runner.

- **Process RSS** comes from the separate instrumented timing check when available. It covers the
  scanner process or the app identified by its GUI harness. The resource-only pass omits this column.
- **Peak tree RSS** is the maximum sum of current resident sets over successive sweeps of the scanner
  and its live descendants. For automated GUI scans we require a direct child with the
  registered app executable name and sample its subtree. If the app cannot be identified, RSS is unavailable. We use psutil and, on macOS, enumerate
  children with `proc_listpids`. The reader, sampler and hyperfine are outside the measured tree. Shared
  pages may count more than once. Sweeps are sequential, with a requested 2 ms pause between them.
  Short spikes and short-lived or detached children can escape observation. A single sweep may only
  see startup. We keep it in the raw JSON and require at least two samples to display a tree peak.
  We never add independent lifetime peaks together.
- **Peak disk** is the largest observed allocation of regular files in a fresh private workspace,
  including the exit observation. The tool runs there with a private home, temp, cache, config and data
  directories. This also covers named exports such as ncdu JSON and the indexed helper's SQLite database,
  WAL, shared memory and lease marker. We count each file once by device and inode. Unix reports
  `st_blocks × 512`. On Windows we query the default stream's
  [FileStandardInfo allocation](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_standard_info).
  Small NTFS files can reside in filesystem metadata and report zero allocated data bytes.
  We exclude reparse points, symlinks, directory metadata, input files and captured stdout.
  We collect no cumulative read or write traffic.
- **Retained disk** is the allocation still visible after the process exits, before the runner deletes
  that workspace. It is included in peak disk. The Mac app keeps the catalog for browsing while a scan
  stays open. An export and a disposable catalog serve different purposes.
- **Limits** apply to every tool. A zero means no allocated bytes observed within that scope.
  Files written elsewhere, unlinked open files, transient allocations between sweeps and filesystem
  overhead are outside this measurement. Cloned blocks can be shared. A dash indicates missing support,
  a missed sample or a failed scan. If a file denies an allocation query, we leave the peak
  unavailable and retry the retained measurement at exit. We never substitute logical file lengths.
  The Windows scan correctness check still uses logical bytes for the input dataset.
  A failed resource pass leaves the timing result alone. Historical runs without
  these observations remain in Data & runs.

### Local Mac comparison

The [28 December 2026 run](results/2026-12-28/local-macos-arm64/resources.json) used all five seed-42
synthetic trees on one Apple M4 with 24 GiB of RAM and macOS 26.3 on APFS. It used the local
1.2.4 CLI and a standalone native Mac scanner built from the same sources. The helper alone ran in compact indexed mode.
This excludes SwiftUI, layout and other app processes. The Mac ncdu package was 2.9.2.
Both NullDisk tools matched every reference exactly. On the deep tree dumac exited with signal 6.
On small and mixed, pdu matched the allocation with hard links counted per name.

To repeat the comparison with public tools, follow the installation steps in the README
and run the commands below. The installer uses the current public CLI manifest. Compare the
recorded versions when interpreting differences between runs.

```sh
python3 bench/run.py --resources-only --datasets tiny,wide,mixed,deep,small \
  --data-root .tools/data --out results/local/reproduction
python3 site/build.py
```

The **local indexed helper** is an additional observation outside the public CLI track.
The installer does not distribute it. To include it when a compatible standalone
`nulldisk-scan-agent` is already available on PATH, add `--indexed-version 1.2.4` to the
resource command, substituting the actual version. The runner requires a completed NDJSON
tree and an SQLite catalog. Public CLI runs need neither the helper nor its source.

## Cache modes (never mixed)
| platform | warm | cold |
|---|---|---|
| Linux | `--warmup 2`, then 10 runs | `sync; echo 3 > /proc/sys/vm/drop_caches` (sudo) before **each** run, 5 runs |
| macOS | `--warmup 2`, then 10 runs | datasets live on a dedicated case-sensitive APFS disk image; before each run it is **detached, `purge`d and re-attached** (detaching drops the volume's cached pages; `purge` alone is known to be incomplete) |
| Windows | `--warmup 2`, then 10 runs | not measured yet (planned: VHD detach/attach) |

Smoke runs (pull requests) use 3 warm / 2 cold runs on the small dataset only and are not published as headline numbers.

## Datasets
Synthetic datasets are produced by [`bench/gen.py`](https://github.com/mikewirth/diskscan-bench/blob/main/bench/gen.py) with seed 42; file contents are seeded too.

| id | shape |
|---|---|
| `small` | smoke test: 2k tiny files, depth-50 chain, 1k-entry dir, 2×8 MiB, 2 sparse, 20 hard-link groups, symlinks incl. loops, 4 APFS clones (macOS) |
| `tiny` | 150,000 files of 0–4 KiB in a two-level fan-out |
| `deep` | a 400-level chain of 1-character directory names, 2 files per level (100 levels on Windows) |
| `wide` | 50,000 entries in a single directory |
| `mixed` | 4×256 MiB files, 8 sparse 1 GiB files (4 KiB allocated), 2,000 files ×3 hard links, 200 symlinks + loop/self/dangling/dir links, 64 APFS clones of an 8 MiB file (macOS, `cp -c`), 5k misc files |
| `node_modules` | `npm ci --ignore-scripts` of a pinned lockfile ([datasets/node_modules](https://github.com/mikewirth/diskscan-bench/tree/main/datasets/node_modules)); optional per-OS binaries differ slightly by platform |
| `linux_kernel` | linux-6.6 release tarball (sha256 pinned), extracted. Not run on Windows (case-colliding file names) |

Every run records a **manifest** per dataset: file/dir/symlink counts, byte totals, and a sha256 over the sorted
`(relative path, type, size)` list, so you can check that you benchmarked the same tree.

## Correctness
[`bench/refwalk.py`](https://github.com/mikewirth/diskscan-bench/blob/main/bench/refwalk.py) is the reference walker. It never follows symlinks and does not cross devices. It computes:

- `alloc_du`: allocated bytes (`st_blocks × 512`) of every inode including directories and the root, hard links counted once. This is the canonical value for tools that report disk usage, and it matches `du -s`.
- `alloc_files_dedup`: the same without directories.
- `alloc_nodedup`: the same without hard-link dedup.
- `logical_dedup`, `logical` and `logical_with_dirs_dedup`: apparent sizes. `logical_dedup` is the canonical value on Windows, where Python exposes no allocation.

A tool **agrees** if it is within 0.1% of the canonical value; tools that print only human-readable sizes get 6%. Otherwise it is flagged
**disagrees**, and we report the semantics it is closest to (e.g. "doesn't count directory blocks", "counts hard links
twice"). Disagreeing tools stay in the charts, drawn orange with a `*`. These are differences of definition, not necessarily bugs.

## GUI track
GUI apps are timed from **process launch until the app signals that the scan is complete**, which includes app start-up
(and, where the signal is an export, writing it). GUI times are therefore **not comparable** with CLI times; GUI apps are ranked
only against each other (same `du` baseline, same datasets and cache modes, same correctness check).

**Completion signal.** Either the app's own command line (scan, export, exit), or a signal that UI automation can observe
without touching the scan: a window title, a status-bar text in the accessibility tree, or a line in a log file the app
writes. **Reported total**: always read from the app itself (its export file, window title or accessibility tree), then
judged against the reference walker exactly like a CLI tool (`human` tolerance when the app only displays rounded sizes).

**Harness.** Each automated app has a small wrapper in [`bench/gui/`](https://github.com/mikewirth/diskscan-bench/tree/main/bench/gui)
that launches the app on the dataset, polls for the completion signal **every 20 ms**, reads the total, closes the app and prints
one JSON line. The wrapper is run by hyperfine (warm-up, runs, cold-cache preparation) like every other tool, but the time we
report is the one the wrapper measures itself: from just before process launch until the signal is observed. Polling adds at most
20 ms (on average ~10 ms) to each time; reading the total and shutting the app down are not timed (the wrapper's own lifetime is kept
in the raw JSON as `wrapper_wall`). A run that doesn't complete within the timeout fails and invalidates the cell.
Peak memory for wrapped apps is the app's own peak (Linux `VmHWM`, Windows peak working set, macOS lifetime max physical footprint).

**Environment.** Linux apps run under Xvfb with a private D-Bus session and the AT-SPI accessibility bus
([`bench/gui/linux_session.sh`](https://github.com/mikewirth/diskscan-bench/blob/main/bench/gui/linux_session.sh)); they are the
**apt packages of the runner's Ubuntu release** (versions are pinned by the release, recorded per run with `dpkg-query`).
On macOS there is currently **no benchmarked GUI app** (see below): the automation itself works (GitHub's macOS images run with SIP
disabled and already grant the runner's process tree Accessibility and Screen Recording in TCC, so window titles and the accessibility
tree are readable), but the apps scan the benchmark's dataset volume far slower than the same tree on the boot disk.
Windows apps are sha256-pinned zip downloads.

| app | platform | completion signal | total read from | status |
|---|---|---|---|---|
| WinDirStat 2.9.3 | Windows | `WinDirStat.exe /SaveTo out.csv <dir>` exits after writing the CSV | CSV export (exact) | implemented |
| SpaceSniffer 1.3.0.2 | Windows | `SpaceSniffer.exe scan <dir> export "diskscan-bench total" out.txt autoclose` exits after the export | export using a pre-seeded export configuration (`<%sizebytes%>` of the root, exact) | implemented |
| QDirStat (Ubuntu apt) | Linux | the app's log `/tmp/qdirstat-$USER/qdirstat.log` gets "Reading finished" for this PID | root row *Size* via AT-SPI (human-readable) | implemented |
| K4DirStat (Ubuntu apt) | Linux | status bar becomes "Finished. Elapsed time: …" (AT-SPI) | root row *Subtree Total* via AT-SPI (human-readable) | implemented |
| OmniDiskSweeper 1.16 | macOS | window title changes from "… (still calculating)" to "<dir> - <size>" (CGWindowList) | that title (human-readable) | **on hold**: see below |
| GrandPerspective 3.8.0 | macOS | the view window "<dir> @ <date>" appears after the "Scanning in progress" panel (CGWindowList) | view status line via the accessibility tree (human-readable) | **on hold**: see below |
| Disk Inventory X 1.3 | macOS | the document window "<folder> (<size>)" appears after the "Loading folder contents…" panel (CGWindowList) | that title (human-readable) | **on hold**: see below (Intel-only build, runs under Rosetta 2) |
| TreeSize Free 4.8.1 | Windows | – | – | blocked: shows a modal "Windows Server is not supported" licence dialog (since 4.7.3) and never scans; the hosted runner is Windows Server 2025 |
| Baobab 46.0 (Ubuntu 24.04) | Linux | charts appear when done (AT-SPI) | – | blocked: GTK 4.14 exposes no list rows to AT-SPI and the total is only painted in the chart. Baobab 48/GTK 4.18 works with the same harness |
| Filelight 23.08 (Ubuntu 24.04) | Linux | status bar shows "N files" | – | blocked: total only painted in the radial map (no accessible text, no export/CLI) |
| WizTree | Windows | `/export= /admin=1` CLI exists | – | planned: EULA is free for personal use only |
| DaisyDisk | macOS | – | – | planned: commercial, no scripting |
| SquirrelDisk | macOS | – | – | planned: uses pdu internally |
| dua / gdu / ncdu TUIs | all | – | – | excluded: their non-interactive modes are in the CLI track |

**macOS GUI apps on hold.** OmniDiskSweeper, GrandPerspective and Disk Inventory X have working harnesses
([`bench/gui/macos_app.py`](https://github.com/mikewirth/diskscan-bench/blob/main/bench/gui/macos_app.py)) and pass their
correctness checks, but on `macos-14` their scans of the benchmark's dataset volume (the dedicated APFS disk image that makes cold-cache
runs possible) are 50–75× slower than the same tree on the runner's boot disk: for the 150k-file `tiny` tree OmniDiskSweeper takes
~115 s, GrandPerspective ~50–70 s and Disk Inventory X ~190 s, against a few seconds on the boot disk. It is not caused by the mount
options (`-nobrowse` and case-sensitivity tested) nor by TCC (Full Disk Access / removable-volume grants tested), and `du` and the CLI
tools are unaffected. Timing it would measure the runner's disk-image layer rather than the app, and it does not fit the 300-minute job
budget, so they are listed as planned until they can run on a dedicated machine.

## Hardware and noise
Leaderboard runs use **GitHub-hosted runners** (`ubuntu-latest` x86-64, `macos-26` Apple Silicon, `windows-latest`).
These are shared VMs with network-backed or virtualised storage, so the numbers are **indicative**. Use them for
relative comparisons within one run. Every result file records the runner image, CPU model, vCPU count, RAM and filesystem.
Dedicated machines can be added as extra matrix entries: a self-hosted runner with label `DSB_RUNNER_LABEL`, using the same scripts.
The site selects the newest full run for each operating system across runner labels.
It falls back to smoke only where there is no full run. Earlier Mac results keep their original
`gh-macos-14-arm64` label. The current standard Apple Silicon runner uses `gh-macos-26-arm64`.
Results land in `results/<date>/<runner-label>/results.json`. Additional runs on the same UTC day
get a `<run-id>-<attempt>/` subdirectory so earlier links and measurements remain intact.

## NullDisk
The timed leaderboard includes the maintainer's engine through its public CLI download (manifest
`https://assets.nulldisk.app/releases/cli/latest.json`). It is shown as *pending* until that download is live.
No private code is part of this repository.

## Leaderboard score
**Speed score** = the geometric mean, over every scored (dataset, cache mode) cell, of `baseline median time / tool median time`.

- The baseline is the platform's `du`: GNU du on Linux, BSD du on macOS, Sysinternals du on Windows. The baseline scores exactly 1.00×; 2.00× means twice as fast as `du` on a typical cell. Higher is better.
- Cells are each dataset × {cold, warm}. On Windows they are warm only, because cold cache isn't measured there yet.
- We use the geometric mean so that no single dataset dominates and a 2× win and a 2× loss cancel out.
- A cell is skipped when the timed runs failed or exited differently from the instrumented run. A tool must cover at least half of the cells to be ranked.
- A dataset is held out of scoring when its reference is suspect. That means no exact-output tool matches the reference within 0.1% while at least 3 tools agree with each other. Datasets can also be held out explicitly. Currently held out: **macOS `node_modules`**. BSD du and the reference walker agree there, but every other tool reports exactly 2.3% less, and we are investigating.
- Accuracy issues never remove a tool from the ranking; they add a ⚠ marker that links to the correctness table.
- The GUI track is ranked separately against the same baseline. GUI times include app launch (and export or the harness's completion signal), so only compare GUI apps with each other.
- Cold and Warm on the leaderboard are the geometric mean of the tool's median times across scored datasets.
