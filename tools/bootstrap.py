"""Холодный старт стенда одной командой.

Скрипту нужны только Docker и Python: он сам создаёт `.env`, поднимает
базу и API, выпускает токены и поднимает весь стенд. Ничего спрашивать
не надо — пароли генерируются, токены выпускаются и пишутся в `.env`.
"""

import json
import os
import secrets
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / '.env'
EXAMPLE = ROOT / '.env.example'

# Compose берёт переменные окружения раньше, чем `.env`, поэтому значения,
# которыми управляет скрипт, передаются в окружение явно. Иначе только что
# выпущенный токен не доедет до контейнеров: в окружении останется старый.
MANAGED = ('POSTGRES_PASSWORD', 'ADMIN_PASSWORD', 'WORKER_TOKEN', 'CLIENT_TOKEN')


def load_env_file() -> dict:
    """Разбор `.env` в словарь; строки с `#` и без `=` пропускаются."""
    values = {}
    if ENV.exists():
        for line in ENV.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip()
    return values


def set_env_value(text, key, value) -> str:
    """Заменить строку `KEY=...` в тексте `.env` или дописать в конец.

    Остальные строки и комментарии сохраняются как есть.
    """
    lines = []
    replaced = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith('#') and '=' in stripped and stripped.split('=', 1)[0].strip() == key:
            lines.append(f'{key}={value}')
            replaced = True
        else:
            lines.append(line)
    if not replaced:
        lines.append(f'{key}={value}')
    return '\n'.join(lines) + '\n'


def write_env(key, value):
    """Записать значение в `.env`, сохранив остальное содержимое."""
    text = ENV.read_text(encoding='utf-8') if ENV.exists() else ''
    ENV.write_text(set_env_value(text, key, value), encoding='utf-8')


def ensure_env() -> dict:
    """`.env` существует, пароли в нём есть."""
    if not ENV.exists():
        ENV.write_text(EXAMPLE.read_text(encoding='utf-8'), encoding='utf-8')
    values = load_env_file()
    for key in ('POSTGRES_PASSWORD', 'ADMIN_PASSWORD'):
        if not values.get(key):
            secret = secrets.token_urlsafe(24)
            write_env(key, secret)
            values[key] = secret
    return values


def compose(*args: str, values: dict | None = None) -> None:
    """Запустить docker compose из каталога проекта.

    Значения из `.env` передаются в окружение явно: у Compose переменная
    окружения важнее `.env`, а скрипт только что записал в `.env` новый
    токен или пароль.
    """
    env = dict(os.environ)
    for key, value in (values if values is not None else load_env_file()).items():
        if key in MANAGED and value:
            env[key] = value
    subprocess.run(['docker', 'compose', *args], check=True, cwd=ROOT, env=env)


def api_base(values) -> str:
    return f'http://127.0.0.1:{values.get("API_PORT") or "18763"}'


def issue(base, admin, name, role) -> str:
    """Выпустить токен и вернуть его секрет."""
    request = urllib.request.Request(
        base + '/auth/tokens',
        json.dumps({'name': name, 'role': role}).encode(),
        method='POST',
        headers={'X-Admin-Password': admin, 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)['token']
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', 'replace')
        raise SystemExit(f'токен {name} не выпущен: HTTP {exc.code} {detail}') from exc


def probe(base, token, kind) -> bool:
    """Проверить токен: рабочий — через статус воркера, клиентский — через метрики."""
    if kind == 'worker':
        request = urllib.request.Request(
            base + '/work/status?worker=bootstrap-probe', headers={'Authorization': f'Bearer {token}'}
        )
    else:
        request = urllib.request.Request(base + '/metrics', headers={'Authorization': f'Bearer {token}'})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200
    except (urllib.error.HTTPError, urllib.error.URLError):
        return False


def ensure_tokens(values) -> None:
    """Токены в `.env` должны быть и должны работать."""
    base = api_base(values)
    admin = values['ADMIN_PASSWORD']
    for key, name, role, kind in (
        ('WORKER_TOKEN', 'local-worker', 'worker', 'worker'),
        ('CLIENT_TOKEN', 'local-client', 'client', 'client'),
    ):
        token = values.get(key, '')
        if token and probe(base, token, kind):
            continue
        token = issue(base, admin, name, role)
        write_env(key, token)
        values[key] = token
        print(f'выпущен {key}: имя {name}, роль {role}')


def up() -> None:
    """Полный холодный старт: `.env`, база и API, токены, весь стенд."""
    values = ensure_env()
    compose('up', '-d', '--wait', 'db', 'api', values=values)
    ensure_tokens(values)
    compose('up', '-d', '--build', '--wait', values=values)
    values = load_env_file()
    print(f'API: {api_base(values)}')
    print('токены записаны в .env: WORKER_TOKEN и CLIENT_TOKEN')


def token(name: str, role: str) -> None:
    """Выпустить токен по имени и напечатать его секрет."""
    values = ensure_env()
    compose('up', '-d', '--wait', 'db', 'api', values=values)
    print(issue(api_base(values), values['ADMIN_PASSWORD'], name, role))


def ca() -> None:
    """Вытащить корневой CA Caddy в файл: его положить на удалённую машину."""
    compose('-f', 'compose.yaml', '-f', 'compose.edge.yaml', 'up', '-d', '--wait', 'caddy')
    raw = subprocess.run(
        [
            'docker',
            'compose',
            '-f',
            'compose.yaml',
            '-f',
            'compose.edge.yaml',
            'exec',
            '-T',
            'caddy',
            'cat',
            '/data/caddy/pki/authorities/local/root.crt',
        ],
        check=True,
        cwd=ROOT,
        capture_output=True,
    ).stdout
    target = ROOT / 'caddy-root.crt'
    target.write_bytes(raw)
    print(f'корневой CA сохранён: {target}')
    print(f'положите его на удалённую машину и задайте WORKER_CA={target}')


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else 'up'
    if command == 'up':
        up()
    elif command == 'ca':
        ca()
    elif command == 'token':
        if len(sys.argv) < 3:
            raise SystemExit('нужно имя токена: `just token <имя> [роль]`')
        name = sys.argv[2]
        role = sys.argv[3] if len(sys.argv) > 3 else 'worker'
        token(name, role)
    else:
        raise SystemExit('неизвестная команда: `up`, `ca` или `token <имя> [роль]`')


if __name__ == '__main__':
    main()
