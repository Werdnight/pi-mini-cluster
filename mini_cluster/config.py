import os
import tempfile
from pathlib import Path


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f'{name}: expected integer') from exc


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f'{name}: expected number') from exc


MAX_PARTS = _int_env('MAX_PARTS', 10_000)
MAX_REQUEST_BYTES = _int_env('MAX_REQUEST_BYTES', 128 * 1024)
MAX_PARAMS_BYTES = _int_env('MAX_PARAMS_BYTES', 64 * 1024)
MAX_PAYLOAD_BYTES = _int_env('MAX_PAYLOAD_BYTES', 64 * 1024)
MAX_TOTAL_PAYLOAD_BYTES = _int_env('MAX_TOTAL_PAYLOAD_BYTES', 2 * 1024 * 1024)
MAX_JSON_DEPTH = _int_env('MAX_JSON_DEPTH', 32)
MAX_PART_RESULT_BYTES = _int_env('MAX_PART_RESULT_BYTES', 64 * 1024)
MAX_TOTAL_RESULT_BYTES = _int_env('MAX_TOTAL_RESULT_BYTES', 2 * 1024 * 1024)
MAX_FINALIZE_INPUT_BYTES = _int_env('MAX_FINALIZE_INPUT_BYTES', 6 * 1024 * 1024)
MAX_FINAL_RESULT_BYTES = _int_env('MAX_FINAL_RESULT_BYTES', 1024 * 1024)
FINALIZE_BATCH_ROWS = _int_env('FINALIZE_BATCH_ROWS', 50)
FINALIZE_ITEM_OVERHEAD = _int_env('FINALIZE_ITEM_OVERHEAD', 64)
LEASE_RENEW_INTERVAL = _float_env('LEASE_RENEW_INTERVAL', 1.0)
WORKER_HEARTBEAT_SECONDS = _int_env('WORKER_HEARTBEAT_SECONDS', 5)
WORKER_ALIVE_SECONDS = _int_env('WORKER_ALIVE_SECONDS', 30)
WORK_DIR = Path(os.getenv('WORK_DIR', str(Path(tempfile.gettempdir()) / 'mini-cluster')))
ORPHAN_TMP_MIN_AGE = _int_env('ORPHAN_TMP_MIN_AGE', 3600)

_REQUIRED_FINALIZE_BYTES = (
    MAX_TOTAL_PAYLOAD_BYTES + MAX_TOTAL_RESULT_BYTES + MAX_PARAMS_BYTES + MAX_PARTS * FINALIZE_ITEM_OVERHEAD
)
if MAX_FINALIZE_INPUT_BYTES < _REQUIRED_FINALIZE_BYTES:
    raise ValueError(
        'MAX_FINALIZE_INPUT_BYTES must be at least '
        'MAX_TOTAL_PAYLOAD_BYTES + MAX_TOTAL_RESULT_BYTES + MAX_PARAMS_BYTES + '
        'MAX_PARTS * FINALIZE_ITEM_OVERHEAD'
    )
