"""Financial documents stored in PostgreSQL: upload, metadata, viewing, downloading,
content validation, size limits, RBAC, tenant isolation, portal scope and the OCR interface."""

import hashlib
import io
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy import select

from app.models import AuditLog, FinancialDocument, Membership, Payment, User
from app.models.business import MAX_DOCUMENT_BYTES
from tests.conftest import portal_headers


def image_bytes(fmt: str) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (20, 120, 200)).save(buffer, format=fmt)
    return buffer.getvalue()


def pdf_bytes(size: int | None = None) -> bytes:
    head, tail = b"%PDF-1.7\n1 0 obj<<>>endobj\n", b"\ntrailer<<>>\n%%EOF\n"
    if size is None:
        return head + tail
    return head + b"%" + b"x" * (size - len(head) - len(tail) - 1) + tail


PNG, JPEG, WEBP, PDF = image_bytes("PNG"), image_bytes("JPEG"), image_bytes("WEBP"), pdf_bytes()


@pytest.fixture
def full_limit(world, monkeypatch):
    """The shared world fixture lowers MAX_UPLOAD_BYTES; restore the real 5 MB default."""
    from app.core.config import get_settings
    monkeypatch.delenv("MAX_UPLOAD_BYTES", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def docs(world) -> str:
    return f"/api/v1/organizations/{world.org_id}/documents"


def upload(client, world, file, role="staff", **data):
    data.setdefault("invoice_id", str(world.invoice_id))
    data.setdefault("document_type", "invoice")
    return client.post(docs(world), headers=world.auth(role), files={"file": file}, data=data)


@pytest.mark.parametrize("file", [("scan.png", PNG, "image/png"),
                                  ("scan.jpg", JPEG, "image/jpeg"),
                                  ("scan.jpeg", JPEG, "image/jpeg"),
                                  ("scan.webp", WEBP, "image/webp"),
                                  ("invoice.pdf", PDF, "application/pdf")])
def test_upload_supported_formats_stored_in_database(client, session, world, full_limit, file):
    response = upload(client, world, file)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["filename"] == file[0] and body["content_type"] == file[2]
    assert body["size_bytes"] == len(file[1])
    assert body["sha256"] == hashlib.sha256(file[1]).hexdigest()
    assert body["organization_id"] == str(world.org_id)
    assert body["uploaded_by"] == str(world.users["staff"])
    assert body["uploaded_at"] and body["content_available"] is True
    assert "content" not in body
    stored = session.get(FinancialDocument, body["id"])
    assert stored.content == file[1] and stored.storage_key is None


def test_declared_type_is_ignored_when_generic_but_detected_type_stored(client, world,
                                                                        full_limit):
    response = upload(client, world, ("photo.JPG", JPEG, "application/octet-stream"))
    assert response.status_code == 201 and response.json()["content_type"] == "image/jpeg"


def test_view_and_download(client, session, world, full_limit):
    document_id = upload(client, world, ("scan.png", PNG, "image/png")).json()["id"]
    view = client.get(f"{docs(world)}/{document_id}/content", headers=world.auth("admin"))
    assert view.status_code == 200 and view.content == PNG
    assert view.headers["content-type"] == "image/png"
    assert view.headers["content-disposition"] == 'inline; filename="scan.png"'
    assert view.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in view.headers["content-security-policy"]
    assert view.headers["cache-control"] == "private, no-store"
    download = client.get(f"{docs(world)}/{document_id}/download", headers=world.auth("owner"))
    assert download.status_code == 200 and download.content == PNG
    assert download.headers["content-disposition"] == 'attachment; filename="scan.png"'
    assert session.scalar(select(AuditLog).where(AuditLog.action == "document.downloaded",
                                                 AuditLog.entity_id == document_id))
    cached = client.get(f"{docs(world)}/{document_id}/content", headers={
        **world.auth("admin"), "If-None-Match": view.headers["etag"]})
    assert cached.status_code == 304 and cached.content == b""


def test_metadata_and_list_never_include_bytes(client, session, world, full_limit):
    first = upload(client, world, ("a.pdf", PDF, "application/pdf")).json()
    upload(client, world, ("b.png", PNG, "image/png"), document_type="purchase_order")
    listing = client.get(docs(world), headers=world.auth("staff"),
                         params={"invoice_id": str(world.invoice_id)})
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert len(items) == 2 and all("content" not in item for item in items)
    assert b"%PDF" not in listing.content
    only_po = client.get(docs(world), headers=world.auth("staff"),
                         params={"document_type": "purchase_order"}).json()["items"]
    assert [i["filename"] for i in only_po] == ["b.png"]
    one = client.get(f"{docs(world)}/{first['id']}", headers=world.auth("staff"))
    assert one.status_code == 200 and "content" not in one.json()
    # The upload audit row holds metadata, never file bytes.
    log = session.scalar(select(AuditLog).where(AuditLog.action == "document.uploaded",
                                                AuditLog.entity_id == first["id"]))
    assert log.after["sha256"] == first["sha256"] and "content" not in log.after


@pytest.mark.parametrize("file,status", [
    (("tool.exe", b"MZ\x90\x00" + b"\x00" * 60, "application/x-msdownload"), 415),
    (("notes.txt", b"hello world", "text/plain"), 415),
    (("data.csv", b"a,b\n1,2\n", "text/csv"), 415),
    (("scan.gif", b"GIF89a" + b"\x00" * 20, "image/gif"), 415),
    (("renamed.pdf", PNG, "application/pdf"), 415),        # PNG bytes with a .pdf name
    (("scan.png", PNG, "image/jpeg"), 415),                # declared type contradicts bytes
    (("noext", PDF, "application/pdf"), 415),
    (("fake.png", b"\x89PNG\r\n\x1a\n" + b"garbage" * 20, "image/png"), 422),
    (("cut.jpg", JPEG[: len(JPEG) // 2], "image/jpeg"), 422),
    (("cut.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\n", "application/pdf"), 422),
    (("empty.pdf", b"", "application/pdf"), 422),
])
def test_invalid_files_rejected(client, session, world, full_limit, file, status):
    response = upload(client, world, file)
    assert response.status_code == status, response.text
    assert session.scalar(select(FinancialDocument).where(
        FinancialDocument.organization_id == world.org_id)) is None


def test_file_size_limit(client, world, full_limit):
    exact = upload(client, world, ("max.pdf", pdf_bytes(MAX_DOCUMENT_BYTES), "application/pdf"))
    assert exact.status_code == 201, exact.text
    assert exact.json()["size_bytes"] == 5 * 1024 * 1024
    over = upload(client, world, ("big.pdf", pdf_bytes(MAX_DOCUMENT_BYTES + 1),
                                  "application/pdf"))
    assert over.status_code == 413
    # Far larger bodies are refused from Content-Length before the body is read.
    huge = upload(client, world, ("huge.pdf", pdf_bytes(MAX_DOCUMENT_BYTES * 2),
                                  "application/pdf"))
    assert huge.status_code == 413


def test_associations(client, session, world, full_limit):
    no_invoice = upload(client, world, ("po.pdf", PDF, "application/pdf"),
                        document_type="purchase_order", invoice_id="")
    assert no_invoice.status_code == 400
    foreign_invoice = upload(client, world, ("po.pdf", PDF, "application/pdf"),
                             document_type="delivery_receipt", invoice_id=str(uuid4()))
    assert foreign_invoice.status_code == 404
    evidence = upload(client, world, ("e.pdf", PDF, "application/pdf"),
                      document_type="dispute_evidence")
    assert evidence.status_code == 400
    payment = Payment(organization_id=world.org_id, customer_id=world.customer_id,
                      amount_paise=5_000, method="upi", status="confirmed",
                      external_reference=f"UPI-{uuid4().hex}")
    session.add(payment)
    session.commit()
    proof = upload(client, world, ("proof.png", PNG, "image/png"), document_type="payment_proof",
                   invoice_id="", payment_id=str(payment.id))
    assert proof.status_code == 201, proof.text
    assert proof.json()["payment_id"] == str(payment.id) and proof.json()["invoice_id"] is None
    listed = client.get(docs(world), headers=world.auth("staff"),
                        params={"payment_id": str(payment.id)}).json()["items"]
    assert [i["id"] for i in listed] == [proof.json()["id"]]


def test_rbac_and_organization_isolation(client, session, world, full_limit):
    document_id = upload(client, world, ("scan.png", PNG, "image/png")).json()["id"]
    auditor = User(email=f"auditor-{uuid4().hex}@example.test", password_hash="x",
                   full_name="Auditor")
    session.add(auditor)
    session.flush()
    session.add(Membership(organization_id=world.org_id, user_id=auditor.id, role="auditor"))
    session.commit()
    from app.core.security import create_token
    auditor_auth = {"Authorization": f"Bearer {create_token(str(auditor.id), 'access')}"}
    # Read-only auditors can read and download but not upload.
    assert client.get(f"{docs(world)}/{document_id}/download",
                      headers=auditor_auth).status_code == 200
    assert client.post(docs(world), headers=auditor_auth, data={"document_type": "other"},
                       files={"file": ("a.png", PNG, "image/png")}).status_code == 403
    # No or invalid JWT.
    assert client.get(f"{docs(world)}/{document_id}/content").status_code == 401
    assert client.get(f"{docs(world)}/{document_id}/content",
                      headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.post(docs(world), files={"file": ("a.png", PNG, "image/png")}
                       ).status_code == 401
    # A member of another organization sees nothing, by either organization path.
    foreign = world.foreign_auth()
    assert client.get(f"{docs(world)}/{document_id}", headers=foreign).status_code == 404
    other_docs = f"/api/v1/organizations/{world.other_org_id}/documents"
    for path in ("", "/content", "/download"):
        assert client.get(f"{other_docs}/{document_id}{path}", headers=foreign).status_code \
            == 404
    assert client.get(other_docs, headers=foreign).json()["items"] == []
    assert client.post(other_docs, headers=foreign, data={
        "document_type": "invoice", "invoice_id": str(world.invoice_id)},
        files={"file": ("a.png", PNG, "image/png")}).status_code == 404


def test_portal_uploads_and_restricted_visibility(client, session, world, full_limit):
    headers = portal_headers(session, world)
    internal = upload(client, world, ("internal.pdf", PDF, "application/pdf")).json()["id"]
    portal = "/api/v1/portal/documents"
    mine = client.post(portal, headers=headers, files={"file": ("po.jpg", JPEG, "image/jpeg")},
                       data={"invoice_id": str(world.invoice_id),
                             "document_type": "purchase_order"})
    assert mine.status_code == 201, mine.text
    body = mine.json()
    assert body["source"] == "customer" and "uploaded_by" not in body
    assert "organization_id" not in body
    # Customers see their own uploads, not internal staff documents.
    listed = client.get(portal, headers=headers).json()["items"]
    assert [i["id"] for i in listed] == [body["id"]]
    assert client.get(f"{portal}/{internal}", headers=headers).status_code == 404
    assert client.get(f"{portal}/{internal}/download", headers=headers).status_code == 404
    view = client.get(f"{portal}/{body['id']}/content", headers=headers)
    assert view.status_code == 200 and view.content == JPEG
    # Customer type restrictions and invoice scope.
    assert client.post(portal, headers=headers, files={"file": ("x.pdf", PDF, "application/pdf")},
                       data={"invoice_id": str(world.invoice_id),
                             "document_type": "invoice"}).status_code == 422
    other = portal_headers(session, world, customer_id=world.other_customer_id)
    assert client.get(f"{portal}/{body['id']}", headers=other).status_code == 404
    assert client.post(portal, headers=other, files={"file": ("x.pdf", PDF, "application/pdf")},
                       data={"invoice_id": str(world.invoice_id)}).status_code == 404
    scoped = portal_headers(session, world, invoice_id=world.second_invoice_id)
    assert client.get(f"{portal}/{body['id']}/content", headers=scoped).status_code == 404
    assert client.get(portal, headers={"X-Portal-Token": "nope"}).status_code == 401
    assert client.get(f"{portal}/{body['id']}/content").status_code == 401
    # Invalid content is rejected for customers too.
    assert client.post(portal, headers=headers, files={"file": ("x.exe", b"MZ", "image/png")},
                       data={"invoice_id": str(world.invoice_id)}).status_code == 415
    # Staff see the customer's upload.
    staff_view = client.get(f"{docs(world)}/{body['id']}", headers=world.auth("staff")).json()
    assert staff_view["source"] == "customer" and staff_view["uploaded_by"] is None


def test_dispute_documents_shared_with_customer(client, session, world, full_limit):
    headers = portal_headers(session, world)
    dispute = client.post(f"/api/v1/portal/invoices/{world.invoice_id}/disputes",
                          json={"reason": "Damaged goods"}, headers=headers).json()
    staff_upload = client.post(
        f"/api/v1/organizations/{world.org_id}/disputes/{dispute['id']}/documents",
        headers=world.auth("staff"), files={"file": ("receipt.webp", WEBP, "image/webp")},
        data={"document_type": "delivery_receipt"})
    assert staff_upload.status_code == 201, staff_upload.text
    document = staff_upload.json()["document"]
    assert document["dispute_id"] == dispute["id"]
    assert document["document_type"] == "delivery_receipt"
    assert document["uploaded_by"] == str(world.users["staff"])
    shared = client.get(f"/api/v1/portal/documents/{document['id']}/download", headers=headers)
    assert shared.status_code == 200 and shared.content == WEBP
    listed = client.get("/api/v1/portal/documents", headers=headers,
                        params={"dispute_id": dispute["id"]}).json()["items"]
    assert [i["id"] for i in listed] == [document["id"]]
    other = portal_headers(session, world, customer_id=world.other_customer_id)
    assert client.get(f"/api/v1/portal/documents/{document['id']}",
                      headers=other).status_code == 404


def test_ocr_interface_reads_bytes_per_organization(client, session, world, full_limit):
    from app.integrations.ocr import load_for_ocr, pending_documents
    from app.services.common import NotFound
    document_id = upload(client, world, ("scan.png", PNG, "image/png")).json()["id"]
    pending = pending_documents(session, world.org_id, document_types=["invoice"])
    assert [str(item.id) for item in pending] == [document_id]
    loaded = load_for_ocr(session, world.org_id, pending[0].id)
    assert loaded.content == PNG and loaded.content_type == "image/png"
    assert loaded.sha256 == hashlib.sha256(PNG).hexdigest()
    with pytest.raises(NotFound):
        load_for_ocr(session, world.other_org_id, pending[0].id)
    assert pending_documents(session, world.other_org_id) == []


def test_tampered_bytes_fail_integrity_check(client, session, world, full_limit):
    document_id = upload(client, world, ("scan.png", PNG, "image/png")).json()["id"]
    session.execute(FinancialDocument.__table__.update()
                    .where(FinancialDocument.id == document_id)
                    .values(sha256="0" * 64))
    session.commit()
    response = client.get(f"{docs(world)}/{document_id}/content", headers=world.auth("staff"))
    assert response.status_code == 409


def test_image_decompression_bomb_rejected(client, world, full_limit):
    buffer = io.BytesIO()
    Image.new("1", (10_000, 5_000)).save(buffer, format="PNG")  # tiny file, 50 MP bitmap
    assert len(buffer.getvalue()) < MAX_DOCUMENT_BYTES
    response = upload(client, world, ("bomb.png", buffer.getvalue(), "image/png"))
    assert response.status_code == 422


def test_invoice_scoped_upload_route(client, world, full_limit):
    response = client.post(f"/api/v1/organizations/{world.org_id}/invoices/{world.invoice_id}"
                           "/documents", headers=world.auth("accountant"),
                           files={"file": ("copy.pdf", PDF, "application/pdf")})
    assert response.status_code == 201, response.text
    assert response.json()["invoice_id"] == str(world.invoice_id)
    assert response.json()["document_type"] == "invoice"
    missing = client.post(f"/api/v1/organizations/{world.org_id}/invoices/{uuid4()}/documents",
                          headers=world.auth("accountant"),
                          files={"file": ("copy.pdf", PDF, "application/pdf")})
    assert missing.status_code == 404
