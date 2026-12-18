"""Summarize measured results, without hard-coding the outcome of an experiment."""

import json
import re
from statistics import median
from typing import Any

from tests.integration.demo import OUT


def load(name: str) -> Any:
    return json.loads((OUT / name).read_text(encoding='utf-8-sig'))


def main() -> None:
    trial: dict[str, Any] = load('failure.json')
    job = trial['job']
    expired = [a for a in trial['attempts'] if a['outcome'] == 'expired']
    assert expired and all(p['state'] == 'done' for p in trial['parts'])
    plans = (OUT / 'plans.txt').read_text(encoding='utf-8')
    times: list[str] = re.findall(r'Execution Time: ([\d.]+) ms', plans)
    assert len(times) == 2
    output = [
        '# Протокол измерений',
        '',
        '## Испытание с отказом',
        '',
        f'Задача {job["id"]}: {job["params"]["points"]:,} точек, seed {job["params"]["seed"]}, {len(trial["parts"])} части. '
        f'Принудительно остановлен контейнер `{trial["killed"]}`. История содержит {len(trial["attempts"])} попытки, '
        f'просроченных — {len(expired)}. После повторной выдачи получено {job["result"]["hits"]:,} попаданий и π ≈ {float(job["result"]["pi"]):.8f}. '
        'Каждая часть сверена с независимым последовательным расчётом.',
        '',
        '## Сравнение при общем лимите 2 CPU',
        '',
        'Вход: 24 млн точек, seed 42, 24 части по 1 млн, запрос 1 слот. На каждом воркере 2 слота. '
        'После изменения конфигурации — один прогрев, затем три запуска. Время измерено на клиенте '
        'от POST до наблюдения `done`, поэтому включает очередь, SQL и интервал опроса клиента (150 мс). '
        'CPU-секунды и число периодов ограничения взяты из `cpu.stat` воркеров; чтение счётчиков само вносит небольшие расходы.',
        '',
        '| Воркеры × CPU | Три запуска, с | Медиана, с | Ускорение к одному | CPU-с, медиана | Периоды ограничения, медиана |',
        '|---|---|---:|---:|---:|---:|',
    ]
    bench: list[dict[str, Any]] = load('benchmark.json')
    for r in bench:
        n = r['workers']
        scores = ', '.join(f'{v:.2f}' for v in r['times'])
        output.append(
            f'| {n} × {2 / n:g} | {scores} | {r["median"]:.2f} | {bench[0]["median"] / r["median"]:.2f}× | '
            f'{median(c["cpu_seconds"] for c in r["cgroup"]):.2f} | {median(c["throttled_periods"] for c in r["cgroup"]):g} |'
        )
    output += [
        '',
        '![Медиана времени расчёта](benchmark.svg)',
        '',
        f'Во всех конфигурациях получено {bench[0]["hits"]:,} попаданий. Минимальная медиана у конфигурации с числом воркеров {min(bench, key=lambda r: r["median"])["workers"]}. '
        'Добавление контейнеров не добавляет вычислительного бюджета: сумма реально применённых квот равна двум CPU. '
        'Счётчики ограниченных периодов показывают, вступала ли квота в действие. Даже один контейнер может использовать обе CPU благодаря двум дочерним процессам. '
        'Три повтора на одном стенде позволяют сравнить конфигурации этого опыта, но не отделяют стоимость обращений к БД от планирования процессов.',
        '',
        '## План выдачи задачи',
        '',
        '100 000 синтетических задач и 100 000 частей, из них 100 готовы к выдаче. После `ANALYZE` исполнялся рабочий запрос с двумя доступными слотами и `FOR UPDATE SKIP LOCKED`; '
        'индекс готовых частей имелся в обоих вариантах. Между выполнениями добавлен только частичный индекс `ready_jobs(rank_key,id)` на незавершённых задачах.',
        '',
        f'Фактическое время одного выполнения: {times[0]} мс до добавления индекса, {times[1]} мс после. '
        'Сопоставляйте узлы плана и число буферов: время одного запроса зависит также от прогрева кеша.',
        '',
        '[Полный EXPLAIN (ANALYZE, BUFFERS)](plans.txt) · [Сырые измерения и лимиты Docker](benchmark.json)',
    ]
    (OUT / 'results.md').write_text('\n'.join(output) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
