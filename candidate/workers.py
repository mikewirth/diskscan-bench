"""Diagnostic reader comparison only. No ranking or Pages output."""
import os, json, statistics, random, resource, time, subprocess, pathlib
import run, install

sha=pathlib.Path("candidate/sha").read_text().strip()
assert len(sha)==64 and int(sha,16)
install.place("apfs-probe",f"https://assets.nulldisk.app/releases/cli/candidates/{sha}/apfs-probe.tar.gz","nulldisk",sha)
root=os.environ["DSB_DATA"]
os.makedirs(root,exist_ok=True)
print(run.runner_info(root))
rng=random.Random(741)
args={t["id"]: t["cmd"] for t in run.for_platform()}
def cmd(setting,tree):
    if isinstance(setting,str):
        return run.fill(args[setting],tree,""),os.environ
    mode,jobs=setting
    return ["apfs-probe","scan",tree,"--json","--depth","0","--jobs",str(jobs)],dict(os.environ, APFS_EXPERIMENT=str(mode))

def measure(command,env):
    p=resource.getrusage(resource.RUSAGE_CHILDREN)
    start=time.perf_counter()
    out=subprocess.check_output(command,env=env)
    elapsed=time.perf_counter()-start
    q=resource.getrusage(resource.RUSAGE_CHILDREN)
    report=json.loads(out) if command[0] in ('apfs-probe','nulldisk') else {}
    if report:assert not report['incomplete']
    return [round(1000*t,3) for t in (elapsed,q.ru_stime-p.ru_stime,q.ru_utime-p.ru_utime,report.get("elapsedSeconds",0))],report.get("stats")

for ds,cases in [
    ('deep',[(0,3),(8,3),(32,3),'du']),
    ('tiny',[(0,5),(3,3),(3,5),(35,3),(4,3),(4,5),(16,3),'dumac','du']),
    ('wide',[(0,3),(0,5),(0,8),(3,3),(35,3),'dumac','du']),
    ('mixed',[(0,5),(0,3),(3,3),(16,3),(4,4),'dumac','du']),
    ('linux_kernel',[(0,5),(0,3),(3,3),(35,3),(16,3),(4,3),'dumac','du']),
    ('node_modules',[(0,5),(0,3),(3,3),(16,3),'dumac','du']),
]:
    tree=os.path.join(run.build_dataset(ds,root),"tree")
    ref=measure(*cmd('nulldisk',tree))[1]
    print('Reference',ds,ref)
    for rep in range(2):
        rng.shuffle(cases)
        for setting in cases:
            argv,env=cmd(setting,tree)
            subprocess.run(['bash','bench/macos_remount.sh'],check=True)
            samples=[]
            for j in range(6):
                result,stats=measure(argv,env)
                assert stats is None or stats==ref,(ds,setting,stats,ref)
                samples.append(result)
            warm=list(map(statistics.median,zip(*samples[2:])))
            print('APFS',ds,setting,rep,samples[0],warm,flush=True)
            with open("timings.jsonl","a") as out:
                print(json.dumps([ds,setting,rep,samples]),file=out)
