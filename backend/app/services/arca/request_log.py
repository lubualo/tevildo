"""
The audit trail of calls to ARCA (`arca_request_log`).

Secrets never reach the database: the access token and signature, the signed
login request and the ticket that answers it are replaced before saving.
"""
import re
import uuid

from sqlalchemy.orm import Session

from app.models.arca_request_log import ArcaRequestLog
from app.services.arca.transport import ArcaCall

REDACTED = "[redacted]"
# Element names as ARCA spells them. `in0` is the signed login request sent to
# WSAA, `loginCmsReturn` the ticket (token and signature inside) it answers.
_SECRET_ELEMENTS = ("Token", "Sign", "in0", "loginCmsReturn")
# The content of those elements, whatever the namespace prefix or attributes
_SECRET_CONTENT = re.compile(
    rf"(<((?:[\w.-]+:)?(?:{'|'.join(_SECRET_ELEMENTS)}))(?:\s[^>]*)?(?<!/)>).*?(</\2\s*>)",
    re.DOTALL | re.IGNORECASE,
)


def redact(body: str | None) -> str | None:
    if body is None:
        return None
    return _SECRET_CONTENT.sub(rf"\g<1>{REDACTED}\g<3>", body)


def add_call(db: Session, call: ArcaCall) -> None:
    """Add the call's row without committing, for callers whose transaction must go on."""
    db.add(
        ArcaRequestLog(
            id=str(uuid.uuid4()),
            environment=call.request.environment.value,
            service=call.request.service.value,
            operation=call.request.operation,
            url=call.request.url,
            requested_at=call.requested_at,
            duration_ms=call.duration_ms,
            outcome=call.outcome.value,
            http_status=call.http_status,
            request_body=redact(call.request.body),
            response_body=redact(call.response_body),
        )
    )


def record_calls(db: Session, calls: list[ArcaCall]) -> None:
    """Append one row per call and commit, so the trail survives whatever happens next."""
    for call in calls:
        add_call(db, call)
    db.commit()
