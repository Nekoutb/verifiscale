"""Category B: valuation (stocks, fixed assets, depreciation) and SIG."""

import re

from ..core import closing, control, finding, fmt, movement, top, turnover
from ..rates import depreciation_check
from .cat_a import is_rate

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
    (681) must match the register.

    The register at closing no longer lists the assets disposed of during the
    year, while 681 carries their charge up to the disposal. A charge above
    the register is therefore accepted up to the depreciation written off in
    the year (debits of 28): the charge of the year on a disposed asset cannot
    exceed what was written off with it. Only the rest is flagged."""
    tb = data.tb[year]
    register = sum(r["depreciation_year"] for r in data.fa[year])
    ledger = closing(tb, ("681",))
    excess = ledger - register
    written_off = sum(r["period_debit"] for r in tb if r["account_code"].startswith("28"))
    disposals = min(max(excess, 0.0), written_off)
    excess -= disposals
    if abs(excess) > data.rates["tolerance"]:
        note = (
            f" (after {fmt(disposals)} accepted as the charge on assets disposed of in the year)"
            if disposals
            else ""
        )
        return [
            finding(
                f"Depreciation booked (681) {fmt(ledger)} ≠ register {fmt(register)}{note}. "
                "Depreciation booked above the register is not deductible.",
                impact=max(excess, 0.0) * is_rate(data, year),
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
                impact=excess * is_rate(data, year),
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
                impact=excess * is_rate(data, year),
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


def _opening(tb, prefixes):
    """Net opening balance (debit − credit) of accounts starting with ``prefixes``."""
    return sum(
        r["opening_debit"] - r["opening_credit"]
        for r in tb
        if r["account_code"].startswith(prefixes)
    )


# Stock accounts and the variation account that must record their change.
_PURCHASED_STOCKS = (("31", "6031"), ("32", "6032"), ("33", "6033"))
_PRODUCED_STOCKS = ("34", "35", "36", "37")


@control(
    "B3",
    "B",
    "Stock variation accounts match the change in stocks",
    "Bonne pratique",
    "medium",
)
def b3_stock_variation(data, year):
    """Cost of sales = opening stock + purchases − closing stock: the variation
    account must equal opening − closing stock (6031 goods, 6032 raw
    materials, 6033 other supplies), and 73 must equal closing − opening
    produced stock (34-37). Stock depreciation (39) is excluded.

    A variation above the change in stocks overstates expenses (or
    understates income): the difference is taxed at the IS rate."""
    tb = data.tb[year]
    tol = data.rates["tolerance"]
    results = []
    checks = [
        (stock, var, _opening(tb, (stock,)) - closing(tb, (stock,)), closing(tb, (var,)))
        for stock, var in _PURCHASED_STOCKS
    ]
    produced = closing(tb, _PRODUCED_STOCKS) - _opening(tb, _PRODUCED_STOCKS)
    checks.append(("34-37", "73", produced, -closing(tb, ("73",))))
    for stock, var, expected, booked in checks:
        if abs(booked - expected) <= tol:
            continue
        # Result understated: variation charge too high, or 73 income too low.
        understated = booked - expected if var.startswith("6") else expected - booked
        results.append(
            finding(
                f"Account {var} shows {fmt(booked)}, the change in stocks {stock} "
                f"(opening − closing for purchases, closing − opening for production) is "
                f"{fmt(expected)}: difference {fmt(booked - expected)}.",
                impact=max(understated, 0.0) * is_rate(data, year),
                base=abs(booked - expected),
                account_code=var,
            )
        )
    return results


@control(
    "B8",
    "B",
    "Investment subsidies are released to income (799)",
    "SYSCOHADA Chap. 17",
    "medium",
)
def b8_subsidy_release(data, year):
    """An investment subsidy (14) is released to 799 as the subsidised assets
    are depreciated. Flags a subsidy balance with depreciation booked (681)
    and no release.

    The subsidised assets are not identified in the data: the expected release
    is estimated with the average depreciation rate of depreciable assets
    (681 / gross 21, 23, 24), an indication only."""
    tb = data.tb[year]
    subsidy = -closing(tb, ("14",))
    release = -closing(tb, ("799",))
    charge = closing(tb, ("681",))
    tol = data.rates["tolerance"]
    if subsidy <= tol or release > tol or charge <= tol:
        return []
    gross = closing(tb, ("21", "23", "24"))
    estimate = subsidy * min(charge / gross, 1.0) if gross > tol else 0.0
    text = (
        f"Investment subsidy balance (14) {fmt(subsidy)}, depreciation charge (681) "
        f"{fmt(charge)}, no release to 799."
    )
    if estimate:
        text += (
            f" At the average depreciation rate ({charge / gross:.1%}), about "
            f"{fmt(estimate)} should have been released to taxable income."
        )
    return [
        finding(
            text,
            impact=estimate * is_rate(data, year),
            base=estimate or subsidy,
            account_code="799",
        )
    ]


@control(
    "B9",
    "B",
    "Unrealised exchange losses (478) are covered by a provision",
    "SYSCOHADA art. 54-58",
    "high",
)
def b9_exchange_loss_provision(data, year):
    """An unrealised exchange loss (478, conversion difference – asset) must be
    covered by a provision for exchange losses (194, or 499 short-term risk
    provisions, accepted as cover since they are not split by risk here)."""
    tb = data.tb[year]
    loss = closing(tb, ("478",))
    provision = -closing(tb, ("194", "499"))
    shortfall = loss - max(provision, 0.0)
    if loss > data.rates["tolerance"] and shortfall > data.rates["tolerance"]:
        return [
            finding(
                f"Unrealised exchange loss (478) {fmt(loss)}, provision for exchange losses "
                f"(194/499) {fmt(max(provision, 0.0))}: {fmt(shortfall)} not provided. The "
                "result of the year is overstated.",
                base=shortfall,
                account_code="478",
            )
        ]
    return []


_DISCOUNT = re.compile(r"escompte", re.IGNORECASE)


@control(
    "B11",
    "B",
    "Cash discounts are financial items, not price reductions",
    "SYSCOHADA art. 35-38",
    "medium",
    needs=("gl",),
)
def b11_cash_discounts(data, year):
    """A cash (settlement) discount obtained is financial income (77, 765) and
    one granted is a financial expense (67, 665); it may not reduce the
    purchase (60) or sales (70) accounts. Found from ledger labels mentioning
    "escompte" on accounts 60 and 70."""
    wrong = [
        r
        for r in data.gl[year]
        if r["account_code"].startswith(("60", "70")) and _DISCOUNT.search(r.get("label") or "")
    ]
    if not wrong:
        return []
    total = sum(r["debit"] + r["credit"] for r in wrong)
    return [
        finding(
            f"{len(wrong)} cash discount line(s) booked on purchases/sales instead of "
            "financial accounts: "
            + top(
                f"{r.get('date') or '?'} {r['account_code']} {fmt(r['debit'] or r['credit'])}"
                for r in wrong
            ),
            base=total,
        )
    ]


@control("B13", "B", "Net result equals the balance of account 13", "SYSCOHADA Titre IX", "high")
def b13_result_account(data, year):
    """When the result has been booked to 13, it must equal income − expenses
    of classes 6-8 (the trial balance keeps those balances). A trial balance
    before the result entry (13 empty) is not flagged. The opening balance of
    13 (an N-1 result not yet allocated) is accepted on top."""
    tb = data.tb[year]
    tol = data.rates["tolerance"]
    booked = -closing(tb, ("13",))
    pl = [r for r in tb if r["account_code"][:1] in "678"]
    if abs(booked) <= tol or not any(
        abs(r["closing_debit"] - r["closing_credit"]) > tol for r in pl
    ):
        return []
    result = -closing(tb, ("6", "7", "8"))
    unallocated = -_opening(tb, ("13",))
    if abs(booked - result) <= tol or abs(booked - unallocated - result) <= tol:
        return []
    return [
        finding(
            f"Account 13 shows {fmt(booked)}, classes 6-8 give a net result of {fmt(result)} "
            f"(difference {fmt(booked - result)}).",
            base=abs(booked - result),
            account_code="13",
        )
    ]


def _treasury(tb, side):
    """(active, passive) treasury: class 5 balances; 56 and credit balances of
    other class 5 accounts are treasury liabilities (DT). 59 provisions are
    deducted from the assets (BT)."""
    active = passive = 0.0
    for r in tb:
        code = r["account_code"]
        if not code.startswith("5"):
            continue
        net = r[f"{side}_debit"] - r[f"{side}_credit"]
        if code.startswith("59"):
            active += net
        elif code.startswith("56") or net < 0:
            passive -= net
        else:
            active += net
    return active, passive


@control(
    "B14",
    "B",
    "Cash-flow statement treasury (BT − DT)",
    "SYSCOHADA Titre IX Chap. 5",
    "medium",
)
def b14_cash_flow_treasury(data, year):
    """The TFT closes on BT − DT of the balance sheet and opens on the previous
    year's. The TFT itself is not imported: the closing treasury it must show
    is reported (info), and when the N-1 trial balance is loaded the opening
    treasury of N must equal the N-1 closing treasury."""
    tb = data.tb[year]
    bt, dt = _treasury(tb, "closing")
    obt, odt = _treasury(tb, "opening")
    if not (bt or dt or obt or odt):
        return []
    results = [
        finding(
            f"Closing treasury for the TFT: BT {fmt(bt)} − DT {fmt(dt)} = {fmt(bt - dt)}; "
            f"opening {fmt(obt - odt)}; change of the year {fmt((bt - dt) - (obt - odt))}.",
            severity="info",
        )
    ]
    prior = data.tb.get(year - 1)
    if prior:
        pbt, pdt = _treasury(prior, "closing")
        if abs((obt - odt) - (pbt - pdt)) > data.rates["tolerance"]:
            results.append(
                finding(
                    f"Opening treasury {fmt(obt - odt)} ≠ {year - 1} closing treasury "
                    f"{fmt(pbt - pdt)}: the TFT does not chain from one year to the next.",
                    base=abs((obt - odt) - (pbt - pdt)),
                )
            )
    return results
