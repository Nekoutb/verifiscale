"""Category D: VAT (TVA)."""

from ..core import closing, control, finding, fmt, movement

CGI_VAT = "CGI 2025, value added tax (TVA)"


@control("D01", "D", "VAT collected matches taxable sales", f"{CGI_VAT}: rate", "high")
def d01_vat_collected(data, year):
    """Theoretical VAT on the period's sales (70) against the VAT collected (443).
    Exempt and export sales are not known here and must be explained."""
    tb = data.tb[year]
    sales = -movement(tb, ("70",)) or -closing(tb, ("70",))
    collected = -movement(tb, ("443",)) or -closing(tb, ("443",))
    expected = max(sales, 0.0) * data.rates["vat_rate"]
    gap = expected - collected
    if gap > data.rates["tolerance"] and sales > 0:
        return [
            finding(
                f"Sales {fmt(sales)} × {data.rates['vat_rate']:.2%} = {fmt(expected)} expected, "
                f"VAT collected (443) {fmt(collected)}; gap {fmt(gap)} (unless exempt or export "
                "sales explain it).",
                impact=gap,
                base=sales - collected / data.rates["vat_rate"],
                account_code="443",
            )
        ]
    return []


@control(
    "D02",
    "D",
    "Deductible VAT is consistent with purchases",
    f"{CGI_VAT}: right to deduct",
    "medium",
)
def d02_vat_deductible(data, year):
    tb = data.tb[year]
    purchases = movement(tb, ("60", "61", "62", "63", "21", "22", "23", "24"), exclude=("603",))
    deducted = movement(tb, ("445",)) or closing(tb, ("445",))
    ceiling = max(purchases, 0.0) * data.rates["vat_rate"]
    excess = deducted - ceiling
    if excess > data.rates["tolerance"]:
        return [
            finding(
                f"Deductible VAT (445) {fmt(deducted)} above {data.rates['vat_rate']:.2%} of "
                f"purchases and investments {fmt(purchases)} = {fmt(ceiling)}.",
                impact=excess,
                base=excess / data.rates["vat_rate"],
                account_code="445",
            )
        ]
    return []


@control("D03", "D", "VAT due is paid at year end", f"{CGI_VAT}: payment", "medium")
def d03_vat_unpaid(data, year):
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


@control("D04", "D", "VAT credit carried forward is justified", f"{CGI_VAT}: VAT credit", "low")
def d04_vat_credit(data, year):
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
