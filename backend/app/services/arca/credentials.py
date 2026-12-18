"""
The certificate and private key Tevildo identifies itself with to ARCA.

They arrive as environment variables (ARCA_CUIT, ARCA_CERT_B64, ARCA_KEY_B64)
and are checked together here, so a wrong paste is reported as what it is
instead of as a login ARCA refuses. Error messages never contain the values.
"""
import base64
import binascii
import re
from dataclasses import dataclass
from datetime import datetime

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.x509.oid import NameOID

from app.settings import Settings

_CUIT_WEIGHTS = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
_CUIT_SEPARATORS = re.compile(r"[\s-]")
# How ARCA writes the CUIT in a certificate's serialNumber: "CUIT 20123456786"
_SUBJECT_CUIT = re.compile(r"CUIT (\d{11})")


class CredentialsError(Exception):
    """The configured credentials can't be used. The message is safe to log."""


@dataclass(frozen=True)
class ArcaCredentials:
    cuit: str  # 11 digits
    certificate: x509.Certificate
    private_key: RSAPrivateKey

    @property
    def expires_at(self) -> datetime:
        """When the certificate stops working (aware, UTC)."""
        return self.certificate.not_valid_after_utc

    def __repr__(self) -> str:
        return "ArcaCredentials(...)"  # never the key, not even by accident in a log


def normalize_cuit(value: str) -> str:
    """'20-12345678-6' -> '20123456786', verifying the check digit."""
    digits = _CUIT_SEPARATORS.sub("", value)
    if not re.fullmatch(r"[0-9]{11}", digits):
        raise CredentialsError("The CUIT must have 11 digits")
    check = -sum(weight * int(digit) for weight, digit in zip(_CUIT_WEIGHTS, digits)) % 11
    if check != int(digits[-1]):
        raise CredentialsError("The CUIT is mistyped: its last digit doesn't match the others")
    return digits


def _decode(name: str, value: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise CredentialsError(f"{name} is not valid base64") from None


def load_credentials(cuit: str, cert_b64: str, key_b64: str) -> ArcaCredentials:
    """Decode the three values (base64 of PEM files) and check that they belong together."""
    cuit = normalize_cuit(cuit)
    try:
        certificate = x509.load_pem_x509_certificate(_decode("The certificate", cert_b64))
    except ValueError:
        raise CredentialsError("The certificate can't be read") from None
    try:
        private_key = serialization.load_pem_private_key(_decode("The private key", key_b64), password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise CredentialsError("The private key can't be read") from None
    if not isinstance(private_key, RSAPrivateKey):
        raise CredentialsError("The private key is not an RSA key")
    if certificate.public_key() != private_key.public_key():
        raise CredentialsError("The certificate was made for another private key")
    serials = certificate.subject.get_attributes_for_oid(NameOID.SERIAL_NUMBER)
    match = _SUBJECT_CUIT.fullmatch(str(serials[0].value).strip()) if serials else None
    if match is None or match.group(1) != cuit:
        raise CredentialsError("The certificate was made for another CUIT")
    return ArcaCredentials(cuit=cuit, certificate=certificate, private_key=private_key)


def configured_credentials(settings: Settings) -> ArcaCredentials | None:
    """The credentials in the environment variables; None when none is set."""
    values = (settings.arca_cuit, settings.arca_cert_b64, settings.arca_key_b64)
    if not any(values):
        return None
    cuit, cert_b64, key_b64 = values
    if not (cuit and cert_b64 and key_b64):
        raise CredentialsError("ARCA_CUIT, ARCA_CERT_B64 and ARCA_KEY_B64 must be set together")
    return load_credentials(cuit, cert_b64.get_secret_value(), key_b64.get_secret_value())
