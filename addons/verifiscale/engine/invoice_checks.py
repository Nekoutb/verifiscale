"""Supplier invoice content and form checks (catalogue category F).

Pure Python. Each missing or wrong mention is tagged with the catalogue
control it breaks; the controls F1-F10, F14 and F-X1 report them. The VAT of
an irregular invoice is not deductible (CGI art. 143): it is the impact,
counted once per invoice under the first control it fails (catalogue order).

Two kinds of checks:

* **Legal mentions** (CGI art. 150 (5), LPF art. L 8 bis): supplier and
  customer NIU, supplier name, address and RCCM, invoice number and date,
  customer identity, description, amounts, DGI e-invoice reference. The
  invoice record is the transcription of the paper invoice, so an empty
  mention is a missing mention and is always flagged.
* **Context** (CGI art. 143): supplier regime and FCA status, payment method,
  VAT deduction date, exemption, import. These are facts the auditor
  establishes; an unknown value is never flagged, only a known bad one.

An **import** (``is_import``: invoice of a foreign supplier) is not issued
under the CGI: the supplier has no Cameroonian NIU or RCCM number, prints no
customer NIU and charges no Cameroonian VAT. These mentions are not required
on it. Its evidence is the customs declaration for goods (F14); an imported
service passes no customs (reverse-charge VAT: D25, special income tax: G14).
"""

import datetime
import re

from .core import control, finding, fmt

NIU_RE = re.compile(r"^[A-Z]\d{12}[A-Z]$")
LEGAL_REF = "CGI art. 150 (5)"

# Deduction right: VAT is deducted at the latest by the end of the second
# fiscal year after the year of the invoice (CGI art. 143 (2)).
VAT_DEDUCTION_YEARS = 2
# Invoices dated before this date are not checked for a DGI e-invoice
# reference (None: all invoices are). Rate key "e_invoicing_start".
E_INVOICING_START = None


def _text(inv, key):
    return (inv.get(key) or "").strip()


def _niu(value):
    return (value or "").replace(" ", "").upper()


def invoice_total(inv):
    """Total including VAT, from its parts when the total is not given."""
    return inv.get("amount_total") or (
        (inv.get("amount_untaxed") or 0.0) + (inv.get("amount_vat") or 0.0)
    )


def is_service_import(inv):
    """An import booked to a service or other expense account (61 and above):
    it passes no customs. Purchases (60), stock, assets and invoices without
    an account are treated as goods."""
    account = _text(inv, "account_code")
    return bool(inv.get("is_import")) and account.startswith("6") and not account.startswith("60")


def _mentions(inv, rates, taxpayer):
    """F1-F5: mentions required by CGI art. 150 (5). A foreign supplier
    (import) is not held to the Cameroonian identifiers: NIUs, RCCM number."""
    issues = []
    local = not inv.get("is_import")
    niu = _niu(inv.get("supplier_niu"))
    if local and not niu:
        issues.append(("F1", "Supplier NIU missing"))
    elif local and not NIU_RE.match(niu):
        issues.append(("F1", f"Supplier NIU {niu} is not valid"))
    customer_niu = _niu(inv.get("customer_niu"))
    if local and not customer_niu:
        issues.append(("F1", "Customer NIU missing"))
    elif customer_niu and not NIU_RE.match(customer_niu):
        issues.append(("F1", f"Customer NIU {customer_niu} is not valid"))
    if not _text(inv, "supplier_name"):
        issues.append(("F2", "Supplier name missing"))
    if not _text(inv, "supplier_address"):
        issues.append(("F2", "Supplier address missing"))
    if local and not _text(inv, "supplier_rccm"):
        issues.append(("F2", "Supplier RCCM number missing"))
    if not _text(inv, "invoice_number"):
        issues.append(("F2", "Invoice number missing"))
    if not inv.get("invoice_date"):
        issues.append(("F2", "Invoice date missing"))
    if not _text(inv, "customer_name"):
        issues.append(("F3", "Customer name missing"))
    own_niu = _niu((taxpayer or {}).get("niu"))
    if own_niu and NIU_RE.match(customer_niu) and customer_niu != own_niu:
        issues.append(
            ("F3", f"Invoice addressed to NIU {customer_niu}, not the audited taxpayer ({own_niu})")
        )
    if not _text(inv, "description"):
        issues.append(("F4", "Description of goods or services missing"))
    untaxed = inv.get("amount_untaxed") or 0.0
    vat = inv.get("amount_vat") or 0.0
    total = inv.get("amount_total") or 0.0
    tol = rates["tolerance"]
    if not untaxed:
        issues.append(("F5", "Amount before tax missing"))
    if total and abs(untaxed + vat - total) > tol:
        issues.append(("F5", f"Total {fmt(total)} ≠ untaxed {fmt(untaxed)} + VAT {fmt(vat)}"))
    # The VAT of an import is assessed by customs on the customs value plus
    # duties, not on the invoice amount.
    off_rate = abs(vat - untaxed * rates["vat_rate"]) > max(tol, untaxed * 0.001)
    if local and vat and untaxed and off_rate:
        issues.append(
            (
                "F5",
                f"VAT {fmt(vat)} ≠ {rates['vat_rate']:.2%} of {fmt(untaxed)} "
                f"= {fmt(untaxed * rates['vat_rate'])}",
            )
        )
    return issues


def _exemption_and_dgi(inv, rates):
    """F6 exemption mention, F7 DGI e-invoice reference."""
    issues = []
    if inv.get("vat_exempt"):
        if not inv.get("exempt_mention"):
            issues.append(("F6", "Exempt operation without the 'Exonéré' mention"))
        if inv.get("amount_vat"):
            issues.append(("F6", f"VAT {fmt(inv['amount_vat'])} charged on an exempt operation"))
    start = rates.get("e_invoicing_start", E_INVOICING_START)
    date = inv.get("invoice_date")
    in_scope = not start or not date or date >= start
    # Foreign invoices are not issued through the DGI system (see F14).
    if in_scope and not inv.get("is_import") and not _text(inv, "dgi_reference"):
        issues.append(("F7", "DGI e-invoice reference missing"))
    return issues


def _deductibility(inv, rates):
    """F8 supplier status, F9 cash payment, F10 deduction delay (CGI art. 143)."""
    issues = []
    vat = inv.get("amount_vat") or 0.0
    # A foreign supplier is neither in the FCA nor under a Cameroonian regime.
    local = not inv.get("is_import")
    if local and inv.get("supplier_fca_active") == "no":
        issues.append(("F8", "Supplier not active in the FCA at the invoice date"))
    regime = inv.get("supplier_regime")
    if local and regime in ("simplified", "other") and vat:
        label = "simplified" if regime == "simplified" else "non-actual"
        issues.append(("F8", f"VAT {fmt(vat)} invoiced by a supplier under the {label} regime"))
    limit = rates["cash_payment_limit"]
    total = invoice_total(inv)
    if inv.get("payment_method") == "cash" and total >= limit:
        issues.append(("F9", f"Paid in cash for {fmt(total)} (limit {fmt(limit)})"))
    date, deducted = inv.get("invoice_date"), inv.get("vat_deduction_date")
    if date and deducted:
        years = rates.get("vat_deduction_years", VAT_DEDUCTION_YEARS)
        deadline = datetime.date(date.year + years, 12, 31)
        if deducted < date.replace(day=1):
            issues.append(("F10", f"VAT deducted on {deducted}, before the invoice date"))
        elif deducted > deadline:
            issues.append(("F10", f"VAT deducted on {deducted}, after the deadline of {deadline}"))
    return issues


def _import(inv):
    """F14: customs mentions of imported goods."""
    if not inv.get("is_import") or is_service_import(inv):
        return []
    issues = []
    if not _text(inv, "customs_ref"):
        issues.append(("F14", "Import without customs declaration (DAU) reference"))
    if not _text(inv, "forwarder"):
        issues.append(("F14", "Import without forwarding agent"))
    if not inv.get("customs_value"):
        issues.append(("F14", "Import without customs value"))
    return issues


def _duplicate_key(inv):
    return (
        _niu(inv.get("supplier_niu")) or _text(inv, "supplier_name").lower(),
        _text(inv, "invoice_number"),
    )


def _same(inv, other):
    return other is inv or (inv.get("id") is not None and other.get("id") == inv.get("id"))


def _duplicate(inv, others):
    key = _duplicate_key(inv)
    if key[1] and any(_duplicate_key(o) == key for o in others if not _same(inv, o)):
        return [("F-X1", "Duplicate invoice number for this supplier")]
    return []


def _is_original(inv, others):
    """``inv`` is the first of the invoices sharing its supplier and number:
    its VAT is deductible once, the duplicates' is not."""
    key = _duplicate_key(inv)
    first = next((o for o in others if _duplicate_key(o) == key), inv)
    return _same(inv, first)


def invoice_issues(inv, rates, others=(), taxpayer=None):
    """Return ``[(control code, issue)]`` for one invoice dict (empty when
    compliant), in catalogue order. ``taxpayer`` (dict with ``niu``) enables
    the check that the invoice is addressed to the audited taxpayer."""
    return (
        _mentions(inv, rates, taxpayer)
        + _exemption_and_dgi(inv, rates)
        + _deductibility(inv, rates)
        + _import(inv)
        + _duplicate(inv, others)
    )


def check_invoice(inv, rates, others=(), taxpayer=None):
    """Return the list of issues of one invoice dict (empty when compliant)."""
    return [text for _code, text in invoice_issues(inv, rates, others, taxpayer)]


def _invoice_control(code, title, legal_ref, severity, doc):
    def check(data, year):
        invoices = data.invoices[year]
        results = []
        for inv in invoices:
            issues = invoice_issues(inv, data.rates, invoices, data.taxpayer)
            mine = [text for c, text in issues if c == code]
            if not mine:
                continue
            first = issues[0][0]
            counted = first == code
            note = "" if counted else f" VAT counted under {first}."
            if counted and code == "F-X1" and _is_original(inv, invoices):
                # One of the invoices is genuine: only its duplicates lose the VAT.
                counted, note = False, " First occurrence: VAT counted on the duplicate."
            results.append(
                finding(
                    f"{inv.get('supplier_name') or '?'} n° {inv.get('invoice_number') or '?'} "
                    f"of {inv.get('invoice_date') or '?'}: " + "; ".join(mine) + "." + note,
                    impact=(inv.get("amount_vat") or 0.0) if counted else 0.0,
                    base=inv.get("amount_untaxed") or 0.0,
                )
            )
        return results

    check.__name__ = f"{code.lower().replace('-', '_')}_invoices"
    check.__doc__ = doc
    return control(code, "F", title, legal_ref, severity, needs=("invoices",))(check)


f1_invoices = _invoice_control(
    "F1",
    "Supplier invoices carry valid supplier and customer NIUs",
    LEGAL_REF,
    "critical",
    "The supplier NIU and the customer NIU are present and well formed. A "
    "foreign supplier (import) has no NIU and is not checked.",
)
f2_invoices = _invoice_control(
    "F2",
    "Supplier invoices carry the supplier identity, number and date",
    LEGAL_REF,
    "high",
    "Supplier name, address and RCCM number, invoice number and date are "
    "present. The RCCM number is not required of a foreign supplier (import).",
)
f3_invoices = _invoice_control(
    "F3",
    "Supplier invoices identify the customer",
    LEGAL_REF,
    "high",
    "The customer name is present and, when the taxpayer's NIU is known, the "
    "customer NIU is the audited taxpayer's: VAT on an invoice addressed to "
    "someone else is not deductible. Customer names are not compared (spelling "
    "varies); the NIU is the identifier.",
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
f6_invoices = _invoice_control(
    "F6",
    "Exempt invoices carry the exemption mention",
    LEGAL_REF,
    "medium",
    "An invoice marked VAT exempt (or paid by the State) prints the mention "
    "'Exonéré' / 'Prise en charge État' and charges no VAT.",
)
f7_invoices = _invoice_control(
    "F7",
    "Supplier invoices are issued through the DGI e-invoicing system",
    "LPF art. L 8 bis",
    "critical",
    "The invoice carries the reference of the DGI electronic invoicing system. "
    "Imports (foreign suppliers) are excluded: their evidence is the customs "
    "declaration (F14). Invoices dated before the rate key e_invoicing_start, "
    "when set, are not checked.",
)
f8_invoices = _invoice_control(
    "F8",
    "Suppliers are active in the FCA and under the actual regime",
    "CGI art. 143",
    "critical",
    "VAT is deductible only on invoices of suppliers active in the file of "
    "active taxpayers (FCA) and under the actual regime. Only a supplier known "
    "to be inactive, or known to be under another regime while charging VAT, "
    "is flagged; an unknown status is not, nor is a foreign supplier (import).",
)
f9_invoices = _invoice_control(
    "F9",
    "Invoices from the cash-payment limit are not paid in cash",
    "CGI art. 143 (1)(d) + 8 bis (1)",
    "high",
    "An invoice of 100,000 XAF or more (including VAT) paid in cash: its VAT "
    "is not deductible. Uses the payment method captured on the invoice; the "
    "ledger cross-check and the income-tax effect are F13.",
)
f10_invoices = _invoice_control(
    "F10",
    "VAT is deducted within the legal period",
    "CGI art. 143 (2)",
    "high",
    "VAT deducted no earlier than the invoice month and no later than 31 "
    "December of the second year after the invoice year (rate key "
    "vat_deduction_years). Needs the deduction date on the invoice.",
)
f14_invoices = _invoice_control(
    "F14",
    "Import invoices carry the customs mentions",
    "Code douanes",
    "medium",
    "Imported goods give the customs declaration (DAU) reference, the "
    "forwarding agent and the customs value; the import VAT is deductible on "
    "the DAU only. An import booked to a service or other expense account "
    "(61 and above) passes no customs and is not checked here.",
)
f_x1_invoices = _invoice_control(
    "F-X1",
    "Supplier invoice numbers are not duplicated",
    "CGI art. 150 (5); LPF art. L 8 bis",
    "medium",
    "Two invoices of one supplier with the same number. Both are listed; the "
    "VAT is counted on the duplicates only, the first occurrence being the "
    "genuine invoice. Not in the 143-control catalogue (engine-only check).",
)
