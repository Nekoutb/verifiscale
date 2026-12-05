"""Category F: supplier invoices against the ledger (F11-F13).

The per-invoice mention checks (F1-F10, F14, F-X1) live in
``engine/invoice_checks.py`` so that the invoice form shows them too. The
checks here need the general ledger or the trial balance. F15 (contracts for
invoices over 1 M) is not automated in the catalogue.
"""

import re
from collections import defaultdict

from .. import rates as rates_mod
from ..core import control, finding, fmt, top
from ..invoice_checks import invoice_total
from .cat_a import is_rate

# F11: words of a description that make it a running expense, not an asset,
# even when an asset keyword appears ("fournitures de bureau", "abonnement
# logiciel", "location véhicule", "entretien climatiseur"...).
EXPENSE_WORDS = re.compile(
    r"fourniture|abonnement|subscription|location|loyer|rent|entretien|maintenance|"
    r"r[ée]paration|repair|consommable|consumable|communication|prestation|service|"
    r"frais|mensuel|monthly|carburant|fuel|recharge|forfait|gardiennage|surveillance|"
    r"nettoyage|cleaning|honoraire|fees|assurance|insurance|publicit|advertising|"
    r"formation|training|commission|transit|manutention|livraison|delivery|redevance|"
    r"h[ée]bergement|assistance",
    re.IGNORECASE,
)
INVOICE_ACCOUNT_CLASSES = ("2", "3", "6")
# Purchases of goods for resale, raw materials and packaging: what a trader
# buys to sell reads like an asset (a hardware dealer buys pumps, tiles and
# paint), so the description says nothing about the booking.
STOCK_PURCHASE_ACCOUNTS = ("601", "602", "608")


def _entries(data):
    """GL lines of every year, by entry reference."""
    entries = defaultdict(list)
    for lines in data.gl.values():
        for r in lines:
            if r.get("entry_ref"):
                entries[r["entry_ref"].strip()].append(r)
    return entries


def _label(inv):
    return (
        f"{inv.get('supplier_name') or '?'} n° {inv.get('invoice_number') or '?'} "
        f"of {inv.get('invoice_date') or '?'}"
    )


@control(
    "F11",
    "F",
    "Invoices are booked to an account matching their nature",
    "SYSCOHADA art. 17.5",
    "medium",
    needs=("invoices",),
)
def f11_account_nature(data, year):
    """For each invoice whose account is captured: (1) the account is an
    asset, stock or expense account; (2) an asset (by its description, CGI
    art. 7 categories) of the small-equipment limit or more is not expensed in
    class 6; (3) when the entry is found in the ledger, the account is one of
    the entry's accounts. The description test is keyword-based; it skips
    descriptions of running expenses (supplies, rentals, maintenance,
    security, fees...) and purchases for resale or production (601, 602,
    608), where the goods traded can be anything."""
    limit = data.rates["small_equipment_limit"]
    entries = _entries(data)
    results = []
    for inv in data.invoices[year]:
        account = (inv.get("account_code") or "").strip()
        if not account:
            continue
        untaxed = inv.get("amount_untaxed") or 0.0
        issues = []
        if not account.startswith(INVOICE_ACCOUNT_CLASSES):
            issues.append(f"booked to {account}, not an asset, stock or expense account")
        description = inv.get("description") or ""
        expensed = account.startswith("6") and not account.startswith(STOCK_PURCHASE_ACCOUNTS)
        if expensed and untaxed >= limit and not EXPENSE_WORDS.search(description):
            cat = rates_mod.classify_asset(description, "", untaxed, data.rates)
            if cat not in (rates_mod.OTHER, rates_mod.SMALL_TOOLS):
                issues.append(
                    f"'{description}' is {cat.label.lower()} of {fmt(untaxed)} (limit "
                    f"{fmt(limit)}): to capitalise in class 2, not expense in {account}"
                )
        lines = entries.get((inv.get("entry_ref") or "").strip(), [])
        booked = {r["account_code"] for r in lines if r["debit"]}
        if lines and booked and not any(code.startswith(account) for code in booked):
            issues.append(
                f"entry {inv['entry_ref']} debits {', '.join(sorted(booked))}, not {account}"
            )
        if issues:
            results.append(
                finding(
                    f"{_label(inv)}: " + "; ".join(issues) + ".",
                    base=untaxed,
                    account_code=account,
                )
            )
    return results


@control(
    "F12",
    "F",
    "Captured invoices are traced to their ledger entry",
    "SYSCOHADA art. 17.3",
    "high",
    needs=("invoices",),
)
def f12_invoice_entry(data, year):
    """Each invoice with an entry reference is found in the general ledger
    (any year of the case) and the entry credits the supplier (40) for the
    invoice total. Invoices without an entry reference are not traced, and the
    reverse direction (every ledger entry backed by a document) is A2: the
    captured invoices are usually a sample."""
    if not any(data.gl.values()):
        return []
    entries = _entries(data)
    tol = data.rates["tolerance"]
    results = []
    for inv in data.invoices[year]:
        ref = (inv.get("entry_ref") or "").strip()
        if not ref:
            continue
        total = invoice_total(inv)
        lines = entries.get(ref)
        if not lines:
            results.append(
                finding(
                    f"{_label(inv)}: entry {ref} not found in the general ledger.",
                    base=total,
                )
            )
            continue
        credited = sum(
            r["credit"] - r["debit"] for r in lines if r["account_code"].startswith("40")
        )
        if credited and abs(credited - total) > tol:
            results.append(
                finding(
                    f"{_label(inv)}: entry {ref} credits the supplier {fmt(credited)}, invoice "
                    f"total {fmt(total)}.",
                    base=abs(credited - total),
                    account_code="40",
                )
            )
    return results


@control(
    "F13",
    "F",
    "Invoices from the cash-payment limit are not settled in cash",
    "CGI art. 7-A-3",
    "high",
    needs=("invoices",),
)
def f13_cash_settlement(data, year):
    """An invoice of 100,000 XAF or more settled in cash is not deductible
    from the income tax base. Cash settlement is the payment method on the
    invoice, or ledger credits on cash (57) in the invoice's entry or labelled
    with its number, which also catches a payment split in several amounts
    below the limit. Impact: income tax on the untaxed amount, except where a
    single cash line reaches the limit: C4 already counts it then. The VAT
    effect is F9."""
    limit = data.rates["cash_payment_limit"]
    entries = _entries(data)
    cash_lines = [
        r for lines in data.gl.values() for r in lines if r["account_code"].startswith("57")
    ]
    rate = is_rate(data, year)
    results = []
    for inv in data.invoices[year]:
        total = invoice_total(inv)
        if total < limit:
            continue
        number = (inv.get("invoice_number") or "").strip()
        ref = (inv.get("entry_ref") or "").strip()
        paid = [
            r for r in entries.get(ref, []) if r["account_code"].startswith("57") and r["credit"]
        ]
        if len(number) >= 3:
            pattern = re.compile(rf"(?<![\w-]){re.escape(number)}(?![\w-])", re.IGNORECASE)
            seen = {id(r) for r in paid}
            paid += [
                r
                for r in cash_lines
                if r["credit"] and id(r) not in seen and pattern.search(r.get("label") or "")
            ]
        cash = sum(r["credit"] for r in paid)
        if inv.get("payment_method") != "cash" and cash < limit:
            continue
        in_c4 = any(r["credit"] >= limit for r in paid)
        evidence = f"{_label(inv)}, total {fmt(total)}: "
        if paid:
            evidence += f"{len(paid)} cash payment(s) for {fmt(cash)} in the ledger: " + top(
                f"{r['date']} {fmt(r['credit'])}" for r in paid
            )
        else:
            evidence += "paid in cash according to the invoice"
        if paid and not in_c4:
            evidence += " (split below the limit)"
        evidence += "." + (" Income tax counted under C4." if in_c4 else "")
        untaxed = inv.get("amount_untaxed") or 0.0
        results.append(
            finding(
                evidence,
                impact=0.0 if in_c4 else untaxed * rate,
                base=untaxed,
                account_code="57",
            )
        )
    return results
