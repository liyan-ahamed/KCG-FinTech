"""Bounded cash allocation proposals. This module never posts accounting entries."""
from itertools import combinations

import pandas as pd

from .features import FEATURE_COLUMNS
from .hybrid import BankTransaction, HybridEngine
from .rules import value


class AllocationPlanner:
    def __init__(self, engine: HybridEngine, *, max_candidates=15, max_invoices=3,
                 max_alternatives=5):
        if min(max_candidates, max_invoices, max_alternatives) < 1:
            raise ValueError("Search limits must be positive.")
        self.engine = engine
        self.max_candidates = max_candidates
        self.max_invoices = max_invoices
        self.max_alternatives = max_alternatives

    def recommend(self, transaction: BankTransaction | dict) -> dict:
        tx = BankTransaction.model_validate(transaction)
        result = self.engine.recommend(tx, reuse=True)
        payment = tx.payment_amount_paise
        base = dict(transaction_id=tx.transaction_id, payment_amount_paise=payment,
                    recommended_allocations=[], alternative_allocations=[],
                    unallocated_payment_amount_paise=payment, matching_scores=[],
                    recommendation_status=result["recommendation_status"],
                    initial_recommendation_status=result["recommendation_status"],
                    explanation=result["reason"], requires_manual_verification=True)
        if result["recommendation_status"] in ("previously reconciled payment", "duplicate transaction"):
            return base
        rows = self.engine.pending[(tx.business_id, tx.transaction_id)][1]
        if not rows:
            return base
        tenant = self.engine.pipeline.tenants[tx.business_id]
        scores = self.engine.model.predict_proba(pd.DataFrame(rows)[list(FEATURE_COLUMNS)])[:, 1]
        available = {}
        with self.engine.connection() as db:
            for row in rows:
                inv = tenant.open[row["invoice_id"]]
                booked = db.execute(
                    "SELECT COALESCE(SUM(amount_paise),0) FROM confirmed_allocations "
                    "WHERE business_id=? AND invoice_id=?", (tx.business_id, inv.key)).fetchone()[0]
                available[inv.key] = inv.balance - booked
        ranked = sorted(zip(rows, scores, strict=True), key=lambda item: (-item[1], item[0]["invoice_id"]))
        ranked = [(row, float(score)) for row, score in ranked
                  if available[row["invoice_id"]] > 0][:self.max_candidates]
        if not ranked:
            return base
        # Search combinations only within one customer account. Exact references can
        # support a bundle, while model scores prioritize which open invoices to try.
        choices = []
        for size in range(1, min(self.max_invoices, len(ranked)) + 1):
            for group in combinations(ranked, size):
                invoices = [tenant.open[row["invoice_id"]] for row, _ in group]
                if len({inv.customer for inv in invoices}) != 1:
                    continue
                expected = sum(available[inv.key] - min(inv.notice, available[inv.key])
                               for inv in invoices)
                if expected != payment:
                    continue
                score = sum(float(score) for _, score in group) / size
                choices.append((score, group))
        choices.sort(key=lambda item: (-item[0], tuple(row["invoice_id"] for row, _ in item[1])))
        choices = choices[:self.max_alternatives]
        if choices:
            proposals = [self._proposal(group, available, tenant, payment) for _, group in choices]
            base["recommended_allocations"] = proposals[0]
            base["alternative_allocations"] = proposals[1:]
            base["matching_scores"] = [round(float(score), 6) for score, _ in choices]
            base["unallocated_payment_amount_paise"] = 0
            base["recommendation_status"] = ("ambiguous match" if len(choices) > 1
                                             else "suggested match")
            base["explanation"] = ("Multiple exact cash combinations need accountant review" if len(choices) > 1
                                   else "Invoice balances and documented adjustments explain the payment")
            return base

        top_row, top_score = ranked[0]
        top_invoice = tenant.open[top_row["invoice_id"]]
        strong = (value(top_row, "exact_reference") == 1 or
                  value(top_row, "known_payer_match") == 1 or
                  (value(top_row, "name_similarity", -1) >= .9 and
                   top_score >= self.engine.threshold))
        if not strong:
            base["recommendation_status"] = "unmatched transaction"
            base["explanation"] = "No supported invoice allocation; retain payment as unallocated"
            return base
        payable = available[top_invoice.key] - min(top_invoice.notice, available[top_invoice.key])
        cash = min(payment, payable)
        if cash <= 0:
            return base
        base["recommended_allocations"] = [self._line(top_invoice, cash, available[top_invoice.key],
                                                        min(top_invoice.notice, available[top_invoice.key])
                                                        if cash == payable else 0, top_score)]
        base["matching_scores"] = [round(top_score, 6)]
        base["unallocated_payment_amount_paise"] = payment - cash
        base["recommendation_status"] = "suggested match"
        base["explanation"] = ("Partial payment; remaining invoice balance shown" if payment < payable else
                               "Overpayment or advance; retain excess cash as unallocated")
        return base

    @staticmethod
    def _line(invoice, cash, balance, adjustment, score):
        return dict(invoice_id=invoice.key, allocation_amount_paise=cash,
                    documented_adjustment_paise=adjustment,
                    remaining_invoice_balance_paise=balance-cash-adjustment,
                    matching_score=round(float(score), 6))

    def _proposal(self, group, available, tenant, payment):
        lines = []
        for row, score in group:
            inv = tenant.open[row["invoice_id"]]
            balance = available[inv.key]
            adjustment = min(inv.notice, balance)
            lines.append(self._line(inv, balance-adjustment, balance, adjustment, score))
        assert sum(line["allocation_amount_paise"] for line in lines) == payment
        return lines
