"""
File storage abstraction.

Invoice PDFs live outside the database; `stored_file.relative_path` is the
object key (e.g. "invoices/2025/12/<uuid>.pdf") in every backend, so the same
rows work on local disk (dev) and Vercel Blob (prod).

- LocalStorage: files under TEVILDO_DATA_DIR (dev, tests)
- BlobStorage:  private Vercel Blob store (prod). Credentials come from the
  environment (BLOB_READ_WRITE_TOKEN, or OIDC on Vercel). Blob URLs are never
  exposed: PDFs are always served through the API.

Objects are write-once: put() refuses to overwrite an existing key, matching
the audit rule that stored files never change after upload.
"""
import hashlib
import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Protocol

from app.models.stored_file import StoredFile
from app.settings import settings

logger = logging.getLogger(__name__)


class StorageError(Exception):
    """Storage operation failed."""


class StorageNotFound(StorageError):
    """No object exists under the key."""


class StorageIntegrityError(StorageError):
    """Stored bytes no longer match the recorded SHA-256."""


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...


def validate_key(key: str) -> str:
    """Keys are relative POSIX paths without '..' segments."""
    path = PurePosixPath(key)
    if not key or path.is_absolute() or "\\" in key or any(p in ("..", ".", "") for p in key.split("/")):
        raise StorageError(f"Invalid storage key: {key!r}")
    return key


class LocalStorage:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / validate_key(key)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        if path.exists():
            raise StorageError(f"Object already exists: {key}")
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp file and rename, so a crash never leaves a partial PDF.
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise StorageNotFound(key)
        return path.read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()


class BlobStorage:
    """Private Vercel Blob store (sync API of the vercel-blob SDK)."""

    def __init__(self):
        from vercel.blob import errors, sync

        self._blob = sync
        self._errors = errors

    def put(self, key: str, data: bytes, content_type: str) -> None:
        try:
            self._blob.put_blob(
                validate_key(key),
                data,
                access="private",
                content_type=content_type,
                add_random_suffix=False,
                allow_overwrite=False,
            )
        except self._errors.BlobError as exc:
            raise StorageError(f"Blob put failed for {key}") from exc

    def get(self, key: str) -> bytes:
        try:
            return self._blob.get_blob(validate_key(key), access="private").body
        except self._errors.BlobNotFoundError as exc:
            raise StorageNotFound(key) from exc
        except self._errors.BlobError as exc:
            raise StorageError(f"Blob get failed for {key}") from exc

    def delete(self, key: str) -> None:
        try:
            self._blob.delete_blob(validate_key(key))
        except self._errors.BlobError as exc:
            raise StorageError(f"Blob delete failed for {key}") from exc

    def exists(self, key: str) -> bool:
        try:
            self._blob.head_blob(validate_key(key))
            return True
        except self._errors.BlobNotFoundError:
            return False
        except self._errors.BlobError as exc:
            raise StorageError(f"Blob head failed for {key}") from exc


@lru_cache
def get_storage() -> Storage:
    """Storage backend selected by STORAGE_BACKEND (FastAPI dependency)."""
    if settings.storage_backend == "blob":
        return BlobStorage()
    return LocalStorage(settings.tevildo_data_dir)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_verified(storage: Storage, stored_file: StoredFile) -> bytes:
    """Read a stored file and check it against its recorded SHA-256."""
    data = storage.get(stored_file.relative_path)
    if sha256_hex(data) != stored_file.sha256:
        logger.error("SHA-256 mismatch for stored_file %s (%s)", stored_file.id, stored_file.relative_path)
        raise StorageIntegrityError(stored_file.id)
    return data
