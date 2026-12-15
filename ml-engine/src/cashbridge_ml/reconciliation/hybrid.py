"""Read-only reconciliation recommendations and separately confirmed allocations."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from datetime import date

import joblib
import pandas as pd
from pydantic import BaseModel, Field, field_validator

from .candidates import CandidatePipeline, ordinal
from .features import FEATURE_COLUMNS, present
from .rules import decide, value


class BankTransaction(BaseModel):
    transaction_id: str = Field(min_length=1)
    business_id: str = Field(min_length=1)
    transaction_date: str
    payment_amount_paise: int = Field(gt=0, strict=True)
    transaction_description: str | None = None
    transaction_reference: str | None = None
    payment_method: str | None = None
    payer_identifier: str | None = None
    known_gateway_invoice_ids: list[str] = Field(default_factory=list)

    @field_validator("transaction_id", "business_id")
    @classmethod
    def nonblank_identifier(cls, identifier):
        if not identifier.strip():
            raise ValueError("Identifier must contain a visible character")
        return identifier.strip()

    @field_validator("transaction_date")
    @classmethod
    def valid_date(cls, day):
        date.fromisoformat(day)
        return day


class Allocation(BaseModel):
    invoice_id: str
    amount_paise: int = Field(gt=0, strict=True)


class Confirmation(BaseModel):
    transaction_id: str
    business_id: str
    allocations: list[Allocation] = Field(min_length=1)
    accountant_id: str = Field(min_length=1)


class HybridEngine:
    """One chronological feed; the SQLite store owns confirmations only."""

    def __init__(self, invoices: pd.DataFrame, customers: pd.DataFrame,
                 events: pd.DataFrame, model_dir: Path, confirmation_db: Path, *, model=None):
        register = invoices.drop(columns="outstanding_amount_paise", errors="ignore").copy()
        if events.empty and "outstanding_amount_paise" in invoices:
            register["invoice_amount_paise"] = invoices["outstanding_amount_paise"]
        self.pipeline = CandidatePipeline(register, customers, events)
        self.model = model if model is not None else joblib.load(model_dir / "xgboost.joblib")
        self.schema = json.loads((model_dir / "feature_schema.json").read_text())
        if self.schema != list(FEATURE_COLUMNS):
            raise ValueError("Saved model feature schema differs from current feature code.")
        report = json.loads((model_dir / "metrics.json").read_text())
        selected = json.loads((model_dir / "configuration.json").read_text())["selected"]
        self.threshold = report[selected]["threshold"]
        self.review_threshold = report[selected]["review_threshold"]
        self.confirmation_db = Path(confirmation_db)
        self.confirmation_db.parent.mkdir(parents=True, exist_ok=True)
        self.pending = {}
        self.cached_recommendations = {}
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS imported_transactions (
                business_id TEXT NOT NULL, transaction_id TEXT NOT NULL,
                bank_reference TEXT, PRIMARY KEY (business_id, transaction_id))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS unique_bank_reference
                ON imported_transactions (business_id, bank_reference)
                WHERE bank_reference IS NOT NULL""")
            db.execute("""CREATE TABLE IF NOT EXISTS confirmed_allocations (
                business_id TEXT NOT NULL, transaction_id TEXT NOT NULL,
                invoice_id TEXT NOT NULL, amount_paise INTEGER NOT NULL,
                accountant_id TEXT NOT NULL, confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (business_id, transaction_id, invoice_id))""")

    def connection(self):
        return sqlite3.connect(self.confirmation_db)

    def confirmed(self, business, transaction):
        with self.connection() as db:
            return db.execute(
                "SELECT 1 FROM confirmed_allocations WHERE business_id=? AND transaction_id=? LIMIT 1",
                (business, transaction)).fetchone() is not None

    def recommend(self, transaction: BankTransaction | dict, *, reuse=False):
        tx = BankTransaction.model_validate(transaction)
        record = tx.model_dump()
        business, key = tx.business_id, tx.transaction_id
        if reuse and (business, key) in self.cached_recommendations:
            original = self.pending[(business, key)][0]
            if tx == original:
                return self.cached_recommendations[(business, key)]
        if self.confirmed(business, key):
            return self._response(key, "previously reconciled payment", [], "Already confirmed")
        if tx.payment_method and tx.payment_method.casefold() == "razorpay" and tx.known_gateway_invoice_ids:
            return self._response(key, "previously reconciled payment", [], "Known Razorpay association")
        fingerprint = (business, tx.transaction_reference) if present(tx.transaction_reference) else None
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            duplicate = db.execute(
                "SELECT 1 FROM imported_transactions WHERE business_id=? AND "
                "(transaction_id=? OR (bank_reference IS NOT NULL AND bank_reference=?)) LIMIT 1",
                (business, key, tx.transaction_reference)).fetchone()
            if duplicate:
                return self._response(key, "duplicate transaction", [],
                                      "Repeated statement transaction or bank reference")
            rows, _ = self.pipeline.for_transaction(record)
            db.execute("INSERT INTO imported_transactions VALUES (?,?,?)",
                       (business, key, tx.transaction_reference if fingerprint else None))
        with self.connection() as db:
            booked = dict(db.execute(
                "SELECT invoice_id, SUM(amount_paise) FROM confirmed_allocations "
                "WHERE business_id=? GROUP BY invoice_id", (business,)).fetchall())
        tenant = self.pipeline.tenants[business]
        rows = [row for row in rows if row["invoice_id"] in tenant.open
                and tenant.open[row["invoice_id"]].balance > booked.get(row["invoice_id"], 0)]
        self.pending[(business, key)] = (tx, rows)
        if not rows:
            return self._remember(business, key, self._response(
                key, "unmatched transaction", [], "No open invoices in this business"))
        rule = decide(rows)
        if rule.status == "exact match":
            ranked = rule.ranked[:3]
            return self._remember(business, key, self._response(
                key, "exact match", self._items(ranked, tx, scores=False),
                "Unique reference, payer, or amount with corroborating evidence"))
        features = pd.DataFrame(rows)[self.schema]
        scores = self.model.predict_proba(features)[:, 1]
        ranked = sorted(zip(rows, scores, strict=True), key=lambda item: (-item[1], item[0]["invoice_id"]))
        top = float(ranked[0][1])
        margin = top - float(ranked[1][1]) if len(ranked) > 1 else top
        if top >= self.threshold and margin >= .15:
            status = "suggested match"
            reason = "ML score and lead exceed validation cutoffs; accountant confirmation required"
        elif top >= self.review_threshold:
            status = "ambiguous match"
            reason = "Candidate scores are close or below the recommendation cutoff"
        else:
            status = "unmatched transaction"
            reason = "No candidate reaches the review cutoff"
        return self._remember(business, key, self._response(
            key, status, self._items(ranked[:3], tx, scores=True), reason))

    def _remember(self, business, key, response):
        self.cached_recommendations[(business, key)] = response
        return response

    def _items(self, ranked, transaction, scores):
        tenant = self.pipeline.tenants[transaction.business_id]
        items = []
        for entry in ranked:
            row, score = entry if scores else (entry, None)
            invoice = tenant.open[row["invoice_id"]]
            factors = []
            if value(row, "exact_reference") == 1:
                factors.append("Exact invoice reference")
            if value(row, "known_payer_match") == 1:
                factors.append("Known payer identifier")
            if value(row, "exact_amount") == 1:
                factors.append("Exact outstanding amount")
            elif 0 < value(row, "payment_balance_ratio", -1) < 1:
                factors.append("Possible partial payment")
            if value(row, "documented_adjustment_match") == 1:
                factors.append("Documented adjustment")
            if value(row, "name_similarity", -1) >= .8:
                factors.append("Similar customer name")
            with self.connection() as db:
                booked = db.execute(
                    "SELECT COALESCE(SUM(amount_paise),0) FROM confirmed_allocations "
                    "WHERE business_id=? AND invoice_id=?",
                    (transaction.business_id, row["invoice_id"])).fetchone()[0]
            available = max(0, invoice.balance - booked)
            items.append(dict(invoice_id=row["invoice_id"], matching_score=float(score) if scores else float(row["score"]),
                              score_type="xgboost" if scores else "rule",
                              relevant_matching_factors=factors,
                              proposed_allocation_amount_paise=min(transaction.payment_amount_paise, available)))
        return items

    @staticmethod
    def _response(transaction_id, status, candidates, reason):
        return dict(transaction_id=transaction_id, suggested_invoice_ids=[
            item["invoice_id"] for item in candidates], candidates=candidates,
            recommendation_status=status, reason=reason,
            requires_accountant_confirmation=status in {"suggested match", "ambiguous match", "exact match"})

    def confirm(self, confirmation: Confirmation | dict):
        """Record an accountant's choice. Caller updates financial records separately."""
        choice = Confirmation.model_validate(confirmation)
        pending = self.pending.get((choice.business_id, choice.transaction_id))
        if pending is None:
            raise ValueError("Transaction must be reviewed in this engine before confirmation.")
        tx, _ = pending
        if len({a.invoice_id for a in choice.allocations}) != len(choice.allocations):
            raise ValueError("The same invoice appears twice in one confirmation.")
        total = sum(a.amount_paise for a in choice.allocations)
        if total > tx.payment_amount_paise:
            raise ValueError("Allocations exceed the incoming payment.")
        tenant = self.pipeline.tenants[choice.business_id]
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM confirmed_allocations WHERE business_id=? AND transaction_id=? LIMIT 1",
                          (choice.business_id, choice.transaction_id)).fetchone():
                raise ValueError("Transaction already confirmed.")
            for allocation in choice.allocations:
                invoice = tenant.open.get(allocation.invoice_id)
                if invoice is None:
                    raise ValueError("Invoice is closed or belongs to another business.")
                booked = db.execute(
                    "SELECT COALESCE(SUM(amount_paise),0) FROM confirmed_allocations "
                    "WHERE business_id=? AND invoice_id=?", (choice.business_id, allocation.invoice_id)
                ).fetchone()[0]
                if allocation.amount_paise + booked > invoice.balance - invoice.notice:
                    raise ValueError("Allocation exceeds the outstanding invoice balance.")
            db.executemany(
                "INSERT INTO confirmed_allocations "
                "(business_id, transaction_id, invoice_id, amount_paise, accountant_id) VALUES (?,?,?,?,?)",
                [(choice.business_id, choice.transaction_id, a.invoice_id, a.amount_paise,
                  choice.accountant_id) for a in choice.allocations])
        return dict(transaction_id=choice.transaction_id, status="confirmed",
                    allocated_paise=total, remaining_unallocated_paise=tx.payment_amount_paise - total)
