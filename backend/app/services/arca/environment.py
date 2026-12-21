"""
Which ARCA environment Tevildo works against, and the guard that keeps
invoices out of production until Phase 9.

Reads (last numbers, parameters) use ACTIVE_ENVIRONMENT. Anything that asks ARCA
to authorize an invoice calls refuse_production() first, at every layer: the
issuance service and the request senders in wsfe.py and wsfex.py.
"""
from app.services.arca.errors import ArcaError
from app.services.arca.transport import Environment

# Phases 7 and 8 work against ARCA's test environment only; production is Phase 9
ACTIVE_ENVIRONMENT = Environment.HOMOLOGACION


class ProductionRefused(ArcaError):
    """Issuing in ARCA's production environment isn't enabled."""

    def __init__(self) -> None:
        super().__init__("Issuing invoices in ARCA's production environment is not enabled")


def refuse_production(environment: Environment) -> None:
    if environment is not Environment.HOMOLOGACION:
        raise ProductionRefused()
