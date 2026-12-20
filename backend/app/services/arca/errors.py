"""
Why a question to ARCA has no answer.

Three cases, because each needs a different reaction: ARCA couldn't be
reached, it answered something unintelligible, or it refused. Nothing here is
retried automatically: after a refusal, WSAA in particular wants a wait.
"""
from app.services.arca.transport import Outcome


class ArcaError(Exception):
    """Base of every failed question to ARCA."""


class ArcaUnavailable(ArcaError):
    """No usable answer got here: timeout, TLS, connection or a bare HTTP error."""

    def __init__(self, outcome: Outcome) -> None:
        super().__init__(f"ARCA unavailable: {outcome.value}")
        self.outcome = outcome


class ArcaUnexpectedAnswer(ArcaError):
    """ARCA answered, but not with what its service description promises."""


class ArcaRejected(ArcaError):
    """ARCA understood the request and refused it."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"ARCA rejected the request: {code} {message}")
        self.code = code
        self.message = message  # ARCA's own words, in Spanish
