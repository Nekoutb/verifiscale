"""Supplier invoice content and form checks (catalogue category F).

Pure Python. Each missing or wrong mention is tagged with the catalogue
control it breaks (CGI art. 150 (5)); the controls F1, F2, F4, F5 and F-X1
report them. The VAT of an irregular invoice is not deductible: it is the
impact, counted once per invoice under the first control it fails.
"""

import re

from .core import control, finding, fmt

NIU_RE = re.compile(r"^[A-Z]\d{12}[A-Z]$")
LEGAL_REF = "CGI art. 150 (5)"


def invoice_issues(inv, rates, others=()):
    """Return ``[(control code, issue)]`` for one invoice dict (empty when compliant)."""
    issues = []
    niu = (inv.get("supplier_niu") or "").replace(" ", "").upper()
    if not niu:
        issues.append(("F1", "Supplier NIU missing"))
    elif not NIU_RE.match(niu):
        issues.append(("F1", f"Supplier NIU {niu} is not valid"))
    if not (inv.get("supplier_name") or "").strip():
        issues.append(("F2", "Supplier name missing"))
    if not (inv.get("invoice_number") or "").strip():
        issues.append(("F2", "Invoice number missing"))
    if not inv.get("invoice_date"):
        issues.append(("F2", "Invoice date missing"))
    if not (inv.get("description") or "").strip():
        issues.append(("F4", "Description of goods or services missing"))
    untaxed = inv.get("amount_untaxed") or 0.0
    vat = inv.get("amount_vat") or 0.0
    total = inv.get("amount_total") or 0.0
    tol = rates["tolerance"]
    if not untaxed:
        issues.append(("F5", "Amount before tax missing"))
    if total and abs(untaxed + vat - total) > tol:
        issues.append(("F5", f"Total {fmt(total)} ≠ untaxed {fmt(untaxed)} + VAT {fmt(vat)}"))
    if vat and untaxed and abs(vat - untaxed * rates["vat_rate"]) > max(tol, untaxed * 0.001):
        issues.append(
            (
                "F5",
                f"VAT {fmt(vat)} ≠ {rates['vat_rate']:.2%} of {fmt(untaxed)} "
                f"= {fmt(untaxed * rates['vat_rate'])}",
            )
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
        issues.append(("F-X1", "Duplicate invoice number for this supplier"))
    return issues


def check_invoice(inv, rates, others=()):
    """Return the list of issues of one invoice dict (empty when compliant)."""
    return [text for _code, text in invoice_issues(inv, rates, others)]


def _invoice_control(code, title, legal_ref, severity, doc):
    def check(data, year):
        invoices = data.invoices[year]
        results = []
        for inv in invoices:
            issues = invoice_issues(inv, data.rates, invoices)
            mine = [text for c, text in issues if c == code]
            if not mine:
                continue
            first = issues[0][0]
            note = "" if first == code else f" VAT counted under {first}."
            results.append(
                finding(
                    f"{inv.get('supplier_name') or '?'} n° {inv.get('invoice_number') or '?'} "
                    f"of {inv.get('invoice_date') or '?'}: " + "; ".join(mine) + "." + note,
                    impact=(inv.get("amount_vat") or 0.0) if first == code else 0.0,
                    base=inv.get("amount_untaxed") or 0.0,
                )
            )
        return results

    check.__name__ = f"{code.lower().replace('-', '_')}_invoices"
    check.__doc__ = doc
    return control(code, "F", title, legal_ref, severity, needs=("invoices",))(check)


f1_invoices = _invoice_control(
    "F1",
    "Supplier invoices carry a valid supplier NIU",
    LEGAL_REF,
    "critical",
    "The supplier NIU is present and well formed (the client NIU is not captured yet).",
)
f2_invoices = _invoice_control(
    "F2",
    "Supplier invoices carry the supplier name, number and date",
    LEGAL_REF,
    "high",
    "Supplier name, invoice number and date are present (address and RCCM are not captured yet).",
)
f4_invoices = _invoice_control(
    "F4",
    "Supplier invoices describe the goods or services",
    LEGAL_REF,
    "medium",
    "The nature and detail of the transaction are given.",
)
f5_invoices = _invoice_control(
    "F5",
    "Supplier invoices show the untaxed amount, VAT and total",
    LEGAL_REF,
    "high",
    "Untaxed amount present, total = untaxed + VAT, VAT at the legal rate.",
)
f_x1_invoices = _invoice_control(
    "F-X1",
    "Supplier invoice numbers are not duplicated",
    "CGI art. 150 (5); LPF art. L 8 bis",
    "medium",
    "Two invoices of one supplier with the same number. Not in the 143-control "
    "catalogue (engine-only check).",
)
