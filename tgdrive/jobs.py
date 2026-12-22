"""Theo dõi các tác vụ chạy nền (tải lên / tải về) để giao diện hiển thị tiến độ."""
from __future__ import annotations

import asyncio
import itertools
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable

KEEP_FINISHED = 100


@dataclass
class Job:
    id: int
    kind: str
    name: str
    done: int = 0
    total: int = 0
    state: str = "running"  # running | done | error
    error: str | None = None
    token: str | None = None
    started: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self._tasks: set[asyncio.Task] = set()

    def start(self, kind: str, name: str, total: int,
              work: Callable[[Job], Awaitable[None]],
              describe_error: Callable[[BaseException], str] = str) -> Job:
        job = Job(next(self._ids), kind, name, total=total)
        self._jobs[job.id] = job

        async def run() -> None:
            try:
                await work(job)
                job.state = "done"
                job.done = job.total
            except Exception as e:  # noqa: BLE001
                job.state, job.error = "error", describe_error(e)
            self._trim()

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    def _trim(self) -> None:
        finished = [j for j in self._jobs.values() if j.state != "running"]
        for j in sorted(finished, key=lambda j: j.started)[:-KEEP_FINISHED]:
            del self._jobs[j.id]

    def list(self) -> list[dict[str, Any]]:
        return [j.to_dict() for j in sorted(self._jobs.values(), key=lambda j: -j.id)]

    def busy(self) -> bool:
        return any(j.state == "running" for j in self._jobs.values())

    async def wait_all(self) -> None:
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
