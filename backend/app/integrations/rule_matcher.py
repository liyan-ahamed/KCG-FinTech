"""Deterministic baseline reconciliation engine implementing the `Matcher` protocol.

Every score is a weighted sum of transparent factors and is a ranking heuristic, never a
probability. The engine may legitimately return no candidates (no_match): transactions are
never forced onto invoices.

Factors (weights sum to 1):
  reference      0.30  invoice number found in reference/narration, or a reference already
                       verified for this customer
  invoice_text   0.10  fuzzy similarity between invoice number and narration
  customer_name  0.20  customer name tokens found in narration / payer name
  amount         0.25  exact outstanding (1.0), partial payment (0.5), overpayment (0.3)
  date           0.05  booking date close to the due date
  history        0.10  narration resembles previously verified payments from the customer
"""

from datetime import date, datetime
from itertools import combinations
from uuid import UUID

from app.integrations import similarity as sim
from app.integrations.matching import (
    CandidateAllocation,
    CandidateInvoice,
    MatchCandidate,
    MatchInput,
    MatchResult,
)

MODEL_VERSION = "rule-based-v1"
WEIGHTS = {"reference": 0.30, "invoice_text": 0.10, "customer_name": 0.20, "amount": 0.25,
           "date": 0.05, "history": 0.10}
MIN_SCORE = 0.30
AMBIGUITY_MARGIN = 0.10
MAX_COMBINATION_INVOICES = 12
MAX_COMBINATION_SIZE = 3


def _day(value: datetime | date | None) -> date | None:
    if value is None:
        return None
    return value.date() if isinstance(value, datetime) else value


class RuleBasedMatcher:
    model_version = MODEL_VERSION

    def __init__(self, max_candidates: int = 5, date_window_days: int = 45):
        self.max_candidates = max_candidates
        self.date_window_days = date_window_days

    # -- per-invoice signals ------------------------------------------------------------
    def _signals(self, data: MatchInput, invoice: CandidateInvoice) -> dict:
        txn = data.transaction
        text = " ".join(filter(None, [txn.reference, txn.external_id, txn.description]))
        text_key = sim.alnum(text)
        number_key = sim.alnum(invoice.number)
        customer = next((c for c in data.customers if c.id == invoice.customer_id), None)
        history = [h for h in data.history if h.customer_id == invoice.customer_id]
        known_refs = {sim.alnum(h.transaction_reference) for h in history
                      if h.transaction_reference}
        reference_hit = bool(number_key and len(number_key) >= 3 and number_key in text_key)
        known_reference = bool(sim.alnum(txn.reference) and sim.alnum(txn.reference) in known_refs)
        name_text = " ".join(filter(None, [txn.description, txn.payer_name]))
        name_score = sim.name_similarity(customer.name, name_text) if customer else 0.0
        history_score = max((sim.ratio(sim.alnum(h.description), sim.alnum(txn.description))
                             for h in history if h.description and txn.description),
                            default=0.0)
        due = _day(invoice.due_date)
        booked = _day(txn.booked_at)
        days = abs((booked - due).days) if due and booked else None
        date_score = (max(0.0, 1 - days / self.date_window_days) if days is not None else 0.0)
        return {
            "reference_exact": reference_hit,
            "known_customer_reference": known_reference,
            "invoice_text_similarity": round(sim.partial_ratio(number_key, text_key), 3)
            if number_key else 0.0,
            "customer_name_similarity": round(name_score, 3),
            "history_similarity": round(history_score, 3),
            "days_from_due": days if days is not None else -1,
            "date_proximity": round(date_score, 3),
        }

    def _score(self, signals: dict, amount_component: float) -> float:
        reference = 1.0 if signals["reference_exact"] else (
            0.8 if signals["known_customer_reference"] else 0.0)
        score = (WEIGHTS["reference"] * reference
                 + WEIGHTS["invoice_text"] * (signals["invoice_text_similarity"]
                                              if signals["invoice_text_similarity"] >= 0.8 else 0)
                 + WEIGHTS["customer_name"] * (signals["customer_name_similarity"]
                                               if signals["customer_name_similarity"] >= 0.6
                                               else 0)
                 + WEIGHTS["amount"] * amount_component
                 + WEIGHTS["date"] * signals["date_proximity"]
                 + WEIGHTS["history"] * (signals["history_similarity"]
                                         if signals["history_similarity"] >= 0.7 else 0))
        return round(min(score, 1.0), 4)

    def recommend(self, data: MatchInput) -> MatchResult:
        amount = data.transaction.amount_paise
        results: list[MatchCandidate] = []
        if amount <= 0:
            return MatchResult(candidates=[], model_version=MODEL_VERSION, no_match=True)
        signals = {inv.id: self._signals(data, inv) for inv in data.candidates}
        for invoice in data.candidates:
            s = signals[invoice.id]
            if amount == invoice.outstanding_paise:
                amount_component, kind, allocate = 1.0, "exact_outstanding", amount
            elif amount < invoice.outstanding_paise:
                amount_component, kind, allocate = 0.5, "partial_payment", amount
            else:
                amount_component, kind = 0.3, "overpayment"
                allocate = invoice.outstanding_paise
            score = self._score(s, amount_component)
            identity = (s["reference_exact"] or s["known_customer_reference"]
                        or s["customer_name_similarity"] >= 0.6
                        or s["history_similarity"] >= 0.7)
            # Amount alone never identifies a payer; require at least one identity signal.
            if score < MIN_SCORE or not identity:
                continue
            factors = dict(s) | {"amount_match": kind, "allocated_paise": allocate,
                                 "unallocated_paise": amount - allocate,
                                 "engine": "rule_based", "score_type": "heuristic_rank"}
            results.append(MatchCandidate(
                invoice_ids=[invoice.id], score=score, factors=factors,
                allocations=[CandidateAllocation(invoice_id=invoice.id, amount_paise=allocate)]))
        results.extend(self._combinations(data, signals))
        results.sort(key=lambda c: (-c.score, len(c.invoice_ids)))
        results = results[: self.max_candidates]
        if len(results) >= 2 and results[0].score - results[1].score < AMBIGUITY_MARGIN:
            for candidate in results[:2]:
                candidate.factors["ambiguous"] = True
        return MatchResult(candidates=results, model_version=MODEL_VERSION,
                           no_match=not results)

    def _combinations(self, data: MatchInput, signals: dict) -> list[MatchCandidate]:
        """Several invoices of one customer whose outstanding balances sum exactly."""
        amount = data.transaction.amount_paise
        by_customer: dict[UUID, list[CandidateInvoice]] = {}
        for invoice in data.candidates:
            by_customer.setdefault(invoice.customer_id, []).append(invoice)
        found: list[MatchCandidate] = []
        for invoices in by_customer.values():
            invoices = sorted(invoices, key=lambda i: (i.due_date is None, i.due_date or 0,
                                                       i.number))[:MAX_COMBINATION_INVOICES]
            for size in range(2, MAX_COMBINATION_SIZE + 1):
                for combo in combinations(invoices, size):
                    if sum(i.outstanding_paise for i in combo) != amount:
                        continue
                    combo_signals = [signals[i.id] for i in combo]
                    name = max(s["customer_name_similarity"] for s in combo_signals)
                    history = max(s["history_similarity"] for s in combo_signals)
                    refs = sum(1 for s in combo_signals if s["reference_exact"])
                    if not (refs or name >= 0.6 or history >= 0.7):
                        continue
                    score = round(min(1.0, WEIGHTS["amount"]
                                      + WEIGHTS["reference"] * refs / size
                                      + WEIGHTS["customer_name"] * (name if name >= 0.6 else 0)
                                      + WEIGHTS["history"] * (history if history >= 0.7 else 0)
                                      + WEIGHTS["date"] * max(s["date_proximity"]
                                                              for s in combo_signals)), 4)
                    if score < MIN_SCORE:
                        continue
                    found.append(MatchCandidate(
                        invoice_ids=[i.id for i in combo], score=score,
                        factors={"amount_match": "combination_exact_sum",
                                 "invoice_count": size, "references_found": refs,
                                 "customer_name_similarity": round(name, 3),
                                 "history_similarity": round(history, 3),
                                 "unallocated_paise": 0, "engine": "rule_based",
                                 "score_type": "heuristic_rank"},
                        allocations=[CandidateAllocation(invoice_id=i.id,
                                                         amount_paise=i.outstanding_paise)
                                     for i in combo]))
        return found
