"""Build a seeded, single-currency receivables ledger using integer paise."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from random import Random

import pandas as pd


@dataclass(frozen=True)
class Sizes:
    businesses: int = 10
    customers: int = 500
    invoices: int = 10_000
    transactions: int = 12_000

    def __post_init__(self):
        if min(self.businesses, self.customers, self.invoices, self.transactions) < 1:
            raise ValueError("All sizes must be positive.")
        if self.customers < self.businesses:
            raise ValueError("Each business needs at least one customer.")


CITIES = ("Pune", "Surat", "Kochi", "Indore", "Mumbai", "Jaipur", "Chennai", "Rajkot")
NAMES = ("Aarna", "Kaveri", "Aravali", "Sahyadri", "Neel", "Veda", "Tara", "Malabar")
TRADES = ("Textiles", "Machine Tools", "Packaging", "Print Works", "Agro Supplies",
          "Ceramics", "Electricals", "Fabrication", "Spices", "Components")
SUFFIXES = ("Industries", "Enterprises", "Trading Co", "Private Limited")
ALLOCATION_COLUMNS = [
    "transaction_id", "invoice_id", "allocated_paise", "tds_paise", "tds_document",
    "credit_note_paise", "credit_note_document", "payment_scenario", "name_quality",
    "reference_quality", "association_source",
]


def make_registers(rng, sizes):
    businesses, customers, invoices = [], [], []
    for i in range(sizes.businesses):
        city = rng.choice(CITIES)
        businesses.append(dict(business_id=f"B{i+1:04}", city=city,
                               business_name=f"{rng.choice(NAMES)} {rng.choice(TRADES)} {city}"))
    owners = defaultdict(list)
    for i in range(sizes.customers):
        business = businesses[i % len(businesses)]["business_id"]
        name = f"{rng.choice(NAMES)} {rng.choice(TRADES)} {rng.choice(SUFFIXES)}"
        customer = dict(customer_id=f"C{i+1:06}", business_id=business, customer_name=name)
        customers.append(customer)
        owners[business].append(customer)

    start = date(2025, 4, 1)
    for i in range(sizes.invoices):
        business = businesses[i % len(businesses)]["business_id"]
        cohort = i // len(businesses)
        # Two customers in a tenant can owe the same amount on the same date.
        # Leave the second invoice open so it is a credible alternative.
        twin = cohort < 2 and len(owners[business]) >= 2
        if twin:
            customer = owners[business][cohort]
            issued, amount = start, 2_360_000
        else:
            customer = rng.choice(owners[business])
            issued = start + timedelta(days=rng.randrange(365))
            amount = rng.randint(5_000, 350_000) * 100 + rng.choice((0, 0, 0, 25, 50, 75))
        invoices.append(dict(
            invoice_id=f"INV-{i+1:07}", business_id=business, customer_id=customer["customer_id"],
            invoice_date=issued, due_date=issued + timedelta(days=rng.choice((15, 30, 45, 60))),
            invoice_amount_paise=amount, outstanding_amount_paise=amount,
        ))
    return businesses, customers, invoices, owners


def statement_text(rng, method, name, invoice_ids, opaque):
    if opaque:
        return "INWARD CREDIT", "missing", "missing"
    quality = rng.choices(["full", "abbreviated", "misspelled"], [65, 20, 15])[0]
    if quality == "abbreviated":
        words = name.split()
        name = " ".join([words[0], *(word[0] for word in words[1:])])
    elif quality == "misspelled":
        name = name[0] + name[2:]
    ref_quality = rng.choices(["complete", "missing", "incomplete", "incorrect"], [54, 28, 10, 8])[0]
    ref = " ".join(invoice_ids)
    if ref_quality == "missing":
        ref = ""
    elif ref_quality == "incorrect":
        ref = invoice_ids[0] + "9"
    elif ref_quality == "incomplete":
        ref = invoice_ids[0][:-2]
    return f"{method}/{name} {ref}".rstrip(), quality, ref_quality


def generate(seed=42, sizes=Sizes(), *, ledger_events=None):
    rng = Random(seed)
    businesses, customers, invoices, owners = make_registers(rng, sizes)
    names = {c["customer_id"]: c["customer_name"] for c in customers}
    bank, allocations = [], []

    def bank_row(business, day, amount, method, description):
        row = dict(transaction_id=f"TX-{rng.getrandbits(96):024X}", business_id=business,
                   transaction_date=day, transaction_description=description,
                   payment_amount_paise=amount, payment_method=method,
                   transaction_reference=f"{rng.getrandbits(80):020X}")
        bank.append(row)
        return row

    def receipt(group, amounts, scenario, day, opaque=False):
        first = group[0]
        method = "Razorpay" if scenario == "gateway" else rng.choice(("NEFT", "RTGS", "IMPS", "UPI"))
        if method == "RTGS" and sum(amounts) < 20_000_000:
            method = "NEFT"
        description, name_quality, ref_quality = statement_text(
            rng, method, names[first["customer_id"]], [i["invoice_id"] for i in group], opaque)
        if method == "Razorpay":
            description, name_quality, ref_quality = "RAZORPAY COLLECTION", "missing", "missing"
        row = bank_row(first["business_id"], day, sum(amounts), method, description)
        for inv, cash in zip(group, amounts, strict=True):
            adjustment = inv["outstanding_amount_paise"] - cash
            tds = adjustment if scenario == "tds" else 0
            credit = adjustment if scenario == "credit_note" else 0
            inv["outstanding_amount_paise"] -= cash + tds + credit
            if ledger_events is not None:
                # Simulate operational documents at source, independent of the label export.
                if tds or credit:
                    notice_day = max(inv["invoice_date"], day - timedelta(days=3))
                    ledger_events.append(dict(
                        business_id=inv["business_id"], invoice_id=inv["invoice_id"],
                        recorded_date=notice_day, kind="adjustment_notice",
                        cash_paise=0, adjustment_paise=tds + credit, payment_date=None))
                ledger_events.append(dict(
                    business_id=inv["business_id"], invoice_id=inv["invoice_id"],
                    recorded_date=day, kind="verified_posting", cash_paise=cash,
                    adjustment_paise=tds + credit, payment_date=day))
            allocations.append((row["transaction_id"], inv["invoice_id"], cash, tds,
                                f"TDS-{inv['invoice_id']}" if tds else "", credit,
                                f"CN-{inv['invoice_id']}" if credit else "", scenario,
                                name_quality, ref_quality,
                                "razorpay_metadata" if method == "Razorpay" else "synthetic_ledger"))

    target = max(1, sizes.transactions * 92 // 100)
    by_customer = defaultdict(list)
    for idx, inv in enumerate(invoices):
        twin = idx < 2 * sizes.businesses and len(owners[inv["business_id"]]) >= 2
        if twin:
            if idx < sizes.businesses and len(bank) < target:
                receipt([inv], [inv["invoice_amount_paise"]], "ambiguous",
                        inv["invoice_date"] + timedelta(days=10), opaque=True)
        else:
            by_customer[inv["customer_id"]].append(inv)

    groups = list(by_customer.values())
    rng.shuffle(groups)
    for group in groups:
        group.sort(key=lambda inv: inv["invoice_date"], reverse=True)
        while group and len(bank) < target:
            inv = group.pop()
            scenario = rng.choices(
                ["full", "partial", "instalments", "bundle", "tds", "credit_note", "gateway", "open"],
                [34, 13, 18, 10, 7, 5, 8, 5])[0]
            if scenario == "open":
                continue
            selected = [inv]
            if scenario == "bundle" and group:
                selected.append(group.pop())
            elif scenario == "bundle" or (scenario == "instalments" and len(bank) + 2 > target):
                scenario = "full"
            day = max(max(i["invoice_date"] for i in selected),
                      max(i["due_date"] for i in selected) + timedelta(days=rng.randint(-14, 55)))
            amount = inv["invoice_amount_paise"]
            amounts = [i["invoice_amount_paise"] for i in selected]
            if scenario in ("partial", "instalments"):
                amounts = [amount * rng.randint(20, 75) // 100]
            elif scenario == "tds":
                amounts = [amount - amount // 50]
            elif scenario == "credit_note":
                amounts = [amount - amount // 10]
            receipt(selected, amounts, scenario, day)
            if scenario == "instalments":
                receipt(selected, [amount - amounts[0]], scenario, day + timedelta(days=rng.randint(1, 20)))

    genuine = bank.copy()
    for _ in range(min(sizes.transactions - len(bank), sizes.transactions // 40)):
        if genuine:
            bank.append(dict(rng.choice(genuine), transaction_id=f"TX-{rng.getrandbits(96):024X}"))
    while len(bank) < sizes.transactions:
        bank_row(rng.choice(businesses)["business_id"], date(2025, 4, 1) + timedelta(days=rng.randrange(365)),
                 rng.randint(100, 250_000) * 100, "NEFT",
                 rng.choice(("OWN ACCOUNT TRANSFER", "SUPPLIER REFUND", "INWARD CREDIT")))
    bank.sort(key=lambda row: (row["transaction_date"], row["transaction_id"]))
    return dict(businesses=pd.DataFrame(businesses), customers=pd.DataFrame(customers),
                invoices=pd.DataFrame(invoices), bank_transactions=pd.DataFrame(bank),
                payment_allocations=pd.DataFrame(allocations, columns=ALLOCATION_COLUMNS))
