import os
import statistics
import time
from dataclasses import dataclass, field
from typing import Any

from tests.integration.demo import OUT, cmd, save, submit, wait


@dataclass
class Measurement:
    """Результат одной конфигурации: время задачи и счётчики cgroup."""

    workers: int
    limits: list[str]
    times: list[float]
    median: float
    hits: int
    cgroup: list[dict[str, float]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return dict(
            workers=self.workers,
            limits=self.limits,
            times=self.times,
            median=self.median,
            hits=self.hits,
            cgroup=self.cgroup,
        )


def cgroup_counters(ids: list[str]) -> tuple[int, int]:
    """Суммарные CPU-секунды и число периодов ограничения по контейнерам."""
    stats: list[dict[str, str]] = []
    for container in ids:
        values = cmd('docker', 'exec', container, 'cat', '/sys/fs/cgroup/cpu.stat')
        stats.append(dict(line.split() for line in values.splitlines()))
    return (
        sum(int(s['usage_usec']) for s in stats),
        sum(int(s['nr_throttled']) for s in stats),
    )


def benchmark() -> list[Measurement]:
    result: list[Measurement] = []
    try:
        for workers in (1, 2, 4):
            env = dict(os.environ, WORKER_CPUS=str(2 / workers), WORKER_SLOTS='2')
            cmd(
                'docker',
                'compose',
                'up',
                '-d',
                '--no-deps',
                '--scale',
                f'worker={workers}',
                '--wait',
                'worker',
                env=env,
            )
            ids = cmd('docker', 'compose', 'ps', '-q', 'worker').splitlines()
            limits = [cmd('docker', 'inspect', '-f', '{{.HostConfig.NanoCpus}} {{.HostConfig.Memory}}', i) for i in ids]
            assert len(ids) == workers and sum(int(s.split()[0]) for s in limits) == 2_000_000_000
            runs: list[float] = []
            cpu: list[dict[str, float]] = []
            hits = 0
            for rep in range(4):
                initial = cgroup_counters(ids)
                start = time.perf_counter()
                job = submit(24_000_000, 1_000_000)
                row = wait(job, 'done')
                seconds = time.perf_counter() - start
                hits = row['result']['hits']
                if rep:
                    runs.append(seconds)
                    final = cgroup_counters(ids)
                    cpu.append(
                        dict(
                            cpu_seconds=(final[0] - initial[0]) / 1e6,
                            throttled_periods=final[1] - initial[1],
                        )
                    )
                print(workers, rep, seconds, hits, flush=True)
            result.append(
                Measurement(
                    workers=workers,
                    limits=limits,
                    times=runs,
                    median=statistics.median(runs),
                    hits=hits,
                    cgroup=cpu,
                )
            )
            save('benchmark.json', [m.as_dict() for m in result])
    finally:
        cmd('docker', 'compose', 'up', '-d', '--no-deps', '--scale', 'worker=3', 'worker')
    assert len({m.hits for m in result}) == 1
    write_chart(result)
    return result


def write_chart(result: list[Measurement]) -> None:
    longest = max(m.median for m in result)
    bars = []
    for i, m in enumerate(result):
        y = 40 + 50 * i
        w = 300 * m.median / longest
        bars.append(
            f'<text x="8" y="{y + 16}">{m.workers}</text>'
            f'<rect x="55" y="{y}" width="{w:.1f}" height="20" fill="#28648a"/>'
            f'<text x="{65 + w:.1f}" y="{y + 16}">{m.median:.2f} с</text>'
        )
    (OUT / 'benchmark.svg').write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="460" height="190">'
        '<rect width="100%" height="100%" fill="white"/>'
        '<text x="8" y="21">Воркеры · медиана времени задачи при 2 CPU</text>' + ''.join(bars) + '</svg>',
        encoding='utf-8',
    )


if __name__ == '__main__':
    benchmark()
