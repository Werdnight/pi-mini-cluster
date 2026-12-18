import json
import math
from typing import Any, cast

from mini_cluster import config

DETAIL_LIMIT = 4000


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
        allow_nan=False,
    )


def json_size(value: object) -> int:
    return len(canonical_json(value).encode('utf-8'))


def _check_float(value: float) -> None:
    if not math.isfinite(value) or (value == 0.0 and math.copysign(1.0, value) < 0):
        raise ValueError('non-finite or negative zero float is not allowed')
    rendered = json.dumps(value, allow_nan=False)
    if 'e' in rendered.lower():
        raise ValueError('float in exponential notation is not allowed; use int or string')


def _validate_value(value: object, depth: int, max_depth: int) -> None:
    if depth > max_depth:
        raise ValueError(f'JSON nesting is deeper than {max_depth}')
    if value is None or isinstance(value, (bool, int)):
        return
    if isinstance(value, str):
        if '\x00' in value:
            raise ValueError('NUL character is not allowed in JSON strings')
        return
    if isinstance(value, float):
        _check_float(value)
        return
    if isinstance(value, list):
        for item in value:
            _validate_value(item, depth + 1, max_depth)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError('JSON object keys must be strings')
            if '\x00' in key:
                raise ValueError('NUL character is not allowed in JSON keys')
            _validate_value(item, depth + 1, max_depth)
        return
    raise ValueError(f'unsupported JSON value: {type(value).__name__}')


def validate_json_object(
    value: object,
    max_bytes: int,
    *,
    max_depth: int = config.MAX_JSON_DEPTH,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError('expected JSON object')
    _validate_value(value, 1, max_depth)
    try:
        size = json_size(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'invalid JSON object: {exc}') from exc
    if size > max_bytes:
        raise ValueError(f'JSON object is {size} bytes; limit {max_bytes}')
    return cast(dict[str, Any], value)


def parse_request_json(raw: bytes) -> object:
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError('invalid UTF-8 body') from exc

    def reject_constant(token: str) -> object:
        raise ValueError(f'invalid JSON constant: {token}')

    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'duplicate JSON key: {key}')
            result[key] = value
        return result

    return json.loads(text, parse_constant=reject_constant, object_pairs_hook=no_duplicates)


def _option_int(data: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    if name not in data:
        return default
    value = data[name]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f'{name}: expected integer {low}..{high}')
    return value


def parse_job_request(data: object, capacity: int) -> tuple[str, dict[str, Any], int, int]:
    if not isinstance(data, dict):
        raise ValueError('Expected JSON object')
    raw = cast(dict[str, Any], data)
    unknown = raw.keys() - {'task', 'params', 'priority', 'slots'}
    if unknown:
        raise ValueError(f'Unknown fields: {", ".join(sorted(str(k) for k in unknown))}')
    task = raw.get('task')
    if not isinstance(task, str):
        raise ValueError('task: expected task key string')
    params = raw.get('params')
    if not isinstance(params, dict):
        raise ValueError('params: expected JSON object')
    priority = _option_int(raw, 'priority', 0, 0, 9)
    slots = _option_int(raw, 'slots', 1, 1, capacity)
    return task, cast(dict[str, Any], params), priority, slots


def truncate_detail(text: str | None, limit: int = DETAIL_LIMIT) -> str | None:
    if text is None:
        return None
    return text[:limit]
