"""Continuous per-target async scheduler with graceful interruptible shutdown."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Sequence

from pulsewatch.application.runner import MonitorRunner
from pulsewatch.domain.models import EvaluationOutcome, MonitorTarget

logger = logging.getLogger(__name__)


class AsyncScheduler:
    """Schedules independent per-target monitoring loops without overlap."""

    def __init__(
        self,
        runner: MonitorRunner,
        *,
        on_outcome: Callable[[EvaluationOutcome], None] | None = None,
    ) -> None:
        self._runner = runner
        self._on_outcome = on_outcome

    async def run(
        self,
        targets: Sequence[MonitorTarget],
        *,
        stop_event: asyncio.Event | None = None,
        max_cycles_per_target: int | None = None,
    ) -> None:
        """Run all targets on their individual intervals until stopped or cycle limit reached."""
        if not targets:
            logger.warning("Scheduler started with no enabled targets.")
            return

        effective_stop = stop_event or asyncio.Event()
        tasks = [
            asyncio.create_task(
                self._target_loop(
                    target,
                    stop_event=effective_stop,
                    max_cycles=max_cycles_per_target,
                ),
                name=f"pulsewatch-{target.id}",
            )
            for target in targets
        ]

        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            effective_stop.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    async def _target_loop(
        self,
        target: MonitorTarget,
        *,
        stop_event: asyncio.Event,
        max_cycles: int | None,
    ) -> None:
        cycle = 0
        while not stop_event.is_set():
            started = time.monotonic()
            try:
                outcome = await self._runner.check_one(target)
                if self._on_outcome is not None:
                    self._on_outcome(outcome)
            except Exception:
                logger.exception("Unhandled error during scheduled check for '%s'", target.id)

            cycle += 1
            if max_cycles is not None and cycle >= max_cycles:
                break

            elapsed = time.monotonic() - started
            sleep_seconds = max(0.0, float(target.interval_seconds) - elapsed)
            if await self._wait_interruptibly(stop_event, sleep_seconds):
                break

    @staticmethod
    async def _wait_interruptibly(stop_event: asyncio.Event, wait_seconds: float) -> bool:
        if wait_seconds <= 0.0:
            return stop_event.is_set()
        try:
            async with asyncio.timeout(wait_seconds):
                await stop_event.wait()
        except TimeoutError:
            return False
        else:
            return True
