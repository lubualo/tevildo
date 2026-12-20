"""
Create the key and certificate Tevildo uses to log in to ARCA (see DEPLOY.md).

Usage (through make, inside the backend container):
    python -m scripts.arca_certificate request tevildolocal
    python -m scripts.arca_certificate finish tevildolocal

`request` asks for the CUIT and writes, under data/arca/ (never in Git):
    <name>.key   the private key: a secret, stays on this computer
    <name>.csr   the certificate request, pasted into ARCA's WSASS site
`finish` asks for the certificate WSASS answered with, checks that it belongs
to the key, and writes:
    <name>.crt   the certificate
    <name>.env   the ARCA_* variables for backend/.env or Vercel: a secret

Nothing is ever overwritten, and no secret is printed.
"""
import argparse
import base64
import os
import re
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.services.arca.credentials import CredentialsError, load_credentials, normalize_cuit

KEY_BITS = 2048  # what ARCA asks for
PUBLIC_EXPONENT = 65537
ORGANIZATION = "Tevildo"  # required in a request; WSASS leaves it out of the certificate
OWNER_ONLY = 0o600

_NAME = re.compile(r"[a-z0-9]{1,50}")  # WSASS accepts only letters and digits
_PEM_BEGIN = "-----BEGIN "
_PEM_END = "-----END "
_PEM_REQUEST = "-----BEGIN CERTIFICATE REQUEST-----"
_PEM_CERTIFICATE = re.compile(r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", re.DOTALL)


def default_directory() -> Path:
    return Path(os.environ.get("TEVILDO_DATA_DIR", "/app/data")) / "arca"


def _write_new(path: Path, content: bytes) -> None:
    """Create a file only its owner can read; fails if it already exists."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, OWNER_ONLY)
    with os.fdopen(descriptor, "wb") as file:
        file.write(content)


def _subject(name: str, cuit: str) -> x509.Name:
    return x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "AR"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, ORGANIZATION),
        x509.NameAttribute(NameOID.COMMON_NAME, name),
        x509.NameAttribute(NameOID.SERIAL_NUMBER, f"CUIT {cuit}"),
    ])


def create_request(directory: Path, name: str, cuit: str) -> Path:
    """Write <name>.key and <name>.csr; returns the request's path."""
    cuit = normalize_cuit(cuit)
    directory.mkdir(parents=True, exist_ok=True)
    request_path = directory / f"{name}.csr"
    key = rsa.generate_private_key(public_exponent=PUBLIC_EXPONENT, key_size=KEY_BITS)
    request = x509.CertificateSigningRequestBuilder().subject_name(_subject(name, cuit)).sign(key, hashes.SHA256())
    _write_new(directory / f"{name}.key", key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ))
    _write_new(request_path, request.public_bytes(serialization.Encoding.PEM))
    return request_path


def _parse_pasted_certificate(pasted: str) -> x509.Certificate:
    """Read a certificate copied from a web page, whatever happened to its line breaks."""
    if _PEM_REQUEST in pasted:
        raise CredentialsError(
            "That is the request (the .csr file), not the certificate: copy the text WSASS answered with"
        )
    match = _PEM_CERTIFICATE.search(pasted)
    if match is None:
        raise CredentialsError("That is not a certificate: it must go from BEGIN CERTIFICATE to END CERTIFICATE")
    try:
        return x509.load_der_x509_certificate(base64.b64decode("".join(match.group(1).split()), validate=True))
    except ValueError:
        raise CredentialsError("The certificate is incomplete or damaged: copy it again") from None


def finish(directory: Path, name: str, pasted: str) -> tuple[Path, x509.Certificate]:
    """Check the certificate against <name>.key and write <name>.crt and <name>.env."""
    certificate = _parse_pasted_certificate(pasted)
    request = x509.load_pem_x509_csr((directory / f"{name}.csr").read_bytes())
    cuit = str(request.subject.get_attributes_for_oid(NameOID.SERIAL_NUMBER)[0].value).removeprefix("CUIT ")
    certificate_pem = certificate.public_bytes(serialization.Encoding.PEM)
    cert_b64 = base64.b64encode(certificate_pem).decode("ascii")
    key_b64 = base64.b64encode((directory / f"{name}.key").read_bytes()).decode("ascii")
    load_credentials(cuit, cert_b64, key_b64)  # the same checks the app makes
    env_path = directory / f"{name}.env"
    # The blank first line keeps a .env that lacks a final newline intact when this is appended
    _write_new(env_path, (
        f"\n# ARCA, test environment ({name})\n"
        f"ARCA_CUIT={cuit}\nARCA_CERT_B64={cert_b64}\nARCA_KEY_B64={key_b64}\n"
    ).encode("ascii"))
    _write_new(directory / f"{name}.crt", certificate_pem)
    return env_path, certificate


def _read_pasted_certificate() -> str:
    """Read until the pasted block ends; without a BEGIN line, a blank line ends it too."""
    lines: list[str] = []
    for line in sys.stdin:
        typed = any(seen.strip() for seen in lines)
        if not line.strip() and typed and not any(_PEM_BEGIN in seen for seen in lines):
            break  # something that isn't a certificate, then Enter: don't wait forever
        lines.append(line)
        if _PEM_END in line:
            break
    return "".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the key and certificate for ARCA.")
    parser.add_argument("step", choices=["request", "finish"])
    parser.add_argument("name", help="e.g. tevildolocal")
    args = parser.parse_args(argv)
    if not _NAME.fullmatch(args.name):
        parser.error("the name can only have lowercase letters and digits, as WSASS requires")
    directory = default_directory()
    shown = f"backend/data/arca/{args.name}"  # the same folder, as seen from the host
    try:
        if args.step == "request":
            create_request(directory, args.name, input("Your CUIT: "))
            print(f"\nDone. Two files were created:\n  {shown}.key  (secret: don't share or paste it)")
            print(f"  {shown}.csr  (paste its content into WSASS)")
        else:
            print("Paste the certificate WSASS gave you, then press Enter:")
            _, certificate = finish(directory, args.name, _read_pasted_certificate())
            print(f"\nDone. The certificate matches your key and works until {certificate.not_valid_after_utc:%Y-%m-%d}.")
            print(f"The settings for Tevildo are in {shown}.env  (secret: don't share or paste it)")
    except CredentialsError as error:
        print(f"\n{error}.", file=sys.stderr)
        return 1
    except FileExistsError as error:
        print(f"\n{Path(error.filename).name} already exists, and it is never overwritten.", file=sys.stderr)
        return 1
    except FileNotFoundError as error:
        print(f"\n{Path(error.filename).name} is missing: run the request step first.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
