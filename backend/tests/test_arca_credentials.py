"""The certificate and key for ARCA: reading them (services/arca/credentials.py) and making them (scripts)."""
import base64
import io

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.services.arca.credentials import CredentialsError, configured_credentials, load_credentials, normalize_cuit
from app.settings import Settings
from scripts import arca_certificate
from tests.arca_fakes import CUIT, KEY, OTHER_KEY, cert_b64, key_b64, make_certificate, pem


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def _settings(**values) -> Settings:
    return Settings(database_url="postgresql://x/y", _env_file=None, **values)


# --- CUIT ---------------------------------------------------------------------

@pytest.mark.parametrize("value", ["20123456786", "20-12345678-6", " 20 12345678 6 "])
def test_cuit_is_normalized(value):
    assert normalize_cuit(value) == CUIT


@pytest.mark.parametrize("value", ["", "2012345678", "20123456785", "20-12345678-X", "٢٠١٢٣٤٥٦٧٨٦"])
def test_bad_cuit_is_refused(value):
    with pytest.raises(CredentialsError):
        normalize_cuit(value)


# --- Loading ------------------------------------------------------------------

def test_matching_credentials_load():
    certificate = make_certificate()
    credentials = load_credentials("20-12345678-6", cert_b64(certificate), key_b64())
    assert credentials.cuit == CUIT
    assert credentials.expires_at == certificate.not_valid_after_utc
    assert CUIT not in repr(credentials)


EC_KEY = ec.generate_private_key(ec.SECP256R1())


@pytest.mark.parametrize("cert,key,problem", [
    ("not base64!", key_b64(), "certificate is not valid base64"),
    (_b64("hello"), key_b64(), "certificate can't be read"),
    (cert_b64(make_certificate()), "not base64!", "key is not valid base64"),
    (cert_b64(make_certificate()), _b64("hello"), "key can't be read"),
    (cert_b64(make_certificate()), key_b64(EC_KEY), "not an RSA key"),
    (cert_b64(make_certificate()), key_b64(OTHER_KEY), "another private key"),
    (cert_b64(make_certificate(cuit="27123456780")), key_b64(), "another CUIT"),
])
def test_credentials_that_cannot_work_are_refused(cert, key, problem):
    with pytest.raises(CredentialsError, match=problem) as caught:
        load_credentials(CUIT, cert, key)
    assert key not in str(caught.value)


def test_configured_credentials():
    values = {"arca_cuit": CUIT, "arca_cert_b64": cert_b64(make_certificate()), "arca_key_b64": key_b64()}
    assert configured_credentials(_settings(**values)).cuit == CUIT
    assert configured_credentials(_settings(arca_cuit="", arca_cert_b64="", arca_key_b64=" ")) is None
    with pytest.raises(CredentialsError, match="together"):
        configured_credentials(_settings(**values | {"arca_key_b64": ""}))


# --- scripts/arca_certificate.py ------------------------------------------------

NAME = "tevildotest"


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run the script in an empty directory with something typed in; returns its exit code."""
    monkeypatch.setenv("TEVILDO_DATA_DIR", str(tmp_path))

    def _run(step: str, typed: str) -> int:
        monkeypatch.setattr("sys.stdin", io.StringIO(typed))
        return arca_certificate.main([step, NAME])

    _run.directory = tmp_path / "arca"
    return _run


def _answer_from_wsass(directory, **certificate) -> str:
    request = x509.load_pem_x509_csr((directory / f"{NAME}.csr").read_bytes())
    return pem(make_certificate(public_key=request.public_key(), **certificate))


def test_request_then_finish_gives_usable_settings(run, capsys):
    assert run("request", "20-12345678-6\n") == 0
    request = x509.load_pem_x509_csr((run.directory / f"{NAME}.csr").read_bytes())
    assert request.is_signature_valid
    assert request.subject.rfc4514_string() == f"2.5.4.5=CUIT {CUIT},CN={NAME},O=Tevildo,C=AR"
    assert request.public_key().key_size == 2048

    assert run("finish", _answer_from_wsass(run.directory)) == 0
    lines = (run.directory / f"{NAME}.env").read_text().splitlines()
    assert lines[0] == ""  # safe to append to a .env without a final newline
    values = dict(line.split("=", 1) for line in lines if line.startswith("ARCA_"))
    credentials = load_credentials(values["ARCA_CUIT"], values["ARCA_CERT_B64"], values["ARCA_KEY_B64"])
    assert credentials.private_key.public_key() == request.public_key()

    printed = "".join(capsys.readouterr())
    key_text = (run.directory / f"{NAME}.key").read_text()
    assert key_text.splitlines()[1] not in printed and values["ARCA_KEY_B64"] not in printed


def test_finish_accepts_a_certificate_with_mangled_line_breaks(run):
    run("request", CUIT)
    mangled = "  " + _answer_from_wsass(run.directory).strip().replace("\n", " \n\n ")
    assert run("finish", mangled) == 0


@pytest.mark.parametrize("typed", ["", "hello", "-----BEGIN CERTIFICATE-----\nQUJD\n-----END CERTIFICATE-----"])
def test_finish_refuses_what_is_not_a_certificate(run, typed, capsys):
    run("request", CUIT)
    assert run("finish", typed) == 1
    assert "certificate" in capsys.readouterr().err
    assert not (run.directory / f"{NAME}.env").exists()


def test_finish_explains_a_pasted_request(run, capsys):
    run("request", CUIT)
    request = (run.directory / f"{NAME}.csr").read_text()
    # Stops at the request's END line instead of waiting for a certificate
    assert run("finish", request + "never read\n") == 1
    assert "the request" in capsys.readouterr().err


@pytest.mark.parametrize("typed", ["some-token\n\n", "\n\nsome-token\n\n"])
def test_finish_stops_at_a_blank_line_after_something_else(run, typed, capsys, monkeypatch):
    run("request", CUIT)
    monkeypatch.setattr("sys.stdin", io.StringIO(typed + pem(make_certificate())))
    assert arca_certificate.main(["finish", NAME]) == 1
    assert "not a certificate" in capsys.readouterr().err


def test_finish_refuses_another_keys_certificate(run, capsys):
    run("request", CUIT)
    assert run("finish", pem(make_certificate())) == 1
    assert "another private key" in capsys.readouterr().err


def test_nothing_is_overwritten(run, capsys):
    run("request", CUIT)
    key = (run.directory / f"{NAME}.key").read_bytes()
    assert run("request", CUIT) == 1
    assert (run.directory / f"{NAME}.key").read_bytes() == key
    assert "already exists" in capsys.readouterr().err


def test_mistakes_are_explained(run, capsys):
    assert run("finish", pem(make_certificate())) == 1
    assert "run the request step first" in capsys.readouterr().err
    assert run("request", "20123456785") == 1
    assert "mistyped" in capsys.readouterr().err
    assert not (run.directory / f"{NAME}.key").exists()
    for name in ["../escape", "tevildo-local"]:  # WSASS rejects anything but letters and digits
        with pytest.raises(SystemExit):
            arca_certificate.main(["request", name])


def test_key_is_a_plain_rsa_pem(run):
    run("request", CUIT)
    key = serialization.load_pem_private_key((run.directory / f"{NAME}.key").read_bytes(), password=None)
    assert key.key_size == KEY.key_size
