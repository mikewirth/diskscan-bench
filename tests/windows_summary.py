"""Non-publishing diagnostics for the staged Windows summary path."""
import os, json, statistics, random, subprocess, time, sys, tempfile
from pathlib import Path
import windows_cli as win
from windows_cli import run, install, tools
from windows_allocation import allocation

def scan(exe, tree, *args):
    return json.loads(subprocess.check_output([exe, "scan", tree, "--json", *args]))

def parity(exe, tree):
    baseline=scan(exe,tree,"--depth","1","--top","1")
    for workers in [1,4,8]:
        actual=scan(exe,tree,"--depth","0","--jobs",str(workers))
        print("PARITY",tree.name,workers,actual["stats"],baseline["stats"],flush=True)
        assert not actual['incomplete'] and actual['stats']==baseline['stats']
        assert actual["tree"]["size"]==baseline["tree"]["size"]

def checks(exe, work):
    tree=work/"fixtures"
    tree.mkdir()
    d=tree/"empty"
    d.mkdir()
    parity(exe,tree)
    for i in range(1200):
        (tree/f"resident-{i}").write_bytes(b"n"*(i%737))
    path=tree/"source"
    path.write_bytes(b"S"*16384)
    os.link(path,d/"alias")
    parity(exe,tree)
    path.write_bytes(b"z"*179305)
    parity(exe,tree)
    (d/"alias").write_bytes(b"q"*4213)
    parity(exe,tree)
    for leaf in [path,d/"alias"]:
        leaf.write_bytes(b"q"*71393)
        parity(exe,d)
        parity(exe,tree)
        leaf.write_bytes(b"")
        parity(exe,d)
        parity(exe,tree)
    sub=tree/"below"
    sub.mkdir()
    subprocess.run(["cmd","/c","mklink","/J",sub/"junction",tree],check=True)
    try: parity(exe,tree)
    finally: (sub/"junction").rmdir()
    long=tree
    for _ in range(40):
        long=long/"path-1234"
        long.mkdir()
    (long/"deep").write_bytes(os.urandom(99))
    parity(exe,tree)
    for depth in [1,2,3,7]:
        stats=[]
        for detail in ['0','1']:
            p=subprocess.run([exe,'scan',tree,'--json','--max-depth',str(depth),'--depth',detail,'--top','1'],capture_output=True)
            assert p.returncode==3,(p.stderr,p.stdout[:150])
            report=json.loads(p.stdout)
            assert report["incomplete"]
            stats.append(report["stats"])
        assert stats[0]==stats[1],(depth,stats)
    print("DEEP AND LIMITS PASS")
    denied=tree/"denied"
    denied.mkdir()
    (denied/"below").write_bytes(b"test")
    user=subprocess.check_output(["whoami"],text=True).strip()
    subprocess.run(["icacls",str(denied),"/deny",user+":(RD)"],check=True)
    try:
        replies=[]
        for depth in ["0","1"]:
            p=subprocess.run([exe,'scan',tree,'--json','--depth',depth,'--top','1'],capture_output=True)
            out=json.loads(p.stdout)
            replies.append((p.returncode,out["incomplete"],out["stats"]))
        print("DENIED",replies,flush=True)
        assert replies[0]==replies[1] and replies[0][2]["unreadableItems"]>0
    finally:
        subprocess.run(["icacls",str(denied),"/remove:d",user],check=True)
    stress=work/"queue"
    stress.mkdir()
    for i in range(11000):
        (stress/(str(i)+"-x"*74)).mkdir()
    parity(exe,stress)
    print("QUEUE PASS")

def profile(exe,work):
    install.place('dua', install.T['dua'][('windows','x86_64')])
    dua=Path(install.BIN)/'dua.exe'
    root=work/'data'
    root.mkdir()
    commands={t["id"]: t["cmd"] for t in tools.for_platform()}
    rng=random.Random(9217)
    for ds in ["deep","mixed","wide","tiny","node_modules"]:
        folder=Path(run.build_dataset(ds,str(root)))/"tree"
        baseline=scan(exe,folder,"--depth","1","--top","1")
        print('BASELINE',ds,baseline['stats'],flush=True)
        ref=run.refwalk.walk(folder)
        size=run.resources.allocated(folder)+ref['logical_with_dirs_dedup']-ref['logical_dedup']
        cases=['dua','auto','1','4']
        results={k:[] for k in cases}
        for rep in range(6):
            rng.shuffle(cases)
            for k in cases:
                kind='dua' if k=='dua' else 'nulldisk'
                cmd=run.fill(commands[kind],str(folder),'')
                cmd[0]=str(dua if k=='dua' else exe)
                if k.isdigit():cmd+=['--jobs',k]
                start=time.perf_counter()
                reply=subprocess.check_output(cmd)
                ms=(time.perf_counter()-start)*1000
                if k!='dua':
                    r=json.loads(reply)
                    assert not r["incomplete"] and r["stats"]==baseline["stats"] and r['tree']['size']==size,(ds,k,r["stats"],size)
                if rep:results[k].append(round(ms,3))
        print('PROFILE',ds,{k:round(statistics.median(v),3) for k,v in results.items()},results,flush=True)

if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        root=Path(work)
        exe=win.download(root,os.environ["CLI_VERSION"],os.environ["CLI_CANDIDATE"])
        try:checks(exe,root)
        finally:profile(exe,root)
