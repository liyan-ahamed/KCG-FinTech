"""Chronological candidate retrieval against tenant-scoped operational indexes."""
from bisect import bisect_left, insort
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from .features import (History, MISSING, NameCorpus, clean, description_parts, name_score,
                       pair_features, present)


def ordinal(value):
    if not present(value):
        raise ValueError("A date is required to establish eligibility.")
    return date.fromisoformat(str(value)[:10]).toordinal()


def paise(value):
    amount = int(value)
    if amount < 0 or amount != value:
        raise ValueError("Amounts must be nonnegative whole paise.")
    return amount


def identifier(value):
    return str(value).strip().casefold() if present(value) else ""


@dataclass
class Invoice:
    key: str
    customer: str
    name: str
    payer_id: str
    reference: str
    issued: int
    due: int | None
    balance: int
    notice: int = 0

    @property
    def due_key(self):
        return (self.due or self.issued, self.key)


def nearest(index, value, width):
    pos = bisect_left(index, (value,))
    return {key for _, key in index[max(0, pos-width):pos+width]}


def discard(index, entry):
    pos = bisect_left(index, entry)
    if pos >= len(index) or index[pos] != entry:
        raise ValueError("Inconsistent operational index.")
    index.pop(pos)


class Tenant:
    def __init__(self):
        self.timeline = []
        self.cursor = 0
        self.day = 0
        self.open = {}
        self.amounts = []
        self.dates = []
        self.refs = []
        self.adjusted = []
        self.by_customer = defaultdict(list)
        self.by_payer = defaultdict(set)
        self.names = {}
        self.corpus = None
        self.history = defaultdict(History)

    def issue(self, inv):
        if inv.balance == 0:
            return
        self.open[inv.key] = inv
        insort(self.amounts, (inv.balance, inv.key))
        insort(self.dates, inv.due_key)
        insort(self.refs, (inv.reference, inv.key))
        insort(self.by_customer[inv.customer], inv.due_key)
        if inv.payer_id:
            self.by_payer[inv.payer_id].add(inv.customer)
        if inv.customer not in self.names:
            self.names[inv.customer] = inv.name
            self.corpus = None

    def apply(self, event):
        inv = self.open.get(event.invoice_id)
        if inv is None:
            raise ValueError("Operational record targets an unissued or closed invoice.")
        cash, adjustment = paise(event.cash_paise), paise(event.adjustment_paise)
        if inv.notice:
            discard(self.adjusted, (inv.balance - inv.notice, inv.key))
        if event.kind == "adjustment_notice":
            inv.notice += adjustment
        elif event.kind == "verified_posting":
            paid = ordinal(event.payment_date)
            if not inv.issued <= paid <= ordinal(event.recorded_date):
                raise ValueError("Invalid verified payment chronology.")
            discard(self.amounts, (inv.balance, inv.key))
            inv.balance -= cash + adjustment
            inv.notice = max(0, inv.notice - adjustment)
            stats = self.history[inv.customer]
            stats.lines += 1
            stats.total_age += paid - inv.issued
            stats.total_cash += cash
            if inv.balance:
                insort(self.amounts, (inv.balance, inv.key))
            else:
                del self.open[inv.key]
                discard(self.dates, inv.due_key)
                discard(self.refs, (inv.reference, inv.key))
                discard(self.by_customer[inv.customer], inv.due_key)
        else:
            raise ValueError(f"Unknown ledger event {event.kind}")
        if not 0 <= inv.notice <= inv.balance:
            raise ValueError("Invalid outstanding balance or documented adjustment.")
        if inv.notice:
            insort(self.adjusted, (inv.balance - inv.notice, inv.key))

    def advance(self, day):
        if day < self.day:
            raise ValueError("Process transactions in date order within each business.")
        while self.cursor < len(self.timeline):
            available, kind, event = self.timeline[self.cursor]
            if available > day:
                break
            if kind == 0:
                self.issue(event)
            else:
                self.apply(event)
            self.cursor += 1
        self.day = day

    def pairs(self, tx, day):
        payer, refs = description_parts(tx.get("transaction_description"))
        payment = paise(tx["payment_amount_paise"]) if present(tx.get("payment_amount_paise")) else None
        payer_id = identifier(tx.get("payer_identifier"))
        if self.corpus is None:
            self.corpus = NameCorpus(self.names.values())
        cosines = self.corpus.similarities(payer)
        scores = {c: name_score(payer, name) for c, name in self.names.items()}
        ids = nearest(self.dates, day, 4)
        if payment is not None:
            ids.update(nearest(self.amounts, payment, 4))
            for index in (self.amounts, self.adjusted):
                pos = bisect_left(index, (payment,))
                while pos < len(index) and index[pos][0] == payment:
                    ids.add(index[pos][1])
                    pos += 1
        for ref in refs:
            pos = bisect_left(self.refs, (ref,))
            # Bound noisy prefix expansion, preserve every full reference match.
            while pos < len(self.refs) and self.refs[pos][0] == ref:
                ids.add(self.refs[pos][1])
                pos += 1
            ids.update(nearest(self.refs, ref, 4))
        ranked = sorted((c for c in scores if scores[c] >= 0.5 and self.by_customer[c]),
                        key=lambda c: (-scores[c], -cosines.get(self.names[c], 0), c))
        for customer in set(ranked[:3]) | self.by_payer.get(payer_id, set()):
            ids.update(nearest(self.by_customer[customer], day, 6))
        rows = []
        for key in sorted(ids):
            inv = self.open[key]
            features = pair_features(inv, day, payment, payer_id, refs, scores[inv.customer],
                                     cosines.get(inv.name, MISSING), self.history[inv.customer])
            rows.append(dict(business_id=tx["business_id"], transaction_id=tx["transaction_id"],
                             invoice_id=key, **features))
        return rows


class CandidatePipeline:
    """Replay ordered requests. Construct a fresh instance for a new replay."""
    def __init__(self, invoices, customers, events):
        self.tenants = defaultdict(Tenant)
        master = customers.set_index(["business_id", "customer_id"], verify_integrity=True)
        master = master.to_dict("index")
        if invoices.duplicated(["business_id", "invoice_id"]).any():
            raise ValueError("Duplicate invoice key.")
        for row in invoices.itertuples(index=False):
            customer = master[(row.business_id, row.customer_id)]
            ref = getattr(row, "invoice_reference", row.invoice_id)
            inv = Invoice(row.invoice_id, row.customer_id, clean(customer.get("customer_name")),
                          identifier(customer.get("payer_identifier")), clean(ref).replace(" ", ""),
                          ordinal(row.invoice_date), ordinal(row.due_date) if present(row.due_date) else None,
                          paise(row.invoice_amount_paise))
            self.tenants[row.business_id].timeline.append((inv.issued, 0, inv))
        for row in events.itertuples(index=False):
            # Date-only operational records become usable the following day.
            priority = 1 if row.kind == "adjustment_notice" else 2
            self.tenants[row.business_id].timeline.append((ordinal(row.recorded_date)+1, priority, row))
        for tenant in self.tenants.values():
            tenant.timeline.sort(key=lambda item: item[:2])

    def for_transaction(self, transaction):
        """Return numerical pair rows and the eligible pool size for this request."""
        business = transaction["business_id"]
        if not present(business) or not present(transaction["transaction_id"]):
            raise ValueError("Transaction and business identifiers are required.")
        day = ordinal(transaction["transaction_date"])
        tenant = self.tenants[business]
        tenant.advance(day)
        return tenant.pairs(transaction, day), len(tenant.open)
