"""Notifier port definition."""

from typing import Protocol

from pulsewatch.domain.models import AlertEvent


class Notifier(Protocol):
    """Port for dispatching alert notifications."""

    @property
    def name(self) -> str:
        """Human-readable identifier of this notifier instance."""
        ...

    async def send(self, alert: AlertEvent) -> None:
        """Deliver an alert event to the underlying notification channel."""
        ...
