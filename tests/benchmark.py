import os
import statistics
import time
from demo import OUT, cmd, save, submit, wait


def benchmark():
    result=[]
    try:
        for workers in (1,2,4):
            env=dict(os.environ, WORKER_CPUS=str(2/workers),WORKER_SLOTS='2')
            cmd('docker','compose','up','-d','--no-deps','--scale',f'worker={workers}','--wait','worker',env=env)
            ids=cmd('docker','compose','ps','-q','worker').splitlines()
            limits=[cmd('docker','inspect','-f','{{.HostConfig.NanoCpus}} {{.HostConfig.Memory}}',i) for i in ids]
            assert len(ids)==workers and sum(int(s.split()[0]) for s in limits)==2_000_000_000
            runs=[]
            cpu=[]
            def counters():
                values=[cmd('docker','exec',i,'cat','/sys/fs/cgroup/cpu.stat') for i in ids]
                stats=[dict(line.split() for line in v.splitlines()) for v in values]
                return [sum(int(s[k]) for s in stats) for k in ('usage_usec','nr_throttled')]
            for rep in range(4):
                initial=counters()
                start=time.perf_counter()
                job=submit(24_000_000,1_000_000)
                row=wait(job,'done')
                seconds=time.perf_counter()-start
                if rep:
                    runs.append(seconds)
                    final=counters()
                    cpu.append(dict(cpu_seconds=(final[0]-initial[0])/1e6, throttled_periods=final[1]-initial[1]))
                print(workers,rep,seconds,row['hits'],flush=True)
            result.append(dict(workers=workers,limits=limits,times=runs,cgroup=cpu,median=statistics.median(runs),hits=row['hits']))
            save('benchmark.json',result)
    finally:
        cmd('docker','compose','up','-d','--no-deps','--scale','worker=3','worker')
    assert len({r['hits'] for r in result})==1
    bars=[]
    for i,r in enumerate(result):
        y=40+50*i
        w=300*r['median']/max(k['median'] for k in result)
        bars.append(f'<text x="8" y="{y+16}">{r["workers"]}</text><rect x="55" y="{y}" width="{w:.1f}" height="20" fill="#28648a"/><text x="{65+w:.1f}" y="{y+16}">{r["median"]:.2f} с</text>')
    (OUT/'benchmark.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg" width="460" height="190"><rect width="100%" height="100%" fill="white"/><text x="8" y="21">Воркеры · медиана времени задачи при 2 CPU</text>'+''.join(bars)+'</svg>',encoding='utf-8')


if __name__=='__main__':
    benchmark()
