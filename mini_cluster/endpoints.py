"""Пути HTTP API: шаблоны маршрутов для FastAPI и готовые адреса для клиентов."""


class Endpoints:
    """Единое место хранения путей всех endpoint-ов."""

    HEALTH = '/health'
    METRICS = '/metrics'
    JOBS = '/jobs'
    JOB = '/jobs/{job}'
    JOB_ATTEMPTS = '/jobs/{job}/attempts'
    JOB_PARTS = '/jobs/{job}/parts'

    # Токены: выпускает и отзывает их администратор по паролю.
    AUTH_TOKENS = '/auth/tokens'
    AUTH_TOKEN = '/auth/tokens/{token_id}'

    # Протокол воркера: регистрация, выдача работы, продление, завершение.
    WORK_REGISTER = '/work/register'
    WORK_CLAIM = '/work/claim'
    WORK_RENEW = '/work/renew'
    WORK_COMPLETE = '/work/complete'
    WORK_STATUS = '/work/status'

    @staticmethod
    def job(job: int) -> str:
        return Endpoints.JOB.format(job=job)

    @staticmethod
    def job_attempts(job: int) -> str:
        return Endpoints.JOB_ATTEMPTS.format(job=job)

    @staticmethod
    def job_parts(job: int) -> str:
        return Endpoints.JOB_PARTS.format(job=job)

    @staticmethod
    def auth_token(token_id: int) -> str:
        return Endpoints.AUTH_TOKEN.format(token_id=token_id)
