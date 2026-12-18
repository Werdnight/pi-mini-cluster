"""Пути HTTP API: шаблоны маршрутов для FastAPI и готовые адреса для клиентов."""


class Endpoints:
    """Единое место хранения путей всех endpoint-ов."""

    HEALTH = '/health'
    METRICS = '/metrics'
    JOBS = '/jobs'
    JOB = '/jobs/{job}'
    JOB_ATTEMPTS = '/jobs/{job}/attempts'
    JOB_PARTS = '/jobs/{job}/parts'

    @staticmethod
    def job(job: int) -> str:
        return Endpoints.JOB.format(job=job)

    @staticmethod
    def job_attempts(job: int) -> str:
        return Endpoints.JOB_ATTEMPTS.format(job=job)

    @staticmethod
    def job_parts(job: int) -> str:
        return Endpoints.JOB_PARTS.format(job=job)
