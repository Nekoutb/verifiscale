"""Category G: cross-checks and consistency between accounts."""

from ..core import closing, control, finding, fmt, movement


@control("G8", "G", "VAT collected matches taxable sales", "Analyse", "medium")
def g8_vat_collected(data, year):
    """Theoretical VAT on the period's sales (70) against the VAT collected (443):
    the effective VAT rate on turnover. Exempt and export sales are not known
    here and must be explained."""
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
    "G2",
    "G",
    "Deductible VAT is consistent with purchases",
    "Cross-control",
    "high",
)
def g2_vat_deductible(data, year):
    """Deductible VAT (445) cannot exceed the VAT rate on purchases and
    investments of the period."""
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
