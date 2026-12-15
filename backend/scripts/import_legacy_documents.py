"""Copy documents uploaded before database storage from DOCUMENT_STORAGE_DIR into PostgreSQL.

Dry run by default; pass --apply to write. A file is imported only when its SHA-256 matches the
stored checksum and it is within the 5 MB limit. Rows are never deleted and files are never
modified; after a successful import the local files can be removed by an operator.

Usage: PYTHONPATH=. python scripts/import_legacy_documents.py [--apply]
"""

import hashlib
import sys
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import new_session
from app.models import FinancialDocument
from app.models.business import MAX_DOCUMENT_BYTES


def main(apply: bool) -> int:
    root = Path(get_settings().document_storage_dir).resolve()
    imported = skipped = 0
    with new_session() as session:
        rows = session.scalars(select(FinancialDocument).where(
            FinancialDocument.content.is_(None), FinancialDocument.storage_key.is_not(None))
            .with_for_update(skip_locked=True)).all()
        for document in rows:
            path = (root / document.storage_key).resolve()
            if root not in path.parents or not path.is_file():
                print(f"skip {document.id}: file missing")
                skipped += 1
                continue
            content = path.read_bytes()
            if len(content) > MAX_DOCUMENT_BYTES:
                print(f"skip {document.id}: larger than {MAX_DOCUMENT_BYTES} bytes")
                skipped += 1
                continue
            if hashlib.sha256(content).hexdigest() != document.sha256:
                print(f"skip {document.id}: checksum mismatch")
                skipped += 1
                continue
            document.content = content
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
