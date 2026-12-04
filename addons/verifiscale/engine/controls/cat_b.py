"""Category B: valuation (stocks, fixed assets, depreciation) and SIG."""

from ..core import closing, control, finding, fmt, movement, top, turnover
from ..rates import depreciation_check

SYSCOHADA = "AUDCIF / SYSCOHADA Révisé"


@control("B-X1", "B", "Stock accounts have no credit balance", f"{SYSCOHADA}, class 3", "high")
def b_x1_negative_stock(data, year):
    """Not in the 143-control catalogue (engine-only check)."""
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
    "B-X2",
    "B",
    "Fixed-asset register gross value matches the trial balance",
    f"{SYSCOHADA}, classes 21-24",
    "medium",
    needs=("tb", "fa"),
)
def b_x2_fa_gross(data, year):
    """Not in the 143-control catalogue (engine-only check)."""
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
    "B4-1",
    "B",
    "Accumulated depreciation matches the trial balance",
    "SYSCOHADA art. 45 + 49",
    "high",
    needs=("tb", "fa"),
)
def b4_1_fa_depreciation(data, year):
    """Depreciation must be booked even without profit: the register and
    account 28 must agree."""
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
    "B4-2",
    "B",
    "Depreciation charge matches the register",
    "SYSCOHADA art. 45 + 49",
    "high",
    needs=("tb", "fa"),
)
def b4_2_depreciation_charge(data, year):
    """Depreciation must be booked even without profit: the charge of the year
    (681) must match the register."""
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
    "B-X3",
    "B",
    "No asset is depreciated beyond its value",
    f"{SYSCOHADA}, fixed assets",
    "medium",
    needs=("fa",),
)
def b_x3_over_depreciated(data, year):
    """Not in the 143-control catalogue (engine-only check)."""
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
    "B-X4",
    "B",
    "Depreciation rates do not exceed the CGI rates",
    "CGI 2025 art. 7 (D): depreciation rates",
    "medium",
    needs=("fa",),
)
def b_x4_depreciation_rates(data, year):
    """Each asset is classified by its name, else its account (CGI art. 7
    table in rates.py); a charge above gross × (rate + 0.5 point) is flagged.

    Not in the 143-control catalogue (engine-only check; the current app runs it
    as a separate depreciation analysis)."""
    results = []
    for r in data.fa[year]:
        if not r["gross_value"]:
            continue
        cat, allowed, excess, flagged = depreciation_check(data.rates, r)
        if not flagged:
            continue
        label = r.get("asset_code") or r["name"]
        register = (
            f" (register rate {r['depreciation_rate']:g} %)" if r.get("depreciation_rate") else ""
        )
        if not cat.rate:
            text = (
                f"{label} ({r['account_code']}): {cat.label}, "
                f"charge {fmt(r['depreciation_year'])}{register}."
            )
        else:
            text = (
                f"{label} ({r['account_code']}): {cat.label}, charge "
                f"{fmt(r['depreciation_year'])}{register} above {cat.rate:.2%} of "
                f"{fmt(r['gross_value'])} = {fmt(allowed)}."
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
    "B12",
    "B",
    "Intermediate management balances (SIG)",
    "SYSCOHADA Titre IX Chap. 4",
    "medium",
)
def b12_sig(data, year):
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
