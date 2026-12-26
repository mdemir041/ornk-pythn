"""Domain exception hierarchy for PulseWatch."""


class PulseWatchError(Exception):
    """Base exception for all PulseWatch domain and application errors."""


class ConfigError(PulseWatchError):
    """Raised when configuration loading or validation fails."""


class FetchError(PulseWatchError):
    """Raised when fetching a remote resource fails after retries."""

    def __init__(self, message: str, *, url: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.url = url
        self.status_code = status_code


class ExtractionError(PulseWatchError):
    """Raised when extracting content or parsing values from a response fails."""


class RepositoryError(PulseWatchError):
    """Raised when persisting or reading monitoring data fails."""


class NotificationError(PulseWatchError):
    """Raised when dispatching an alert notification fails."""
