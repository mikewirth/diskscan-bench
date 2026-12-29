"""Private-to-run diagnostics using the published tools. No leaderboard output."""
import json
import os
import random
import resource
import statistics
import subprocess
import time

import run

root = os.environ["DSB_DATA"]
os.makedirs(root, exist_ok=True)
rng = random.Random(42)
config = {x["id"]: x["cmd"] for x in run.for_platform()}
print(run.runner_info(root))
for dataset in ["mixed", "wide", "linux_kernel", "tiny", "node_modules", "deep"]:
    tree = os.path.join(run.build_dataset(dataset, root), "tree")
    tools = ["du", "3", "5", "8", "12"]
    if dataset != "deep":
        tools.append("dumac")
    else:
        tools = ["du", "3", "8"]
    for repeat in range(2):
        rng.shuffle(tools)
        for setting in tools:
            cmd = config[setting] if setting in config else config["nulldisk"] + ["--jobs", setting]
            argv = [arg.replace("{path}", tree) for arg in cmd]
            subprocess.run(["bash", "bench/macos_remount.sh"], check=True)
            samples = []
            for j in range(6):
                prev = resource.getrusage(resource.RUSAGE_CHILDREN)
                t = time.perf_counter()
                out = subprocess.check_output(argv)
                elapsed = time.perf_counter() - t
                cpu = resource.getrusage(resource.RUSAGE_CHILDREN)
                samples.append([round(x * 1000, 2) for x in (elapsed, cpu.ru_stime - prev.ru_stime, cpu.ru_utime - prev.ru_utime)])
            total = json.loads(out)["tree"]["size"] if setting.isdigit() else out.decode().split()[0]
            print(dataset, setting, repeat, total, "cold", samples[0][0], "warm", statistics.median(v[0] for v in samples[2:]))
            with open("timings.jsonl", "a") as f:
                print(json.dumps([dataset, setting, repeat, total, samples]), file=f)
