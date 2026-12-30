#!/usr/bin/env python3
"""diskscan-bench runner.

  python bench/run.py --profile smoke|full [--data-root DIR] [--out results/DATE/RUNNER]

Steps per dataset: build (deterministic) -> settle dedicated APFS image if used -> reference walk + manifest ->
for each tool: one instrumented run (reported total, peak RSS, exit code) ->
hyperfine warm -> hyperfine cold (where the platform supports cache eviction).
Then one untimed resource observation per tool, or just that pass with --resources-only.
"""
import argparse, datetime, json, os, platform, re, shlex, shutil, statistics, subprocess, sys, tarfile, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from tools import for_platform, mark_failed_timings, PLAT, PLANNED_GUI
import refwalk, gen, resources, macos_image

os.environ["PATH"] = os.path.join(ROOT, ".tools", "bin") + os.pathsep + os.environ["PATH"]
KERNEL = ("6.6", "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.6.tar.xz",
          "d926a06c63dd8ac7df3f86ee1ffc2ce2a3b81a2d168484e76b5b389aba8e56d0")
PROFILES = {
    "smoke": dict(datasets=["small"], warm_runs=3, cold_runs=2, warmup=1),
    "full": dict(datasets=["tiny", "deep", "wide", "mixed", "node_modules", "linux_kernel"],
                 warm_runs=10, cold_runs=5, warmup=2),
}

def sh(cmd, **kw):
    return subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, errors="replace", **kw)

# ---------------- datasets ----------------
def build_dataset(name, root):
    path = os.path.join(root, name)
    if os.path.exists(os.path.join(path, ".dsb-done")):
        return path
    shutil.rmtree(path, ignore_errors=True)
    t0 = time.time()
    if name in ("small", "tiny", "deep", "wide", "mixed"):
        gen.generate(os.path.join(path, "tree"), name, 42, 1.0)
    elif name == "node_modules":
        os.makedirs(os.path.join(path, "tree"))
        for f in ("package.json", "package-lock.json"):
            shutil.copy(os.path.join(ROOT, "datasets", "node_modules", f), os.path.join(path, "tree", f))
        npm = "npm.cmd" if PLAT == "windows" else "npm"
        subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=os.path.join(path, "tree"), check=True)
    elif name == "linux_kernel":
        ver, url, sha = KERNEL
        tmp = os.path.join(root, "linux.tar.xz")
        if not os.path.exists(tmp):
            subprocess.run(["curl", "-sSfL", "-o", tmp, url], check=True)
        got = sh(["shasum", "-a", "256", tmp] if PLAT == "macos" else ["sha256sum", tmp]).stdout.split()[0]
        assert got == sha, f"kernel tarball sha mismatch {got}"
        os.makedirs(os.path.join(path, "tree"))
        subprocess.run(["tar", "-xJf", tmp, "-C", os.path.join(path, "tree")], check=True)
        os.remove(tmp)
    open(os.path.join(path, ".dsb-done"), "w").write(str(time.time() - t0))
    return path

# ---------------- parsing ----------------
INT = re.compile(r"\d[\d,]*")
def ints(s): return [int(x.replace(",", "")) for x in INT.findall(s)]
UNITS = {"": 1, "B": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}

def parse_total(t, out, scratch, path):
    p = t["parse"]; lines = [l for l in out.splitlines() if l.strip()]
    try:
        if p == "first_int":
            return ints(lines[0])[0]
        if p == "first_int_kib":
            return ints(lines[0])[0] * 1024
        if p == "last_int":
            return ints(lines[-1])[0]
        if p == "human":
            m = re.match(r"\s*([\d.]+)\s*([KMGT]?)i?B?", lines[0])
            return int(float(m.group(1)) * UNITS[m.group(2)])
        if p == "ncdu_json":
            return ncdu_total(json.load(open(scratch, encoding="utf-8", errors="replace")))
        if p == "sysinternals_csv":
            hdr = [h.strip() for h in lines[0].split(",")]
            row = lines[-1].rsplit(",", len(hdr) - 1)
            return int(row[hdr.index("DirectorySize")])
        if p == "windirstat_csv":
            return windirstat_total(scratch + ".csv")
        if p == "indexed_ndjson":
            event = json.loads(lines[-1])
            if event["type"] != "complete" or event["tree"].get("isIncomplete"):
                return "missing or incomplete indexed scan"
            return event["tree"]["size"]
        if p == "nulldisk_json":
            return find_bytes(json.loads(out))
        if p == "gui_json":  # bench/gui harnesses: last stdout line is JSON with the total read from the app
            j = json.loads(lines[-1])
            return j["total_bytes"] if "total_bytes" in j else f"harness error: {j.get('error')}"
    except Exception as e:
        return f"parse error: {e}"
    return None

def ncdu_total(j):
    seen = set()
    def rec(node):
        info = node[0] if isinstance(node, list) else node
        tot = 0
        key = info.get("ino")
        hl = info.get("hlnkc") or (info.get("nlink", 1) > 1)
        if not (hl and key in seen):
            tot += info.get("dsize", 0)
            if hl: seen.add(key)
        if isinstance(node, list):
            for c in node[1:]: tot += rec(c)
        return tot
    return rec(j[3])

def windirstat_total(fn):
    import csv
    rows = list(csv.reader(open(fn, encoding="utf-8-sig", errors="replace")))
    hdr = [h.lower() for h in rows[0]]
    col = next(i for i, h in enumerate(hdr) if "size" in h and "alloc" not in h and "disk" not in h)
    return max(int(float(r[col])) for r in rows[1:] if len(r) > col and r[col].replace(".", "").isdigit())

def find_bytes(j):
    """NullDisk JSON (schemaVersion 1): tree.size = allocated bytes of the root, hard links once."""
    if isinstance(j, dict) and isinstance(j.get("tree"), dict) and isinstance(j["tree"].get("size"), int):
        return j["tree"]["size"]
    for k in ("allocated_bytes", "total_allocated_bytes", "allocated", "size_on_disk", "disk_bytes", "total_bytes", "bytes", "size"):
        if isinstance(j, dict) and isinstance(j.get(k), int): return j[k]
    if isinstance(j, dict):
        for k in ("total", "summary", "root"):
            if k in j:
                r = find_bytes(j[k])
                if isinstance(r, int): return r
    return "parse error: no total field"

# ---------------- correctness ----------------
def record_windows_allocation(path, ref):
    """Second size reference, separate from the logical-size correctness test."""
    if PLAT != "windows" or resources.windows_allocation is None:
        return
    try:
        ref["windows_allocated_files"] = resources.allocated(path)
    except OSError as exc:
        # Keep the original timings if any file cannot be inspected.
        print("Windows file allocation unavailable:", type(exc).__name__, flush=True)


def judge(t, val, ref):
    if not isinstance(val, int):
        return dict(status="unknown", note=str(val) if val else "tool does not print a total")
    if t["metric"] == "allocated" and ref.get("alloc_du") is not None:
        canon = "alloc_du"; cands = ["alloc_du", "alloc_files_dedup", "alloc_nodedup", "alloc_files_nodedup"]
    else:
        canon = "logical_dedup"; cands = ["logical_dedup", "logical", "logical_with_dirs_dedup", "logical_with_dirs"]
    tol = {"exact": 0.001, "kib": 0.001, "human": 0.06}.get(t["precision"], 0.001)
    def diff(k): return (val - ref[k]) / ref[k] if ref[k] else 0.0
    if not ref[canon]:
        return dict(status="unknown", note="reference total is 0")
    d = diff(canon)
    best = min(cands, key=lambda k: abs(diff(k)))
    ok = abs(d) <= tol
    return dict(status="agrees" if ok else "disagrees", reference=canon, reference_value=ref[canon],
                diff_pct=round(d * 100, 3), closest_semantics=best if abs(diff(best)) <= tol else None)

# ---------------- execution ----------------
def fill(cmd, path, scratch):
    return [c.replace("{path}", path).replace("{out}", scratch).replace("{gui}", os.path.join(HERE, "gui")) for c in cmd]

def harness_timing(m, times, runs, warmup):
    """GUI harness tools: replace the wrapper's lifetime by the launch->completion-signal time each run measured itself
    (appended to $DSB_GUI_TIMES). The wrapper's own wall times are kept under wrapper_wall."""
    if not m or "error" in m:
        return m
    keep = ("median_s", "mean_s", "stddev_s", "min_s", "max_s", "times_s")
    m["wrapper_wall"] = {k: m.get(k) for k in keep}
    m["peak_rss_median_bytes"] = None  # hyperfine measured the wrapper, not the app
    if len(times) != runs + warmup:
        m["invalid"] = f"harness reported {len(times)} completion times for {runs + warmup} runs"
        return m
    ts = times[warmup:]
    m.update(median_s=statistics.median(ts), mean_s=statistics.fmean(ts), stddev_s=statistics.stdev(ts) if len(ts) > 1 else None,
             min_s=min(ts), max_s=max(ts), times_s=ts, timing="harness: process launch -> completion signal")
    return m

def harness_report(stdout):
    """Only the app measurement reported by the harness is meaningful."""
    try:
        report = json.loads(stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {}
    if not isinstance(report, dict) or "error" in report:
        return {}
    return report


def read_times(fn):
    try:
        return [float(x) for x in open(fn).read().split()]
    except OSError:
        return []

def instrumented(argv, timeout=900):
    """Run once; return (stdout, exit, seconds, peak_rss_bytes)."""
    t0 = time.time()
    if PLAT == "linux" and os.path.exists("/usr/bin/time"):
        p = subprocess.run(["/usr/bin/time", "-v"] + argv, capture_output=True, text=True, errors="replace", timeout=timeout)
        m = re.search(r"Maximum resident set size \(kbytes\): (\d+)", p.stderr)
        return p.stdout, p.returncode, time.time() - t0, int(m.group(1)) * 1024 if m else None
    if PLAT == "macos":
        p = subprocess.run(["/usr/bin/time", "-l"] + argv, capture_output=True, text=True, errors="replace", timeout=timeout)
        m = re.search(r"(\d+)\s+maximum resident set size", p.stderr)
        return p.stdout, p.returncode, time.time() - t0, int(m.group(1)) if m else None
    try:
        import psutil
        pr = psutil.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        peak = 0
        while pr.poll() is None:
            if time.time() - t0 > timeout:
                pr.kill(); raise subprocess.TimeoutExpired(argv, timeout)
            try: peak = max(peak, pr.memory_info().peak_wset)
            except Exception: pass
            time.sleep(0.02)
        out = resources.decode_stdout(pr.stdout.read())
        return out, pr.returncode, time.time() - t0, peak or None
    except ImportError:
        p = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout)
        return p.stdout, p.returncode, time.time() - t0, None

def cold_prepare():
    if PLAT == "linux":
        return "sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null"
    if PLAT == "macos" and os.environ.get("DSB_DMG"):
        return f"bash {shlex.quote(os.path.join(HERE, 'macos_remount.sh'))}"
    return None

def hyperfine(argv, runs, warmup, prepare, jf):
    cmd = ["hyperfine", "-N", "-i", "--runs", str(runs), "--export-json", jf, "--style", "basic"]
    if warmup: cmd += ["--warmup", str(warmup)]
    if prepare: cmd += ["--prepare", prepare]
    cmd.append(shlex.join(argv))  # hyperfine -N splits POSIX-style; single quotes keep Windows backslashes literal
    p = sh(cmd, timeout=7200)
    if p.returncode != 0:
        return dict(error=(p.stderr or p.stdout)[-800:])
    r = json.load(open(jf))["results"][0]
    if "summary" in r:  # hyperfine >= 2.0 schema
        w = r["summary"]["time_wall_clock"]; m = r["summary"].get("memory_peak_resident") or {}
        g = lambda k: (r["summary"].get(k) or {}).get("mean")
        times = [x["time_wall_clock"]["value"] for x in r["measurements"]]
        codes = sorted({x.get("exit_code") for x in r["measurements"]}, key=str)
        return dict(median_s=w["median"], mean_s=w["mean"], stddev_s=w.get("stddev"), min_s=w["min"], max_s=w["max"],
                    runs=len(times), times_s=times, user_s=g("time_user"), system_s=g("time_system"),
                    peak_rss_median_bytes=m.get("median"), exit_codes=codes)
    times = r["times"]
    return dict(median_s=r["median"], mean_s=r["mean"], stddev_s=r.get("stddev"), min_s=r["min"], max_s=r["max"],
                runs=len(times), times_s=times, user_s=r.get("user"), system_s=r.get("system"),
                exit_codes=sorted(set(r.get("exit_codes") or [])))

def tool_version(t):
    if t.get("version"):
        p = sh(t["version"])
        v = (p.stdout or p.stderr).strip().splitlines()
        if PLAT == "macos" and t["id"] == "du":
            return "BSD du (macOS " + platform.mac_ver()[0] + ")"
        return v[0] if v else None
    return t.get("version_static")

def runner_info(data_root):
    i = dict(platform=PLAT, os=platform.platform(), machine=platform.machine(), cpus=os.cpu_count(),
             python=platform.python_version(),
             image=os.environ.get("ImageOS"), image_version=os.environ.get("ImageVersion"),
             runner_name=os.environ.get("RUNNER_NAME"), runner_environment=os.environ.get("RUNNER_ENVIRONMENT"),
             label=os.environ.get("DSB_RUNNER_LABEL"), github_run=os.environ.get("GITHUB_RUN_ID"),
             commit=os.environ.get("GITHUB_SHA"))
    if PLAT == "linux":
        i["cpu_model"] = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), None)
        i["mem_bytes"] = int(next(l.split()[1] for l in open("/proc/meminfo") if l.startswith("MemTotal"))) * 1024
        i["filesystem"] = sh(["df", "-T", data_root]).stdout.splitlines()[-1].split()[1]
        i["kernel"] = platform.release()
    elif PLAT == "macos":
        i["cpu_model"] = sh(["sysctl", "-n", "machdep.cpu.brand_string"]).stdout.strip()
        i["mem_bytes"] = int(sh(["sysctl", "-n", "hw.memsize"]).stdout.strip())
        i["macos"] = platform.mac_ver()[0]
        fs = re.search(r"Type \(Bundle\):\s+(\S+)", sh(["diskutil", "info", data_root]).stdout)
        i["filesystem"] = (fs.group(1) if fs else "apfs") + (" (dedicated disk image)" if os.environ.get("DSB_DMG") else "")
    else:
        i["cpu_model"] = platform.processor()
        try:
            import psutil; i["mem_bytes"] = psutil.virtual_memory().total
        except ImportError: pass
        i["filesystem"] = "NTFS"
    return i

def resource_pass(t, path, ref):
    path = os.path.abspath(path)
    stats = resources.measure(t, lambda out: fill(t["cmd"], path, out),
                              lambda stdout, out: parse_total(t, stdout, out, path))
    if "reported_bytes" in stats:
        stats["correctness"] = judge(t, stats["reported_bytes"], ref)
    return stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="smoke", choices=PROFILES)
    ap.add_argument("--data-root", default=os.environ.get("DSB_DATA", os.path.join(tempfile.gettempdir(), "dsb-data")))
    ap.add_argument("--out", default=None)
    ap.add_argument("--datasets", default=None, help="comma list overriding the profile")
    ap.add_argument("--tools", default=None, help="comma list of tool ids")
    ap.add_argument("--resources-only", action="store_true", help="skip timing and write a separate resources.json")
    ap.add_argument("--indexed-version", help="also measure a locally supplied nulldisk-scan-agent build (macOS, resources only)")
    a = ap.parse_args()
    if a.indexed_version and not re.fullmatch(r"[0-9]+(?:[.][0-9]+)+", a.indexed_version):
        ap.error("--indexed-version expects a numeric version such as 1.2.4")
    if a.indexed_version and (PLAT != "macos" or not a.resources_only or not shutil.which("nulldisk-scan-agent")):
        ap.error("--indexed-version needs --resources-only and nulldisk-scan-agent on macOS")
    prof = PROFILES[a.profile]
    datasets = a.datasets.split(",") if a.datasets else prof["datasets"]
    if PLAT == "windows" and "linux_kernel" in datasets:
        datasets.remove("linux_kernel")  # case-colliding names + symlinks; see methodology
    os.makedirs(a.data_root, exist_ok=True)
    date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    label = os.environ.get("DSB_RUNNER_LABEL", f"local-{PLAT}")
    out = a.out or os.path.join(ROOT, "results", date, label)
    os.makedirs(out, exist_ok=True)
    scratch_dir = tempfile.mkdtemp(prefix="dsb-scratch-") if not a.resources_only else None
    tools = for_platform()
    if a.indexed_version:
        tools.append(dict(id="nulldisk-indexed", name="NullDisk indexed Mac helper (local)", homepage="https://nulldisk.app",
                          cmd=["nulldisk-scan-agent", "{path}", "--compact", "--catalog-dir", "{out}", "--indexed"],
                          version_static=a.indexed_version, parse="indexed_ndjson", metric="allocated", precision="exact",
                          status="active", track="helper"))
    if a.tools: tools = [t for t in tools if t["id"] in a.tools.split(",")]
    prep = cold_prepare()
    apfs_image = PLAT == "macos" and bool(os.environ.get("DSB_DMG"))
    res = dict(schema=1, generated_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
               profile=a.profile, runner=runner_info(a.data_root),
               cache_modes={"warm": True, "cold": bool(prep)},
               cold_method={"linux": "sync + echo 3 > /proc/sys/vm/drop_caches before every run",
                            "macos": "detach + `purge` + reattach of a dedicated APFS disk image before every run",
                            "windows": "not supported on hosted runners yet (planned: VHD detach/attach)"}[PLAT],
               tools={}, datasets={}, results=[], planned_gui=[dict(platform=p, name=n, reason=r) for p, n, r in PLANNED_GUI])
    if a.resources_only:
        res["cache_modes"] = {"warm": False, "cold": False}
        del res["cold_method"], res["planned_gui"]
    res["resource_psutil_version"] = resources.psutil.__version__ if resources.psutil else None
    for t in tools:
        req = t.get("requires") or t["cmd"][0]
        present = os.path.exists(os.path.join(ROOT, req)) if req.startswith(".tools/") else shutil.which(req) is not None
        st = t["status"] if present else ("pending" if t.get("optional") else "missing")
        res["tools"][t["id"]] = dict(name=t["name"], homepage=t["homepage"], track=t["track"], metric=t["metric"],
                                     pin=t.get("pin"), status=st, ok_exit=t.get("ok_exit", [0]),
                                     version=tool_version(t) if present else None,
                                     cmd=t["cmd"], notes=t.get("notes"), method=t.get("method"))
    if a.resources_only and "nulldisk" in res["tools"]:
        res["tools"]["nulldisk"].update(pin=None, notes="Local executable identified by --version")
    for ds in datasets:
        print(f"== dataset {ds}", flush=True)
        try:
            path = os.path.join(build_dataset(ds, a.data_root), "tree")
            if not apfs_image:
                ref = refwalk.walk(path, manifest=True)
        except Exception as e:
            print("dataset failed:", ds, e, flush=True)
            res.setdefault("dataset_errors", {})[ds] = str(e)[:500]
            continue
        # A failed remount can leave the volume detached. Stop the run before
        # building anything else or publishing results from an unstable input.
        if apfs_image:
            ref = macos_image.reference(path)
        res["datasets"][ds] = ref
        print(json.dumps(ref), flush=True)
        for t in tools:
            if res["tools"][t["id"]]["status"] != "active":
                continue
            if a.resources_only:
                res["results"].append(dict(tool=t["id"], dataset=ds, track=t["track"]))
                continue
            scratch = os.path.join(scratch_dir, f"{t['id']}-{ds}.out")
            argv = fill(t["cmd"], path, scratch)
            print(f"-- {t['id']} {shlex.join(argv)}", flush=True)
            entry = dict(tool=t["id"], dataset=ds, track=t["track"])
            harness = t.get("timing") == "harness"
            times_fn = scratch + ".times"
            if harness:
                os.environ["DSB_GUI_TIMES"] = times_fn
            else:
                os.environ.pop("DSB_GUI_TIMES", None)
            try:
                stdout, code, secs, rss = instrumented(argv, timeout=300 if t['track'] == 'gui' else 900)
            except subprocess.TimeoutExpired:
                if apfs_image:
                    macos_image.verify(path, ref, t["id"] + " timeout")
                entry["error"] = "timeout in instrumented run"; res["results"].append(entry); continue
            total = parse_total(t, stdout, scratch, path)
            entry.update(exit_code=code, peak_rss_bytes=None if harness else rss, reported_bytes=total if isinstance(total, int) else None,
                         correctness=judge(t, total, ref), stdout_head=stdout[:300])
            if code not in t.get("ok_exit", [0]):
                entry["correctness"]["note"] = f"exit code {code}"
            if harness:
                h = harness_report(stdout)
                entry.update(peak_rss_bytes=h.get("peak_rss_bytes"),
                             harness={k: h.get(k) for k in ("elapsed_s", "signal", "displayed", "poll_s")})
            for mode, runs, warmup, pre in (("warm", prof["warm_runs"], prof["warmup"], None), ("cold", prof["cold_runs"], 0, prep)):
                if mode == "cold" and not prep:
                    entry["cold"] = None; continue
                open(times_fn, "w").close()
                entry[mode] = hyperfine(argv, runs, warmup, pre, scratch + f".{mode}.json")
                if harness:
                    entry[mode] = harness_timing(entry[mode], read_times(times_fn), runs, warmup)
            mark_failed_timings(entry, t.get("ok_exit", [0]))
            print(json.dumps({k: entry[k] for k in ("reported_bytes", "correctness")}),
                  "warm", entry["warm"].get("median_s"), "cold", (entry["cold"] or {}).get("median_s"), flush=True)
            res["results"].append(entry)
            # Check between tools, never between cold preparation and a scan.
            if apfs_image:
                macos_image.verify(path, ref, t["id"])
        # Observe resources only after every timed run on this dataset.
        by_id = {t["id"]: t for t in tools}
        for entry in res["results"]:
            if entry["dataset"] == ds and "error" not in entry:
                stats = resource_pass(by_id[entry["tool"]], path, ref)
                if apfs_image:
                    macos_image.verify(path, ref, entry["tool"] + " resource pass")
                entry["resources"] = stats
                print("-- resources", entry["tool"], json.dumps(stats), flush=True)
        # Keep the secondary Windows walk after all measurements.
        record_windows_allocation(path, ref)
    filename = "resources.json" if a.resources_only else "results.json"
    with open(os.path.join(out, filename), "w") as f:
        json.dump(res, f, indent=1)
    print("wrote", os.path.join(out, filename))

if __name__ == "__main__":
    main()
