"""Category D: VAT (TVA)."""

from ..core import closing, control, finding, fmt


@control("D3", "D", "VAT due is paid at year end", "CGI art. 134-2", "high")
def d3_vat_unpaid(data, year):
    """All VAT invoiced must be paid over: VAT payable still due at year end."""
    due = -closing(data.tb[year], ("4441",))
    if due > data.rates["tolerance"]:
        return [
            finding(
                f"VAT payable (4441) still due at year end: {fmt(due)}.",
                base=due,
                account_code="4441",
            )
        ]
    return []


@control("D11", "D", "VAT credit carried forward is justified", "CGI art. 149", "medium")
def d11_vat_credit(data, year):
    """A VAT credit carried forward must be backed by refund claims and invoices."""
    credit = closing(data.tb[year], ("4449",))
    if credit > data.rates["tolerance"]:
        return [
            finding(
                f"VAT credit carried forward (4449): {fmt(credit)}; check the "
                "refund claims and the supporting invoices.",
                account_code="4449",
            )
        ]
    return []
