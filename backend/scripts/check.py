import sys
import time
from pathlib import Path

from core import cfg

sys.exit(not any(time.time() - p.stat().st_mtime < cfg.lease for p in Path("/tmp").glob("beat-*")))
