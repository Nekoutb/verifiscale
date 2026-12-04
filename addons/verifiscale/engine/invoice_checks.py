"""Supplier invoice content and form checks (CGI art. 150, LPF L 8 bis).

Pure Python. The list of mandatory mentions is PROVISIONAL, to align with the
current VerifiScale checks.
"""

import re

from .core import control, finding, fmt

NIU_RE = re.compile(r"^[A-Z]\d{12}[A-Z]$")
LEGAL_REF = "CGI 2025 art. 150; LPF art. L 8 bis: invoice mentions"


def check_invoice(inv, rates, others=()):
    """Return the list of issues of one invoice dict (empty when compliant)."""
    issues = []
    niu = (inv.get("supplier_niu") or "").replace(" ", "").upper()
    if not niu:
        issues.append("Supplier NIU missing")
    elif not NIU_RE.match(niu):
        issues.append(f"Supplier NIU {niu} is not valid")
    if not (inv.get("supplier_name") or "").strip():
        issues.append("Supplier name missing")
    if not (inv.get("invoice_number") or "").strip():
        issues.append("Invoice number missing")
    if not inv.get("invoice_date"):
        issues.append("Invoice date missing")
    if not (inv.get("description") or "").strip():
        issues.append("Description of goods or services missing")
    untaxed = inv.get("amount_untaxed") or 0.0
    vat = inv.get("amount_vat") or 0.0
    total = inv.get("amount_total") or 0.0
    tol = rates["tolerance"]
    if not untaxed:
        issues.append("Amount before tax missing")
    if total and abs(untaxed + vat - total) > tol:
        issues.append(f"Total {fmt(total)} ≠ untaxed {fmt(untaxed)} + VAT {fmt(vat)}")
    if vat and untaxed and abs(vat - untaxed * rates["vat_rate"]) > max(tol, untaxed * 0.001):
        issues.append(
            f"VAT {fmt(vat)} ≠ {rates['vat_rate']:.2%} of {fmt(untaxed)} "
            f"= {fmt(untaxed * rates['vat_rate'])}"
        )
    key = (
        niu or (inv.get("supplier_name") or "").lower(),
        (inv.get("invoice_number") or "").strip(),
    )
    if key[1] and any(
        (
            o.get("supplier_niu") or (o.get("supplier_name") or "").lower(),
            (o.get("invoice_number") or "").strip(),
        )
        == key
        for o in others
        if o is not inv and o.get("id") != inv.get("id")
    ):
        issues.append("Duplicate invoice number for this supplier")
    return issues


@control(
    "D10",
    "D",
    "Supplier invoices carry the mandatory mentions",
    LEGAL_REF,
    "medium",
    needs=("invoices",),
)
def d10_invoices(data, year):
    """VAT on an irregular invoice cannot be deducted: the impact is that VAT."""
    invoices = data.invoices[year]
    results = []
    for inv in invoices:
        issues = check_invoice(inv, data.rates, invoices)
        if issues:
            results.append(
                finding(
                    f"{inv.get('supplier_name') or '?'} n° {inv.get('invoice_number') or '?'} "
                    f"of {inv.get('invoice_date') or '?'}: " + "; ".join(issues) + ".",
                    impact=inv.get("amount_vat") or 0.0,
                    base=inv.get("amount_untaxed") or 0.0,
                )
            )
    return results
