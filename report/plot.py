"""Build the report charts directly from PostgreSQL and benchmark log files."""

import re
from pathlib import Path

root = Path(__file__).parent
bench = re.findall(
    r"^workers (\d+) .* median ([.\d]+)", (root / "trial.log").read_text(), re.M
)
plans = re.findall(r"Execution Time: ([.\d]+)", (root / "plans.txt").read_text())


def chart(title, rows, filename):
    height = 76 + len(rows) * 46
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 {height}" width="720" font-family="sans-serif" font-size="15" fill="#182136">',
        f'<rect width="720" height="{height}" fill="#fafaff" rx="12"/>',
        f'<text x="24" y="34" font-size="18" font-weight="bold">{title}</text>',
    ]
    for i, (label, value) in enumerate(rows):
        y = 56 + i * 46
        width = 440 * float(value) / max(float(v) for _, v in rows)
        svg.append(
            f'<text x="24" y="{y + 19}">{label}</text><rect x="158" y="{y}" width="{width}" height="28" rx="4" fill="#7250ef"/><text x="620" y="{y + 19}">{value}</text>'
        )
    (root / filename).write_text("\n".join(svg + ["</svg>"]))


chart(
    "Медиана времени до результата, с · 120 млн точек",
    [("Воркеров: " + n, v) for n, v in bench],
    "speed.svg",
)
chart(
    "Выдача работы, мс · 100 000 задач",
    list(zip(["Без queue", "С queue"], plans)),
    "index.svg",
)
