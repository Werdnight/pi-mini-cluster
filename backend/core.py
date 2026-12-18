import logging
from typing import Protocol, Any
import json
import asyncpg
import numpy as np
from pydantic import BaseModel, Field, ConfigDict
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = ""
    cpu_slots: int = Field(4, ge=1, le=32)
    lease: int = Field(12, ge=3)
    max_tries: int = Field(3, ge=1)
    workers: int = Field(3, ge=1)
    poll: float = Field(0.25, gt=0)


cfg = Settings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("cluster")


async def codecs(c):
    await c.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


def pool():
    return asyncpg.create_pool(cfg.database_url, init=codecs, min_size=1, max_size=8)


Data = dict[str, Any]


class Task(Protocol):
    def split(self, params: Data, count: int) -> list[Data]: ...
    def run(self, part: Data) -> Data: ...
    def merge(self, outputs: list[Data]) -> Data: ...


class Params(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    points: int = Field(ge=1, le=100_000_000_000)
    seed: int = Field(ge=0, le=2**32 - 1)


class Pi:
    def split(self, params, count):
        p = Params.model_validate(params)
        if count > p.points:
            raise ValueError("Частей больше, чем точек")
        q, r = divmod(p.points, count)
        return [dict(points=q + int(i < r), seed=[p.seed, i]) for i in range(count)]

    def run(self, part):
        rng = np.random.Generator(np.random.PCG64(part["seed"]))
        hits = 0
        for offset in range(0, part["points"], 200000):
            x, y = rng.random((min(200000, part["points"] - offset), 2)).T
            hits += int(np.count_nonzero(x * x + y * y <= 1))
        return dict(hits=hits, points=part["points"])

    def merge(self, outputs):
        n = sum(x["points"] for x in outputs)
        h = sum(x["hits"] for x in outputs)
        return dict(pi=4 * h / n, hits=h, points=n)


TASKS: dict[str, Task] = {"pi": Pi()}
