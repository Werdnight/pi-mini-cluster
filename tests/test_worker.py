"""Воркер переживает сетевые сбои: поток не должен умирать молча.

Базы и API тут нет: подменяется только перевозка (`call`), а проверяется
поведение циклов воркера — именно оно ломалось.
"""

import unittest
from typing import Any, cast

from mini_cluster import worker
from mini_cluster.endpoints import Endpoints


class FakeCall:
    """Подмена перевозки: сначала сбой, потом ответ."""

    def __init__(self, failures: tuple[Exception, ...] = (), answer: object = None, stop_after: int = 2):
        self.failures = list(failures)
        self.answer = answer
        self.stop_after = stop_after
        self.calls: list[str] = []

    def __call__(self, path, payload=None, method=None, timeout=30):
        self.calls.append(path)
        if self.failures:
            raise self.failures.pop(0)
        if len(self.calls) >= self.stop_after:
            worker.STOP.set()
        return self.answer


class WorkerTestCase(unittest.TestCase):
    def setUp(self):
        self.call = worker.call
        self.slots = worker.SLOTS
        worker.STOP.clear()

    def tearDown(self):
        worker.call = cast(Any, self.call)
        worker.SLOTS = self.slots
        worker.STOP.set()

    def use(self, fake: FakeCall) -> FakeCall:
        worker.call = cast(Any, fake)
        return fake


class ClaimSurvivesNetworkError(WorkerTestCase):
    def test_socket_timeout_does_not_kill_the_claim_loop(self):
        # urllib оборачивает в URLError только сам запрос: таймаут чтения
        # ответа и разрыв соединения поднимаются как TimeoutError и
        # RemoteDisconnected — это OSError, но не URLError.
        fake = self.use(FakeCall(failures=(TimeoutError('read timed out'),)))
        worker.claim_loop()
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(fake.calls[0], Endpoints.WORK_CLAIM)

    def test_broken_connection_does_not_kill_the_claim_loop(self):
        fake = self.use(FakeCall(failures=(ConnectionResetError('peer reset'),)))
        worker.claim_loop()
        self.assertEqual(len(fake.calls), 2)

    def test_garbled_answer_does_not_kill_the_claim_loop(self):
        fake = self.use(FakeCall(failures=(ValueError('not a json'),)))
        worker.claim_loop()
        self.assertEqual(len(fake.calls), 2)


class RenewSurvivesEmptyAnswer(WorkerTestCase):
    def test_empty_answer_is_not_a_crash(self):
        # Ответ без тела (204) — это None, а не словарь.
        fake = self.use(FakeCall(answer=None))
        worker.renew()
        self.assertEqual(fake.calls, [Endpoints.WORK_RENEW])


class GuardRestartsTheLoop(WorkerTestCase):
    def test_unexpected_error_restarts_the_loop(self):
        runs: list[int] = []

        def target() -> None:
            runs.append(1)
            if len(runs) == 1:
                raise RuntimeError('unexpected')
            worker.STOP.set()

        worker.guarded(target)
        self.assertEqual(len(runs), 2)


class ServerCapacityWins(WorkerTestCase):
    def test_worker_takes_the_capacity_the_server_allowed(self):
        worker.SLOTS = 8
        self.use(FakeCall(answer={'worker': 'w', 'capacity': 3}, stop_after=1))
        worker.register()
        self.assertEqual(worker.SLOTS, 3)


if __name__ == '__main__':
    unittest.main()
