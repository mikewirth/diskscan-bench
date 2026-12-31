"""Diagnostic reader comparison only. No ranking or Pages output."""
import os, json, statistics, random, resource, time, subprocess, pathlib
import run, install, refwalk

sha=pathlib.Path("candidate/sha").read_text().strip()
assert len(sha)==64 and int(sha,16)
install.place("apfs-probe",f"https://assets.nulldisk.app/releases/cli/candidates/{sha}/apfs-probe.tar.gz","nulldisk",sha)
root=os.environ["DSB_DATA"]
os.makedirs(root,exist_ok=True)
print(run.runner_info(root))
rng=random.Random(741)
args={t["id"]: t["cmd"] for t in run.for_platform()}
def cmd(setting,tree):
    if setting=="candidate":
        return ["apfs-probe","scan",tree,"--json","--depth","0"]
    return run.fill(args[setting],tree,"")

def measure(command):
    p=resource.getrusage(resource.RUSAGE_CHILDREN)
    start=time.perf_counter()
    out=subprocess.check_output(command)
    elapsed=time.perf_counter()-start
    q=resource.getrusage(resource.RUSAGE_CHILDREN)
    report=json.loads(out) if command[0] in ('apfs-probe','nulldisk') else {}
    if report:assert not report['incomplete']
    return [round(1000*t,3) for t in (elapsed,q.ru_stime-p.ru_stime,q.ru_utime-p.ru_utime,report.get("elapsedSeconds",0))],report.get("stats")

for ds in ['deep','tiny','wide','mixed','linux_kernel','node_modules']:
    tree=os.path.join(run.build_dataset(ds,root),"tree")
    before=measure(cmd('nulldisk',tree))[1]
    # APFS may release excess allocation on unmount after a fresh npm install.
    # Measure all references against the same stabilized volume.
    subprocess.run(['bash','bench/macos_remount.sh'],check=True)
    ref=measure(cmd('nulldisk',tree))[1]
    system_bytes=int(subprocess.check_output(['du','-sk',tree]).split()[0])*1024
    print('Reference',ds,before,ref,system_bytes,flush=True)
    assert ref["bytesScanned"]==system_bytes,(ds,ref,system_bytes)
    cases=['candidate','nulldisk','du']
    if ds!='deep': cases.append('dumac')
    for rep in range(3):
        rng.shuffle(cases)
        for setting in cases:
            argv=cmd(setting,tree)
            subprocess.run(['bash','bench/macos_remount.sh'],check=True)
            cold,stats=measure(argv)
            assert stats is None or stats==ref,(ds,setting,stats,ref)
            # Measure independent rescans before the reference walk fills
            # the OS name cache. These are separate from the warm series.
            immediate = []
            for _ in range(2):
                result, stats = measure(argv)
                assert stats is None or stats == ref, (ds,setting,stats,ref)
                immediate.append(result)
            print("Rescan", ds, setting, rep, immediate, flush=True)
            # Verify the same files before warm runs, like the public harness.
            assert refwalk.walk(tree,manifest=True)["alloc_du"]==system_bytes
            samples=[cold]
            for j in range(8):
                result,stats=measure(argv)
                assert stats is None or stats==ref,(ds,setting,stats,ref)
                samples.append(result)
            warm=list(map(statistics.median,zip(*samples[4:])))
            print('APFS',ds,setting,rep,samples[0],warm,flush=True)
            with open("timings.jsonl","a") as out:
                print(json.dumps([ds,setting,rep,immediate,samples]),file=out)
