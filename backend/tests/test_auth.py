"""
Auth tests: login/logout, cookie attributes, session validation, and a
route walk that proves every non-public endpoint requires a session.
"""
import re

import pytest
from fastapi.openapi.utils import get_openapi
from itsdangerous import URLSafeTimedSerializer

from app import auth
from app.main import app
from tests.conftest import TEST_PASSWORD, TEST_USERNAME

PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/health"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
}


def _all_routes():
    """Every operation the app serves, via the public OpenAPI generator.

    (FastAPI >= 0.16x keeps included routers as nested nodes in app.routes, so
    walking app.routes directly would silently miss them.) Routes hidden with
    include_in_schema=False would not appear here: don't hide API routes.
    """
    spec = get_openapi(title=app.title, version=app.version, routes=app.routes)
    for path, item in spec["paths"].items():
        for method in item:
            yield method.upper(), path


PROTECTED_ROUTES = sorted(r for r in _all_routes() if r not in PUBLIC_ROUTES)


def _login(client, username=TEST_USERNAME, password=TEST_PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def test_public_routes_exist():
    assert PUBLIC_ROUTES <= set(_all_routes())
    # Guard against the route walk silently finding nothing (17 protected today)
    assert len(PROTECTED_ROUTES) >= 17


@pytest.mark.parametrize("method,path", PROTECTED_ROUTES, ids=lambda x: str(x))
def test_every_other_route_requires_session(anon_client, method, path):
    url = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000000", path)
    resp = anon_client.request(method, url)
    assert resp.status_code == 401, f"{method} {path} -> {resp.status_code}"
    assert resp.json() == {"detail": "Not authenticated"}


def test_public_routes_open(anon_client):
    assert anon_client.get("/health").status_code == 200
    assert anon_client.get("/").status_code == 200


def test_docs_disabled_outside_debug(anon_client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert anon_client.get(path).status_code == 404


def test_login_sets_hardened_cookie(anon_client):
    resp = _login(anon_client)
    assert resp.status_code == 200
    assert resp.json() == {"username": TEST_USERNAME}
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith(f"{auth.COOKIE_NAME}=")
    lowered = cookie.lower()
    assert "httponly" in lowered
    assert "secure" in lowered
    assert "samesite=lax" in lowered
    assert "path=/" in lowered
    assert "max-age=43200" in lowered  # 12h default


def test_session_grants_access_then_logout_revokes(anon_client):
    assert anon_client.get("/api/auth/me").status_code == 401
    _login(anon_client)
    me = anon_client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["username"] == TEST_USERNAME
    assert anon_client.get("/api/invoices").status_code == 200

    resp = anon_client.post("/api/auth/logout")
    assert resp.status_code == 204
    assert f'{auth.COOKIE_NAME}=""' in resp.headers["set-cookie"] or "max-age=0" in resp.headers["set-cookie"].lower()
    assert anon_client.get("/api/invoices").status_code == 401


@pytest.mark.parametrize("username,password", [
    (TEST_USERNAME, "wrong password"),
    ("someone-else", TEST_PASSWORD),
    ("someone-else", "wrong password"),
])
def test_bad_credentials_same_response(anon_client, username, password):
    resp = _login(anon_client, username, password)
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Usuario o contraseña incorrectos."}
    assert "set-cookie" not in resp.headers


@pytest.mark.parametrize("body", [{}, {"username": "", "password": "x"}, {"username": "a", "password": "x" * 2000}])
def test_login_validates_input(anon_client, body):
    assert anon_client.post("/api/auth/login", json=body).status_code == 422


def _forge(payload, secret=None):
    secret = secret or auth.settings.session_secret.get_secret_value()
    return URLSafeTimedSerializer(secret, salt="tevildo-session").dumps(payload)


def _valid_payload(**overrides):
    payload = {"v": 1, "sub": TEST_USERNAME, "amr": ["pwd"], "cfp": auth._credential_fingerprint()}
    payload.update(overrides)
    return payload


def test_forged_valid_payload_is_accepted():
    # Sanity check for the rejection tests below.
    assert auth.read_session(_forge(_valid_payload())) is not None


@pytest.mark.parametrize("token", [
    "garbage",
    "",
    pytest.param(_forge(_valid_payload(), secret="another-secret-" + "y" * 40), id="wrong-secret"),
    pytest.param(_forge(_valid_payload(sub="intruder")), id="other-user"),
    pytest.param(_forge(_valid_payload(v=2)), id="unknown-version"),
    pytest.param(_forge(_valid_payload(amr=[])), id="missing-factor"),
    pytest.param(_forge(_valid_payload(cfp="0" * 16)), id="old-password"),
])
def test_invalid_tokens_rejected(anon_client, token):
    assert auth.read_session(token) is None
    anon_client.cookies.set(auth.COOKIE_NAME, token)
    assert anon_client.get("/api/invoices").status_code == 401


def test_tampered_cookie_rejected(anon_client):
    _login(anon_client)
    token = anon_client.cookies.get(auth.COOKIE_NAME)
    anon_client.cookies.clear()
    anon_client.cookies.set(auth.COOKIE_NAME, token[:-2] + ("AA" if not token.endswith("AA") else "BB"))
    assert anon_client.get("/api/invoices").status_code == 401


def test_expired_session_rejected(monkeypatch):
    token = _forge(_valid_payload())
    monkeypatch.setattr(auth.settings, "session_ttl_hours", 1)
    import time
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 2 * 3600)
    assert auth.read_session(token) is None


def test_check_auth_config(monkeypatch):
    auth.check_auth_config()  # test env is valid
    monkeypatch.setattr(auth.settings, "session_secret", None)
    with pytest.raises(auth.AuthConfigError, match="SESSION_SECRET"):
        auth.check_auth_config()
