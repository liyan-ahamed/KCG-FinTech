"""Copy documents stored on the local filesystem (DOCUMENT_STORAGE_DIR) into database storage.

Documents uploaded before durable storage, or with DOCUMENT_STORAGE_BACKEND=filesystem, have a
storage_key without the `db:` prefix and are visible only on the node that holds the file.
This copies each such file into `document_blobs` (app.integrations.storage.DatabaseStorage)
and repoints storage_key. Dry run by default; pass --apply to write. A file is copied only when
its SHA-256 matches the stored checksum. Rows are never deleted and files are never modified;
after a successful import an operator can remove the local files.

Usage: PYTHONPATH=. python scripts/import_legacy_documents.py [--apply]
"""

import hashlib
import sys

from sqlalchemy import select

from app.db.session import new_session
from app.integrations.storage import DB_PREFIX, DatabaseStorage, FilesystemStorage, StorageError
from app.models import FinancialDocument


def main(apply: bool) -> int:
    imported = skipped = 0
    filesystem, database = FilesystemStorage(), DatabaseStorage()
    with new_session() as session:
        rows = session.scalars(select(FinancialDocument).where(
            FinancialDocument.storage_key.not_like(f"{DB_PREFIX}%"))
            .order_by(FinancialDocument.created_at, FinancialDocument.id)
            .with_for_update(skip_locked=True)).all()
        for document in rows:
            try:
                content = filesystem.get(session, document.storage_key)
            except (StorageError, OSError):
                print(f"skip {document.id}: file missing or outside the storage directory")
                skipped += 1
                continue
            if hashlib.sha256(content).hexdigest() != document.sha256:
                print(f"skip {document.id}: checksum mismatch")
                skipped += 1
                continue
            if apply:
                document.storage_key = database.put(
                    session, document.organization_id,
                    f"{document.organization_id}/{document.id}", content)
                document.size_bytes = len(content)
            imported += 1
            print(f"{'import' if apply else 'would import'} {document.id} ({len(content)} bytes)")
        if apply:
            session.commit()
        else:
            session.rollback()
    print(f"{'Imported' if apply else 'Would import'} {imported}; skipped {skipped}.")
    return 0


if __name__ == "__main__":
    sys.exit(main("--apply" in sys.argv[1:]))
