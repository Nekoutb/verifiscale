"""Category B: valuation (stocks, fixed assets, depreciation) and SIG."""

from ..core import closing, control, finding, fmt, movement, top, turnover
from ..rates import max_depreciation_rate

SYSCOHADA = "AUDCIF / SYSCOHADA Révisé"


@control("B01", "B", "Stock accounts have no credit balance", f"{SYSCOHADA}, class 3", "high")
def b01_negative_stock(data, year):
    wrong = [
        (r["account_code"], r["closing_credit"] - r["closing_debit"])
        for r in data.tb[year]
        if r["account_code"].startswith("3")
        and not r["account_code"].startswith("39")  # depreciation of stocks is a credit
        and r["closing_credit"] - r["closing_debit"] > data.rates["tolerance"]
    ]
    if wrong:
        return [
            finding(
                "Negative stock: " + top(f"{c}: {fmt(b)}" for c, b in wrong),
                base=sum(b for _c, b in wrong),
            )
        ]
    return []


def _fa_by_prefix(fa, prefixes):
    return [r for r in fa if r["account_code"].startswith(prefixes)]


@control(
    "B02",
    "B",
    "Fixed-asset register gross value matches the trial balance",
    f"{SYSCOHADA}, classes 21-24",
    "medium",
    needs=("tb", "fa"),
)
def b02_fa_gross(data, year):
    prefixes = ("21", "22", "23", "24")
    register = sum(r["gross_value"] for r in _fa_by_prefix(data.fa[year], prefixes))
    ledger = closing(data.tb[year], prefixes)
    if abs(register - ledger) > data.rates["tolerance"]:
        return [
            finding(
                f"Register gross value {fmt(register)} ≠ trial balance accounts 21-24 "
                f"{fmt(ledger)} "
                f"(difference {fmt(register - ledger)}).",
                base=abs(register - ledger),
            )
        ]
    return []


@control(
    "B03",
    "B",
    "Accumulated depreciation matches the trial balance",
    f"{SYSCOHADA}, account 28",
    "medium",
    needs=("tb", "fa"),
)
def b03_fa_depreciation(data, year):
    register = sum(r["accumulated_depreciation"] for r in data.fa[year])
    ledger = -closing(data.tb[year], ("28",))
    if abs(register - ledger) > data.rates["tolerance"]:
        return [
            finding(
                f"Register accumulated depreciation {fmt(register)} ≠ account 28 {fmt(ledger)}.",
                base=abs(register - ledger),
            )
        ]
    return []


@control(
    "B04",
    "B",
    "Depreciation charge matches the register",
    f"{SYSCOHADA}, account 681",
    "medium",
    needs=("tb", "fa"),
)
def b04_depreciation_charge(data, year):
    register = sum(r["depreciation_year"] for r in data.fa[year])
    ledger = closing(data.tb[year], ("681",))
    if abs(register - ledger) > data.rates["tolerance"]:
        excess = ledger - register
        impact = max(excess, 0.0) * data.rates["is_rate"]
        return [
            finding(
                f"Depreciation booked (681) {fmt(ledger)} ≠ register {fmt(register)}. "
                "Depreciation booked above the register is not deductible.",
                impact=impact,
                base=abs(excess),
                account_code="681",
            )
        ]
    return []


@control(
    "B05",
    "B",
    "No asset is depreciated beyond its value",
    f"{SYSCOHADA}, fixed assets",
    "medium",
    needs=("fa",),
)
def b05_over_depreciated(data, year):
    over = [
        r
        for r in data.fa[year]
        if r["accumulated_depreciation"] - r["gross_value"] > data.rates["tolerance"]
    ]
    if over:
        excess = sum(r["accumulated_depreciation"] - r["gross_value"] for r in over)
        return [
            finding(
                "Over-depreciated assets: "
                + top(
                    f"{r.get('asset_code') or r['name']}: {fmt(r['accumulated_depreciation'])} "
                    f"> {fmt(r['gross_value'])}"
                    for r in over
                ),
                impact=excess * data.rates["is_rate"],
                base=excess,
            )
        ]
    return []


@control(
    "B06",
    "B",
    "Depreciation rates do not exceed the allowed rates",
    "CGI: deductible depreciation (rates to confirm)",
    "medium",
    needs=("fa",),
)
def b06_depreciation_rates(data, year):
    results = []
    for r in data.fa[year]:
        allowed = max_depreciation_rate(data.rates, r["account_code"])
        if allowed is None or not r["gross_value"]:
            continue
        max_charge = r["gross_value"] * allowed
        excess = r["depreciation_year"] - max_charge
        if excess > data.rates["tolerance"]:
            label = r.get("asset_code") or r["name"]
            if allowed == 0:
                text = (
                    f"{label} ({r['account_code']}): land is not depreciable, "
                    f"charge {fmt(r['depreciation_year'])}."
                )
            else:
                text = (
                    f"{label} ({r['account_code']}): charge {fmt(r['depreciation_year'])} "
                    f"above {allowed:.0%} of {fmt(r['gross_value'])} = {fmt(max_charge)}."
                )
            results.append(
                finding(
                    text,
                    impact=excess * data.rates["is_rate"],
                    base=excess,
                    account_code=r["account_code"],
                )
            )
    return results


@control(
    "B07",
    "B",
    "Bank accounts with a credit balance are overdrafts",
    f"{SYSCOHADA}, accounts 52 and 565",
    "low",
)
def b07_bank_overdraft(data, year):
    over = [
        (r["account_code"], r["closing_credit"] - r["closing_debit"])
        for r in data.tb[year]
        if r["account_code"].startswith("52")
        and r["closing_credit"] - r["closing_debit"] > data.rates["tolerance"]
    ]
    if over:
        return [
            finding(
                "Bank credit balances to reclassify as overdrafts (565): "
                + top(f"{c}: {fmt(b)}" for c, b in over)
            )
        ]
    return []


@control("B08", "B", "Intermediate management balances (SIG)", f"{SYSCOHADA}, SIG", "info")
def b08_sig(data, year):
    """Summary of the SIG; flags a negative gross operating surplus (EBE)."""
    tb = data.tb[year]
    sales = turnover(tb)
    goods_margin = -closing(tb, ("701",)) - closing(tb, ("601", "6031"))
    production = -closing(tb, ("702", "703", "704", "705", "706", "73", "72"))
    consumption = closing(tb, ("602", "6032", "604", "605", "608", "61", "62", "63"))
    value_added = goods_margin + production - consumption
    staff = closing(tb, ("66",))
    taxes = closing(tb, ("64",))
    subsidies = -closing(tb, ("71",))
    ebe = value_added + subsidies - taxes - staff
    operating = (
        ebe - closing(tb, ("68", "69")) + (-closing(tb, ("75", "78", "79"))) - closing(tb, ("65",))
    )
    text = (
        f"Turnover {fmt(sales)}; value added {fmt(value_added)}; EBE {fmt(ebe)}; "
        f"operating result {fmt(operating)}; movement of the year on class 6 "
        f"{fmt(movement(tb, ('6',)))}."
    )
    return [finding(text, severity="low" if ebe < 0 else "info")]
