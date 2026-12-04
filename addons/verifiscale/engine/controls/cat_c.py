"""Category C: corporate income tax (IS)."""

import re

from ..core import closing, control, finding, fmt, result_before_tax, top, turnover


def is_rate(data, sales):
    """33 %, or 27.5 % when turnover is within the reduced-rate limit."""
    if sales and sales <= data.rates["is_reduced_turnover_limit"]:
        return data.rates["is_rate_reduced"]
    return data.rates["is_rate"]


def minimum_tax(data, sales):
    rates = data.rates["minimum_tax_rate"]
    return max(sales, 0.0) * rates.get(data.regime, rates["default"])


@control(
    "C1",
    "C",
    "Income tax booked covers the tax due",
    "CGI art. 17 + 17 bis",
    "high",
)
def c1_is_due(data, year):
    """Tax due = max(taxable result × rate, minimum tax). The taxable result
    is the accounting result before tax plus the IS-analysis add-backs."""
    tb = data.tb[year]
    sales = turnover(tb)
    result = result_before_tax(tb)
    add_backs = data.add_backs.get(year, 0.0)
    taxable = result + add_backs
    rate = is_rate(data, sales)
    due = max(taxable * rate, minimum_tax(data, sales), 0.0)
    booked = closing(tb, ("89",))
    gap = due - booked
    if gap > data.rates["tolerance"]:
        return [
            finding(
                f"Result before tax {fmt(result)} + add-backs {fmt(add_backs)} = taxable "
                f"{fmt(taxable)}; IS at {rate:.1%} = {fmt(taxable * rate)}, minimum tax "
                f"{fmt(minimum_tax(data, sales))} on turnover {fmt(sales)}; tax due {fmt(due)}, "
                f"booked (89) {fmt(booked)}.",
                impact=gap,
                base=taxable,
                account_code="89",
            )
        ]
    return []


_PENALTY = re.compile(r"amende|p[ée]nalit|majoration|penalt", re.IGNORECASE)


@control(
    "C19",
    "C",
    "Fines and penalties are added back",
    "CGI art. 7-A-3",
    "medium",
    needs=("gl",),
)
def c19_penalties(data, year):
    lines = [
        r
        for r in data.gl[year]
        if r["account_code"].startswith("6")
        and r["debit"] > 0
        and _PENALTY.search(r.get("label") or "")
    ]
    if lines:
        total = sum(r["debit"] - r["credit"] for r in lines)
        sales = turnover(data.tb.get(year, []))
        return [
            finding(
                f"{len(lines)} expense line(s) for fines or penalties, total {fmt(total)}: "
                + top(
                    f"{r['date']} {r['account_code']} {r.get('label')}: {fmt(r['debit'])}"
                    for r in lines
                ),
                impact=total * is_rate(data, sales),
                base=total,
            )
        ]
    return []


@control(
    "C4",
    "C",
    "No expense paid in cash from the cash-payment limit",
    "CGI art. 8 bis (1)",
    "high",
    needs=("gl",),
)
def c4_cash_payments(data, year):
    """Cash outflows (credit on 57) at or above the limit; the detail and the
    line-by-line verdicts are in the IS analysis *Cash payments*."""
    limit = data.rates["cash_payment_limit"]
    lines = [
        r for r in data.gl[year] if r["account_code"].startswith("57") and r["credit"] >= limit
    ]
    if lines:
        total = sum(r["credit"] for r in lines)
        sales = turnover(data.tb.get(year, []))
        return [
            finding(
                f"{len(lines)} cash payment(s) of {fmt(limit)} or more, total {fmt(total)}: "
                + top(f"{r['date']} {r.get('label') or ''}: {fmt(r['credit'])}" for r in lines),
                impact=total * is_rate(data, sales),
                base=total,
                account_code="57",
            )
        ]
    return []


@control(
    "C9",
    "C",
    "Donations stay within the deductible limit",
    "CGI art. 7-A-5",
    "medium",
)
def c9_donations(data, year):
    tb = data.tb[year]
    sales = turnover(tb)
    donations = closing(tb, ("6582", "6583"))
    limit = max(sales, 0.0) * data.rates["donation_turnover_ratio"]
    excess = donations - limit
    if excess > data.rates["tolerance"]:
        return [
            finding(
                f"Donations {fmt(donations)} above the limit {fmt(limit)} "
                f"({data.rates['donation_turnover_ratio']:.1%} of turnover {fmt(sales)}).",
                impact=excess * is_rate(data, sales),
                base=excess,
                account_code="658",
            )
        ]
    return []


@control(
    "C3",
    "C",
    "Loss-making year with significant turnover",
    "CGI art. 22-23",
    "high",
)
def c3_loss(data, year):
    """In a loss year the minimum tax on turnover is due."""
    tb = data.tb[year]
    result = result_before_tax(tb)
    sales = turnover(tb)
    if result < 0 and sales > 0:
        return [
            finding(
                f"Loss before tax {fmt(result)} on turnover {fmt(sales)}: the minimum tax "
                f"{fmt(minimum_tax(data, sales))} applies; review margins and expenses."
            )
        ]
    return []
