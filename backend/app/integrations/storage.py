"""Durable document storage shared by every API replica.

The default backend stores bytes in PostgreSQL (`document_blobs`), which every replica and
worker already reaches and which is backed up with the financial records. The filesystem
backend exists for single-node development only. Keys are never overwritten.

To add an object store later, implement `DocumentStorage` and select it in `get_storage`.
"""

import hashlib
from pathlib import Path
from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings

DB_PREFIX = "db:"


class StorageError(RuntimeError):
    pass


class DocumentStorage(Protocol):
    name: str

    def put(self, session: Session, organization_id: UUID, key: str, content: bytes) -> str:
        """Store bytes under a new key and return the storage key to persist."""

    def get(self, session: Session, storage_key: str) -> bytes: ...


class DatabaseStorage:
    name = "database"

    def put(self, session: Session, organization_id: UUID, key: str, content: bytes) -> str:
        from app.models import DocumentBlob
        storage_key = f"{DB_PREFIX}{key}"
        session.add(DocumentBlob(organization_id=organization_id, storage_key=storage_key,
                                 content=content, sha256=hashlib.sha256(content).hexdigest(),
                                 size_bytes=len(content)))
        session.flush()
        return storage_key

    def get(self, session: Session, storage_key: str) -> bytes:
        from app.models import DocumentBlob
        blob = session.scalar(select(DocumentBlob).where(DocumentBlob.storage_key == storage_key))
        if blob is None:
            raise StorageError("Stored document not found")
        return bytes(blob.content)


class FilesystemStorage:
    """Development only: files on one node are invisible to other replicas."""
    name = "filesystem"

    def _root(self) -> Path:
        return Path(get_settings().document_storage_dir)

    def put(self, session: Session, organization_id: UUID, key: str, content: bytes) -> str:
        path = self._root() / key
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as handle:  # exclusive create: never overwrite
            handle.write(content)
        return key

    def get(self, session: Session, storage_key: str) -> bytes:
        path = (self._root() / storage_key).resolve()
        if self._root().resolve() not in path.parents:
            raise StorageError("Invalid storage key")
        return path.read_bytes()


def get_storage() -> DocumentStorage:
    backend = (get_settings().document_storage_backend or "database").lower()
    if backend == "database":
        return DatabaseStorage()
    if backend == "filesystem":
        return FilesystemStorage()
    raise StorageError(f"Unknown document storage backend: {backend}")


def read_bytes(session: Session, storage_key: str) -> bytes:
    """Read by key prefix so documents written under either backend stay readable."""
    if storage_key.startswith(DB_PREFIX):
        return DatabaseStorage().get(session, storage_key)
    return FilesystemStorage().get(session, storage_key)
