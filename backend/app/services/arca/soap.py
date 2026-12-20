"""
SOAP calls to ARCA: zeep writes the request and reads the answer, following
ARCA's service descriptions (wsdl/); ArcaTransport does the sending.

The descriptions are kept in the repository, so a call never depends on
downloading them first. They come from homologación; production has the same
operations, and the address always comes from ENDPOINTS, not from them.
"""
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from lxml import etree
from zeep import Client
from zeep.exceptions import Fault

from app.services.arca.errors import ArcaRejected, ArcaUnavailable, ArcaUnexpectedAnswer
from app.services.arca.transport import (
    ENDPOINTS,
    READ_TIMEOUT_SECONDS,
    ArcaCall,
    ArcaRequest,
    ArcaTransport,
    Environment,
    Outcome,
    Service,
)

WSDL_DIR = Path(__file__).resolve().parent / "wsdl"
_HTTP_OK = 200

# Receives every finished call, whatever its outcome, to be logged
CallLog = Callable[[ArcaCall], None]


@lru_cache(maxsize=None)
def _client(service: Service) -> Client:
    return Client(str(WSDL_DIR / f"{service.value}.wsdl"))


def _fault_code(fault: Fault) -> str | None:
    """'ns1:coe.notAuthorized' -> 'coe.notAuthorized'."""
    return fault.code.rsplit(":", 1)[-1].strip() if fault.code else None


def call_operation(
    transport: ArcaTransport,
    environment: Environment,
    service: Service,
    operation: str,
    log: CallLog,
    *,
    read_timeout: int = READ_TIMEOUT_SECONDS,
    **arguments: Any,
) -> Any:
    """
    Call one operation and return its result.

    Raises ArcaUnavailable, ArcaUnexpectedAnswer, or ArcaRejected for a SOAP
    fault. Errors that ARCA reports inside a normal answer are up to the caller.
    """
    client = _client(service)
    binding = client.service._binding  # noqa: SLF001  (zeep has no public way to read an answer it didn't send for)
    envelope = client.create_message(client.service, operation, **arguments)
    call = transport.send(ArcaRequest(
        environment, service, operation, "POST", ENDPOINTS[environment, service],
        body=etree.tostring(envelope, xml_declaration=True, encoding="utf-8").decode("utf-8"),
        soap_action=binding.get(operation).soapaction,
        read_timeout=read_timeout,
    ))
    log(call)
    if not call.response_body:
        raise ArcaUnavailable(call.outcome) if call.outcome is not Outcome.ANSWERED else ArcaUnexpectedAnswer(operation)
    answer = SimpleNamespace(
        status_code=_HTTP_OK if call.outcome is Outcome.ANSWERED else call.http_status,
        content=call.response_body.encode("utf-8"), headers={}, encoding="utf-8",
    )
    # `from None`: zeep's errors quote the answer, which may hold an access ticket
    try:
        result = binding.process_reply(client, binding.get(operation), answer)
    except Fault as fault:
        code = _fault_code(fault)
        if code is None:  # an error page, not a SOAP answer
            raise ArcaUnavailable(call.outcome) from None
        raise ArcaRejected(code, (fault.message or "").strip()) from None
    except Exception:  # zeep raises anything from its own errors to IndexError on a malformed answer
        if call.outcome is not Outcome.ANSWERED:
            raise ArcaUnavailable(call.outcome) from None
        raise ArcaUnexpectedAnswer(operation) from None
    if result is None:
        raise ArcaUnexpectedAnswer(operation)
    return result
