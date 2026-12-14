import subprocess, sys, time, resource
# usage: run.py label reps cmd...
label=sys.argv[1]; reps=int(sys.argv[2]); cmd=sys.argv[3:]
best=None; out=""
for _ in range(reps):
    t=time.perf_counter()
    p=subprocess.run(cmd,capture_output=True,text=True,timeout=300)
    dt=time.perf_counter()-t
    best=dt if best is None else min(best,dt)
    out=(p.stdout.strip().splitlines() or [""])[-1][:60]
rss=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
print(f"{label}\t{best*1000:.0f} ms\tmaxrss {rss//1024} MB\trc={p.returncode}\tout={out}")
