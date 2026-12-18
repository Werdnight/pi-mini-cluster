from pathlib import Path
import time, sys
from core import cfg

sys.exit(
    not any(
        time.time() - p.stat().st_mtime < cfg.lease for p in Path("/tmp").glob("beat-*")
    )
)
