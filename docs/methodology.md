# Methodology

## What is measured

Each scanner walks the same directory tree and reports its size. We time the scan, check its total against a reference walk, then run a separate pass to measure memory and disk space.

The [leaderboard](index.html) compares command-line tools and graphical apps separately. Choose an operating system and cache mode before comparing times. [Data & runs](details.html) lists the versions, individual timings and raw JSON behind each result.

We use [hyperfine](https://github.com/sharkdp/hyperfine) without a shell. The tables show the median and standard deviation. Tools use their defaults unless they need flags to report a machine-readable total, include hidden files or disable interactive output. See the [exact commands](https://github.com/mikewirth/diskscan-bench/blob/main/bench/tools.py).

## Leaderboard score

**1.00× is the speed of `du`.** A score of 2.00× means that a tool typically took half as long as `du` on that platform. We use BSD `du` on macOS, GNU `du` on Linux and Sysinternals DU on Windows.

For each dataset and cache mode, we divide the baseline median time by the tool’s median time. The score is the geometric mean of those ratios. This gives each comparison equal weight, so a twofold gain and a twofold loss cancel out.

- A tool needs valid timings for at least half the eligible comparisons. If any timed trial exits with a code the tool does not accept, we omit that dataset and cache mode from the score. The raw results keep the exit codes and timings.
- Cold and warm times are geometric means of the individual dataset medians for that mode.
- A [total mismatch](#correctness) earns a warning. The time stays visible and counts toward the score.
- We withhold a dataset if no precise tool comes within 0.1% of the reference and at least three disagreeing tools agree with each other. The macOS `node_modules` dataset remains [excluded from scores](#apfs-allocation) in both current and historical runs.

## NullDisk

Michael Wirth maintains this benchmark and makes [NullDisk](https://nulldisk.app), a free macOS disk analyzer whose CLI is one of the benchmarked tools. Anyone can inspect the [test scripts](https://github.com/mikewirth/diskscan-bench/tree/main/bench), check the [raw results](details.html) or [propose flag changes](https://github.com/mikewirth/diskscan-bench/blob/main/CONTRIBUTING.md).

**Timed CLI scan.** On macOS, Linux and Windows x64, the runner installs the [public CLI](https://nulldisk.app/cli) from its [release manifest](https://assets.nulldisk.app/releases/cli/latest.json) and verifies the archive checksum. To run the same scan, replace `./folder` with the directory to measure.

```sh
nulldisk scan ./folder --json --depth 0
```

Like `du -s`, the command scans the whole tree. `--depth 0` shows only the root total. The `size` field counts allocated bytes and counts each hard-linked file once. [See NullDisk timings and total checks](tools/nulldisk.html).

**Indexed Mac scan.** The [local Mac comparison](#local-mac-comparison) also measures the helper that builds a browsable catalog. Its memory and disk figures exclude the app window and layout process. Only the public CLI contributes to the speed ranking.

## Cache modes (never mixed)

Full runs start with two warm-ups. We time ten warm scans and, where supported, five cold scans per dataset. Each cold scan starts with a fresh cache preparation.

| Platform | Cold-cache preparation |
|---|---|
| macOS | Detach the dedicated case-sensitive APFS disk image, run `purge`, then reattach it. Detaching drops the volume’s cached pages. |
| Linux | Sync writes and clear the kernel page, directory and inode caches on the isolated runner. |
| Windows | Warm scans only. |

Smoke checks use the `small` dataset, one warm-up, three warm runs and up to two cold runs. They check that the tools work. The site prefers full runs for the leaderboard.

## Datasets
Synthetic datasets are produced by [`bench/gen.py`](https://github.com/mikewirth/diskscan-bench/blob/main/bench/gen.py) with seed 42; file contents are seeded too.

| id | shape |
|---|---|
| `small` | Smoke test with 2,000 tiny files, 50 nested directories, one directory with 1,000 entries, two 8 MiB files, two sparse files, 20 hard-link groups, symlink loops and four APFS clones on macOS |
| `tiny` | 150,000 files of 0–4 KiB in a two-level fan-out |
| `deep` | a 400-level chain of 1-character directory names, 2 files per level (100 levels on Windows) |
| `wide` | 50,000 entries in a single directory |
| `mixed` | 4×256 MiB files, 8 sparse 1 GiB files (4 KiB allocated), 2,000 files ×3 hard links, 200 symlinks + loop/self/dangling/dir links, 64 APFS clones of an 8 MiB file (macOS, `cp -c`), 5k misc files |
| `node_modules` | `npm ci --ignore-scripts` of a pinned lockfile ([datasets/node_modules](https://github.com/mikewirth/diskscan-bench/tree/main/datasets/node_modules)); optional per-OS binaries differ slightly by platform |
| `linux_kernel` | linux-6.6 release tarball (sha256 pinned), extracted. Not run on Windows (case-colliding file names) |

Each dataset has a manifest with counts of files, directories and symlinks, byte totals and a SHA-256 digest of the sorted relative paths, types and sizes.

### APFS allocation

APFS can release blocks on the first remount after `npm ci` without changing file lengths or inode numbers. The usual path, type and size digest stays the same even when the allocated total falls.

**Current harness.** On a dedicated macOS disk image, the runner remounts the volume after building or reusing each dataset, takes the reference, then remounts again and checks it before the first tool. These two setup remounts run outside timing and skip `purge`. The [cold-cache procedure](#cache-modes-never-mixed) still runs before each cold trial.

The runner repeats the reference walk after each tool’s warm and cold trials and after each separate resource scan. It checks the counts, totals, original manifest and a second digest of allocated bytes by path (`allocation_sha256` in the raw dataset record). A change stops the run before it writes results. No check runs between cold preparation and a timed scan. Resource-only runs on the image use the same setup and input checks. Runs without a dedicated image skip these steps.

**Earlier image runs.** The reference and the first tool’s initial scan ran before the first cold remount. Later tools could correctly report a smaller allocation for the same files. In [one archived run](results/2026-12-29/gh-macos-26-arm64/52558457080-4/results.json), BSD `du` itself reported 145,805,312 bytes for `node_modules` initially and 141,643,776 bytes in its resource scan. Those records retain their original totals and verdicts.

## Correctness

The [reference walker](https://github.com/mikewirth/diskscan-bench/blob/main/bench/refwalk.py) stays on one device and never follows symlinks. It calculates several totals so readers can see why a tool might disagree.

| Platform | Reference total |
|---|---|
| macOS and Linux | Allocated bytes (`st_blocks × 512`), including the root and directories. Each inode counts once. |
| Windows | Logical bytes with hard links counted once. |

Windows tool pages also show allocated bytes when available. After all timing and resource measurements for a dataset, a separate walk sums the NTFS allocation of regular files, counts each file once by volume and file ID, and skips reparse points. Small files may use no separate data blocks. Sparse files can occupy much less space than their logical length, while cluster rounding can make other files occupy more.

**Files + dirs** adds the directory sizes from the independent reference walk to allocated file bytes. We subtract `logical_dedup` from `logical_with_dirs_dedup` to isolate the size Windows reports for directories, including the scan root. This gives a comparison for scanners that include directory metadata. Neither column changes the logical-size verdict or the speed score.

The raw data also reports totals with and without directory sizes and hard-link deduplication. A result passes within **0.1%** of the reference, or **6%** for rounded, human-readable output. A zero reference or missing tool total yields an unknown check. The results link to the closest accounting convention when possible.

## Resource measurements

The [Resources page](resources.html) compares a separate, untimed scan after the speed tests for each dataset. It uses the same inputs, flags and total checks without controlling cache state. Resource-only runs skip timing and save `resources.json`. These measurements never change scores or badges.

| Column | What it measures |
|---|---|
| Process RSS | Peak resident memory of the scanner in a separate instrumented check. For automated apps we use the app’s own measurement. Resource-only runs omit this column. |
| Peak tree RSS | Largest simultaneous sample of the scanner and its live descendants. Shared memory can count more than once. |
| Peak disk | Largest observed allocation of regular files in the private workspace, including exports and indexes. |
| Retained disk | Space still allocated when the tool exits, before cleanup. This amount is included in peak disk. |

**Reading a dash or zero.** A dash means the measurement was unavailable or the scan failed. Zero means no allocation was observed in the workspace. A scan can still write outside it or create and remove files between samples. These columns measure space occupied, not cumulative I/O.

**Memory sampling.** We request a 2 ms pause between sweeps. Short peaks and detached children can escape observation. A single sample can catch only startup, so we keep that value in the raw JSON and require at least two samples to display a tree peak. We use psutil and, on macOS, `proc_listpids`. For GUI automation we identify the registered executable among the wrapper’s children and measure its subtree. The wrapper, sampler and timing tool are excluded.

**Disk sampling.** Each observation gets a private working directory, home, temporary storage, cache, configuration and data folders. Examples include ncdu’s JSON export and the Mac scanner’s SQLite catalog, journal and shared memory. We count each file once by device and inode. Unix reports `st_blocks × 512`. Windows reports [allocated bytes](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_standard_info) for the default stream. Small NTFS files can reside in metadata and use zero separate data blocks.

Directory metadata, inputs, captured output, reparse points, symlinks and unlinked open files are excluded. Cloned files can share blocks. A denied allocation query leaves the peak unavailable. We retry the retained measurement at exit. Historical timing results remain available even when resource data is missing.

### Local Mac comparison

The [28 December 2026 run](results/2026-12-28/local-macos-arm64/resources.json) used all five seed-42
synthetic trees on one Apple M4 with 24 GiB of RAM and macOS 26.3 on APFS. It used the local
1.2.4 CLI and a standalone native Mac scanner built from the same sources. The helper alone ran in compact indexed mode.
We used ncdu 2.9.2 on this Mac.
Both NullDisk tools matched every reference exactly. On the deep tree dumac exited with signal 6.
On small and mixed, pdu matched the allocation with hard links counted per name.

To repeat the comparison with public tools, follow the [installation steps](https://github.com/mikewirth/diskscan-bench#run-it-yourself)
and run the commands below. The installer uses the current public CLI manifest. Compare the
recorded versions when interpreting differences between runs.

```sh
python3 bench/run.py --resources-only --datasets tiny,wide,mixed,deep,small \
  --data-root .tools/data --out results/local/reproduction
python3 site/build.py
```

The public installer omits the indexed helper. To include it when a compatible standalone
`nulldisk-scan-agent` is already available on PATH, add `--indexed-version 1.2.4` to the
resource command, substituting the actual version. The runner requires a completed NDJSON
tree and an SQLite catalog. Public CLI runs need neither the helper nor its source.

## GUI track

GUI times include app launch and any export needed to signal completion. Apps have a separate ranking against the same platform baseline. We read the total from the app’s export or interface and apply the same [accuracy checks](#correctness).

| App | Platform | Completion and total |
|---|---|---|
| WinDirStat 2.9.3 | Windows | Process exits after saving the CSV. We read the exact total from the export. |
| SpaceSniffer 1.3.0.2 | Windows | Process exits after writing the configured root byte count to a text file. |
| QDirStat | Linux | The app logs “Reading finished” for its process. We read the root size through accessibility. |
| K4DirStat | Linux | The status bar reports “Finished”. We read the root subtotal through accessibility. |

The [automation scripts](https://github.com/mikewirth/diskscan-bench/tree/main/bench/gui) poll every 20 ms where a completion signal is needed. Timing stops at the signal. Reading the total and closing the app happen afterwards. The raw JSON preserves the wrapper duration as `wrapper_wall`. A timeout invalidates the run. Linux uses the Ubuntu packages under Xvfb with D-Bus and AT-SPI. The runner verifies Windows downloads by checksum.

**Why Mac apps are on hold.** On the earlier macOS 14 runner, the same apps took 50–75 times longer on the APFS test image than on the boot disk. The 150,000-file tree took about 115 seconds in OmniDiskSweeper, 50–70 seconds in GrandPerspective and 190 seconds in Disk Inventory X. [The Mac scripts](https://github.com/mikewirth/diskscan-bench/blob/main/bench/gui/macos_app.py) can read their totals, but testing all cache modes exceeded the runner budget. The [program catalog](catalog.html) explains other exclusions and licensing limits.

## Hardware and noise

GitHub hosts the Linux and Windows x86-64 runners and the macOS 26 Apple Silicon runner. Shared machines and virtual storage add noise. Compare scanners on the same machine within the same run. Each result records the runner image, processor, memory and filesystem.

The site uses the newest full run per operating system, even when the runner label changes. It falls back to a smoke check only if a full run is unavailable. Older Mac results retain the `gh-macos-14-arm64` label. The current label is `gh-macos-26-arm64`.

The [run archive](details.html) preserves earlier measurements. Results live under `results/<date>/<runner-label>/results.json`. Further runs that day get a `<run-id>-<attempt>/` subdirectory.
