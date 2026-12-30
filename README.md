# diskscan-bench

A neutral, reproducible benchmark of **disk-usage scanners**: `du`, diskus, dust, dua-cli, gdu, ncdu, pdu, erdtree, dumac,
Sysinternals du, and GUI analyzers (WinDirStat, SpaceSniffer, QDirStat, K4DirStat; ranked separately). It covers **macOS, Linux and Windows**, measures
**cold and warm cache separately**, and has a **correctness table** that compares each tool's total with a reference walker.

**Results:** https://mikewirth.github.io/diskscan-bench/ · [Memory and disk space](https://mikewirth.github.io/diskscan-bench/resources.html) · **Methodology:** https://mikewirth.github.io/diskscan-bench/methodology.html · raw JSON in [`results/`](results/)

> **Disclosure.** This project is maintained by Michael Wirth, the maker of [NullDisk](https://nulldisk.app), a macOS
> disk analyzer that is also benchmarked here (via its public CLI). To keep this fair, everything is public: the harness, every flag,
> the datasets and the raw per-run data. **Tool authors can change their own tool's flags by pull request.** Disagreements
> in totals are flagged, never used to exclude a tool.

> **Noise caveat.** Leaderboard numbers come from GitHub-hosted runners (shared VMs). They are indicative, so compare tools
> within one run. Runner specs are recorded with every result. Dedicated machines can be added later.

## Run it yourself
```sh
python3 -m pip install psutil==7.2.2 markdown
python3 bench/install.py                 # pinned tool versions -> .tools/bin
python3 bench/run.py --profile smoke     # small dataset, fast
python3 bench/run.py --profile full      # all datasets (needs ~5 GB, sudo for cold cache on Linux)
python3 site/build.py                    # static site -> _site/
```
On macOS, cold-cache runs need a dedicated APFS disk image. See [the workflow](.github/workflows/bench.yml) for the `hdiutil` setup and the `DSB_DMG`, `DSB_MNT` and `DSB_DATA` variables. With `DSB_DMG` set, even resource-only runs [remount the image during setup](docs/methodology.md#apfs-allocation). Keep the checkout, working directory and output outside the image.

## Comparing memory and disk space

Open `_site/resources.html` after building the site. Each benchmark adds an untimed pass for
peak process-tree RSS, peak allocated scratch space and retained files at exit. See the
[measurement rules and native Mac example](docs/methodology.md#resource-measurements).
Keep local observations separate from timed results with the following commands.

```sh
python3 bench/run.py --resources-only --datasets tiny,wide --out results/local/sample
python3 site/build.py
python3 -m unittest discover -s tests -v
```

## Layout
| path | what |
|---|---|
| `bench/tools.py` | tool registry: commands, pinned versions, how totals are parsed; also the planned GUI tools with reasons |
| `bench/install.py` | pinned installs (release binaries, or `cargo install --locked` / brew where needed) |
| `bench/gen.py` | deterministic dataset generator (seed 42) |
| `bench/refwalk.py` | reference walker and dataset manifest |
| `bench/run.py` | runner: hyperfine warm/cold, peak RSS, correctness, runner specs, JSON output |
| `bench/archive_results.py` | store current workflow artifacts without overwriting earlier runs |
| `bench/resources.py` | process-tree and isolated workspace sampler |
| `bench/gui/` | GUI-track harnesses: launch an app, wait for its completion signal (UI automation), read its total |
| `results/<date>/<runner>/results.json` | versioned results (CC-BY-4.0) |
| `site/build.py` | static site, charts, correctness table and SVG badges, published by GitHub Pages |
| `site/catalog.py` | every known disk analyzer (benchmarked or not) with licence and the reason it isn't benchmarked; merged with `bench/tools.py` on the site's *All programs* page |

## Badges
Each tool gets a badge, e.g. `https://mikewirth.github.io/diskscan-bench/badges/dust.svg`. See the [badges page](https://mikewirth.github.io/diskscan-bench/badges.html).

## Adding or tuning a tool
Open a [“Submit your tool”](../../issues/new?template=submit-tool.yml) issue, or send a PR to `bench/tools.py`. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License
Code: MIT OR Apache-2.0 ([LICENSE-MIT](LICENSE-MIT), [LICENSE-APACHE](LICENSE-APACHE)). Results data and charts: [CC-BY-4.0](results/LICENSE).
Third-party tools are downloaded at run time from their upstream releases under their own licences and are not redistributed here.
