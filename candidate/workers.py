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

import refwalk
for ds in ['tiny','wide','mixed','linux_kernel','node_modules','deep']:
    tree=os.path.join(run.build_dataset(ds,root),"tree")
    subprocess.run(['bash','bench/macos_remount.sh'],check=True)
    ref=measure(*cmd('nulldisk',tree))[1]
    truth=refwalk.walk(tree,manifest=True)
    assert truth['alloc_du']==ref['bytesScanned']
    print('Reference',ds,ref,flush=True)
    cases=['nulldisk','du']
    if ds!='deep':
        cases.extend(['dumac',1,2,3,4,6,8,(3,1),(3,2),(3,3),(3,4),(3,5),(3,8),(4,5),(16,3)])
    else:
        cases.extend([(3,1),(4,1),(8,1)])
    for rep in range(9):
        rng.shuffle(cases)
        for setting in cases:
            if type(setting)==int:
                argv,env=cmd('nulldisk',tree)
                argv += ['--jobs',str(setting)]
            else:
                argv,env=cmd(setting,tree)
            result,stats=measure(argv,env)
            assert stats is None or stats==ref,(ds,setting,stats,ref)
            with open('timings.jsonl','a') as out:
                print(json.dumps([ds,setting,rep,result]),file=out)
    assert refwalk.walk(tree,manifest=True)==truth
