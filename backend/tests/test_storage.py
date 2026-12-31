"""
Storage layer tests.

LocalStorage is tested against a real temp directory. BlobStorage is tested
with the vercel-blob SDK mocked out (no network, no token).
"""
from types import SimpleNamespace

import pytest
from vercel.blob import errors as blob_errors

from app.models import Invoice, StoredFile
from app.services import storage as storage_mod
from app.services.storage import (
    BlobStorage,
    LocalStorage,
    StorageError,
    StorageIntegrityError,
    StorageNotFound,
    get_storage,
    read_verified,
    sha256_hex,
)
from app.main import app
from tests.conftest import minimal_pdf

KEY = "invoices/2025/12/abc.pdf"


# --- LocalStorage -----------------------------------------------------------

@pytest.fixture
def local(tmp_path):
    return LocalStorage(tmp_path)


def test_local_roundtrip(local, tmp_path):
    local.put(KEY, b"%PDF-data", "application/pdf")
    assert local.exists(KEY)
    assert local.get(KEY) == b"%PDF-data"
    assert (tmp_path / KEY).read_bytes() == b"%PDF-data"  # same layout as before
    assert not list((tmp_path / "invoices/2025/12").glob(".upload-*"))  # no temp leftovers


def test_local_is_write_once(local):
    local.put(KEY, b"one", "application/pdf")
    with pytest.raises(StorageError):
        local.put(KEY, b"two", "application/pdf")
    assert local.get(KEY) == b"one"


def test_local_missing(local):
    assert not local.exists(KEY)
    with pytest.raises(StorageNotFound):
        local.get(KEY)
    local.delete(KEY)  # deleting a missing object is not an error


def test_local_delete(local):
    local.put(KEY, b"x", "application/pdf")
    local.delete(KEY)
    assert not local.exists(KEY)


@pytest.mark.parametrize("bad", ["", "/etc/passwd", "../x.pdf", "invoices/../../x", "a//b", "a\\b", "./a"])
def test_keys_cannot_escape_root(local, bad):
    with pytest.raises(StorageError):
        local.put(bad, b"x", "application/pdf")


def test_read_verified(local):
    local.put(KEY, b"good", "application/pdf")
    sf = StoredFile(id="sf1", relative_path=KEY, sha256=sha256_hex(b"good"))
    assert read_verified(local, sf) == b"good"
    sf.sha256 = sha256_hex(b"other")
    with pytest.raises(StorageIntegrityError):
        read_verified(local, sf)


# --- BlobStorage (SDK mocked) -----------------------------------------------

class FakeBlobSDK:
    def __init__(self):
        self.objects = {}
        self.put_kwargs = None

    def put_blob(self, pathname, body, **kwargs):
        self.put_kwargs = kwargs
        if pathname in self.objects and not kwargs.get("allow_overwrite"):
            raise blob_errors.BlobError("exists")
        self.objects[pathname] = bytes(body)

    def get_blob(self, pathname, *, access):
        assert access == "private"
        if pathname not in self.objects:
            raise blob_errors.BlobNotFoundError()
        return SimpleNamespace(body=self.objects[pathname])

    def head_blob(self, pathname):
        if pathname not in self.objects:
            raise blob_errors.BlobNotFoundError()
        return SimpleNamespace(size=len(self.objects[pathname]))

    def delete_blob(self, pathname, **kwargs):
        self.objects.pop(pathname, None)


@pytest.fixture
def blob():
    store = BlobStorage()
    store._blob = FakeBlobSDK()
    return store


def test_blob_put_is_private_and_unsuffixed(blob):
    blob.put(KEY, b"data", "application/pdf")
    kw = blob._blob.put_kwargs
    assert kw["access"] == "private"
    assert kw["add_random_suffix"] is False  # key must equal relative_path
    assert kw["allow_overwrite"] is False
    assert kw["content_type"] == "application/pdf"


def test_blob_roundtrip_and_errors(blob):
    blob.put(KEY, b"data", "application/pdf")
    assert blob.exists(KEY)
    assert blob.get(KEY) == b"data"
    with pytest.raises(StorageError):
        blob.put(KEY, b"again", "application/pdf")
    blob.delete(KEY)
    assert not blob.exists(KEY)
    with pytest.raises(StorageNotFound):
        blob.get(KEY)


def test_get_storage_selects_backend(monkeypatch):
    get_storage.cache_clear()
    try:
        monkeypatch.setattr(storage_mod.settings, "storage_backend", "blob")
        assert isinstance(get_storage(), BlobStorage)
        get_storage.cache_clear()
        monkeypatch.setattr(storage_mod.settings, "storage_backend", "local")
        assert isinstance(get_storage(), LocalStorage)
    finally:
        get_storage.cache_clear()


# --- API through storage ----------------------------------------------------

@pytest.fixture
def api_storage(tmp_path):
    store = LocalStorage(tmp_path)
    app.dependency_overrides[get_storage] = lambda: store
    yield store


def test_upload_stores_under_relative_path(client, api_storage, db_session):
    content = minimal_pdf()
    invoice_id = client.post(
        "/api/invoices/upload", files={"file": ("t.pdf", content, "application/pdf")}
    ).json()["id"]
    sf = db_session.get(StoredFile, db_session.get(Invoice, invoice_id).stored_file_id)
    assert sf.relative_path.startswith("invoices/") and sf.relative_path.endswith(".pdf")
    assert api_storage.get(sf.relative_path) == content
    assert sf.sha256 == sha256_hex(content)
    # An upload was not issued through ARCA
    shown = client.get(f"/api/invoices/{invoice_id}").json()
    assert shown["arca_environment"] is None and shown["issuance"] is None

    assert client.delete(f"/api/invoices/{invoice_id}").status_code == 200
    assert not api_storage.exists(sf.relative_path)


def test_pdf_endpoint_detects_tampering(client, api_storage, db_session):
    invoice_id = client.post(
        "/api/invoices/upload", files={"file": ("t.pdf", minimal_pdf(), "application/pdf")}
    ).json()["id"]
    sf = db_session.get(StoredFile, db_session.get(Invoice, invoice_id).stored_file_id)
    (api_storage.root / sf.relative_path).write_bytes(b"%PDF-tampered")

    resp = client.get(f"/api/invoices/{invoice_id}/pdf")
    assert resp.status_code == 500
    assert sf.relative_path not in resp.text


def test_pdf_endpoint_missing_file(client, api_storage, db_session):
    invoice_id = client.post(
        "/api/invoices/upload", files={"file": ("t.pdf", minimal_pdf(), "application/pdf")}
    ).json()["id"]
    sf = db_session.get(StoredFile, db_session.get(Invoice, invoice_id).stored_file_id)
    api_storage.delete(sf.relative_path)

    resp = client.get(f"/api/invoices/{invoice_id}/pdf")
    assert resp.status_code == 404
    assert sf.relative_path not in resp.text
