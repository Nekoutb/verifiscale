"""Category C: corporate income tax (IS)."""

import datetime
import re
import unicodedata
from collections import defaultdict

from .. import is_analyses
from ..core import add_months, closing, control, finding, fmt, result_before_tax, top, turnover
from ..invoice_checks import invoice_issues
from ..rates import classify_asset
from .cat_a import is_opening
from .cat_e import match_party, party_index

# Rate constants of this category, overridable through ``data.rates[key]``.
# CGI art. 7-A-1-d: head-office fees and technical assistance ≤ 2.5 % of the
# taxable profit before these fees.
HEAD_OFFICE_FEES_RATIO = 0.025
# CGI art. 7-A-1-d: commissions paid abroad on purchases ≤ 1 % of purchases.
FOREIGN_COMMISSIONS_RATIO = 0.01
# CGI art. 7-A-1-a: employer contributions to an expatriate's foreign pension
# ≤ 15 % of the base salary.
EXPAT_PENSION_RATIO = 0.15
# CGI art. 7-B: shareholder advances ≤ 1.5 × equity; shareholder interest
# ≤ 25 % of the result before tax, that interest and depreciation.
THIN_CAP_MULTIPLE = 1.5
EARNINGS_STRIPPING_RATIO = 0.25
# CGI art. 7-B: both limits concern the shareholders holding 25 % or more of
# the capital (the BEAC + 2 points rate limit concerns every shareholder).
THIN_CAP_HOLDING_RATIO = 0.25
# CGI art. 7-A-2: rent of movable property paid to a shareholder holding 10 %
# or more is not deductible.
SHAREHOLDER_RENT_HOLDING_RATIO = 0.10
# CGI art. 12: tax losses carried forward 4 years (6 for credit institutions).
DEFICIT_CARRYFORWARD_YEARS = 4
DEFICIT_CARRYFORWARD_YEARS_BANKS = 6
# CGI art. 21: monthly instalments are filed and paid by the 15th of the next
# month; a 1 % gap is tolerated for rounding (as in the current app).
INSTALMENT_DUE_DAY = 15
INSTALMENT_TOLERANCE = 0.01
# Cross-control (C22): relative gap tolerated between the annual return and
# the reconstruction from the trial balance.
ANNUAL_RETURN_TOLERANCE = 0.01


def _rate(data, key, default):
    return data.rates.get(key, default)


def _norm(text):
    """Lower case, no accents, words separated by single spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _label(r):
    return _norm(f"{r.get('account_name') or ''} {r.get('label') or ''} {r.get('partner') or ''}")


def _expense_lines(data, year, prefixes, pattern=None, exclude=()):
    """Ledger debit lines on ``prefixes`` whose label matches ``pattern``."""
    return [
        r
        for r in data.gl.get(year, [])
        if r["account_code"].startswith(prefixes)
        and not r["account_code"].startswith(exclude)
        and r["debit"] > 0
        and (pattern is None or pattern.search(_label(r)))
    ]


def _net(lines):
    return sum(r["debit"] - r["credit"] for r in lines)


def _describe(lines):
    return top(
        f"{r.get('date')} {r['account_code']} {r.get('label') or ''}: "
        f"{fmt(r['debit'] - r['credit'])}"
        for r in lines
    )


COUNTED_IN_C1 = " Add-back counted in C1 through the IS analyses."


def _counted_in_c1(data, year, kind):
    """C1 adds the IS-analysis add-backs of the year to the taxable result.
    When the IS analysis ``kind`` is recorded for the year, the C finding that
    duplicates it carries no impact, so the add-back is not counted twice.
    Without the list of analyses (``data.analysed``), any add-back recorded
    for the year counts."""
    kinds = data.analysed.get(year)
    return kind in kinds if kinds is not None else year in data.add_backs


def _taxable(data, year):
    """Taxable result reconstructed from the trial balance: accounting result
    before tax plus the IS-analysis add-backs (as C1)."""
    return result_before_tax(data.tb.get(year, [])) + data.add_backs.get(year, 0.0)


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
    # CGI art. 17: the taxable profit is rounded down to the thousand francs
    taxable = result + add_backs
    taxable = taxable - taxable % 1000 if taxable > 0 else taxable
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
    """Cash outflows (credit on 57) at or above the limit, transfers to the
    bank or another treasury account left out; the detail and the
    line-by-line verdicts are in the IS analysis *Cash payments*. Once that
    analysis is recorded for the year, its add-back is counted in C1 and this
    finding carries no impact."""
    limit = data.rates["cash_payment_limit"]
    gl = data.gl[year]
    entries = defaultdict(list)
    for r in gl:
        if r.get("entry_ref"):
            entries[(r.get("journal"), r["entry_ref"])].append(r)

    def transfer(r):
        # till deposited at the bank, or moved to another treasury account
        others = [o for o in entries.get((r.get("journal"), r.get("entry_ref")), []) if o is not r]
        return bool(others) and {o["account_code"][:1] for o in others if o["debit"]} <= {"5"}

    lines = [
        r
        for r in gl
        if r["account_code"].startswith("57")
        and r["credit"] >= limit
        and not is_opening(r)
        and not transfer(r)
    ]
    if lines:
        total = sum(r["credit"] for r in lines)
        sales = turnover(data.tb.get(year, []))
        counted = _counted_in_c1(data, year, "cash_payments")
        return [
            finding(
                f"{len(lines)} cash payment(s) of {fmt(limit)} or more, total {fmt(total)}: "
                + top(f"{r['date']} {r.get('label') or ''}: {fmt(r['credit'])}" for r in lines)
                + (COUNTED_IN_C1 if counted else ""),
                impact=0.0 if counted else total * is_rate(data, sales),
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
    """Donations (6582, 6583) above 0.5 % of turnover. Donations to elite
    sports clubs and approved sports bodies (donee registry, read from the
    ledger) have their own limit of 5 % (CGI art. 7-A-5)."""
    tb = data.tb[year]
    sales = max(turnover(tb), 0.0)
    donations = closing(tb, ("6582", "6583"))
    sports = min(max(is_analyses.sports_donations(data, year), 0.0), max(donations, 0.0))
    general_limit = sales * data.rates["donation_turnover_ratio"]
    sports_limit = sales * data.rates.get("donation_sports_turnover_ratio", 0.05)
    excess = max(donations - sports - general_limit, 0.0) + max(sports - sports_limit, 0.0)
    limit = general_limit + min(sports, sports_limit)
    if excess > data.rates["tolerance"]:
        counted = _counted_in_c1(data, year, "donations")
        detail = (
            f" Of which {fmt(sports)} to elite sports donees, limit {fmt(sports_limit)} "
            f"({data.rates.get('donation_sports_turnover_ratio', 0.05):.0%} of turnover)."
            if sports
            else ""
        )
        return [
            finding(
                f"Donations {fmt(donations)} above the limit {fmt(limit)} "
                f"({data.rates['donation_turnover_ratio']:.1%} of turnover {fmt(sales)})."
                + detail
                + (COUNTED_IN_C1 if counted else ""),
                impact=0.0 if counted else excess * is_rate(data, sales),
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


# ----------------------------------------------------------- C2, C20: instalments
def _instalment_rate(data):
    """Instalment rate on monthly turnover, CAC included: 2.2 % (actual
    regime) or 5.5 % (simplified), the minimum-tax rates of rates.py."""
    rates = data.rates["minimum_tax_rate"]
    return rates.get(data.regime, rates["default"])


def _instalment_returns(data, year=None):
    """Monthly IS instalment returns (monthly return or DMM) of ``year``, or
    of all the case years."""
    years = [year] if year is not None else data.years
    return [
        r
        for r in data.returns
        if r["tax_type"] == "is_instalment"
        and r.get("document_kind") in ("monthly", "dmm")
        and r.get("period")
        and r["period"].year in years
    ]


def _instalment_deadline(period):
    return add_months(period, 1).replace(day=INSTALMENT_DUE_DAY)


@control(
    "C2-1",
    "C",
    "Monthly IS instalments cover the instalment rate on monthly turnover",
    "CGI art. 21",
    "high",
    needs=("gl",),
)
def c2_instalment_amounts(data, year):
    """Month by month, the declared instalment (IS instalment returns) is at
    least the instalment rate × ledger sales (70) of the month, with a 1 %
    rounding tolerance. Runs only when returns of any tax are recorded for
    the year: a month with sales and no instalment return is then a
    shortfall."""
    if not any(r.get("period") and r["period"].year == year for r in data.returns):
        return []
    sales = defaultdict(float)
    for r in data.gl[year]:
        if r["account_code"].startswith("70") and r.get("date") and r["date"].year == year:
            sales[r["date"].month] += r["credit"] - r["debit"]
    declared = defaultdict(float)
    for ret in _instalment_returns(data, year):
        declared[ret["period"].month] += ret["tax_due"] or 0.0
    rate = _instalment_rate(data)
    tolerance = _rate(data, "instalment_tolerance", INSTALMENT_TOLERANCE)
    gaps = []
    for month in range(1, 13):
        expected = sales[month] * rate
        if expected <= 0:
            continue
        short = expected - declared[month]
        if short > max(data.rates["tolerance"], expected * tolerance):
            gaps.append((month, short))
    if not gaps:
        return []
    shortfall = sum(short for _m, short in gaps)
    return [
        finding(
            f"{len(gaps)} month(s) with IS instalments below {rate:.1%} of ledger sales, "
            f"shortfall {fmt(shortfall)}: "
            + top(
                f"{m:02d}/{year} sales {fmt(sales[m])}, due {fmt(sales[m] * rate)}, "
                f"declared {fmt(declared[m])}"
                for m, _short in gaps
            ),
            impact=shortfall,
            base=sum(sales[m] for m, _short in gaps),
            account_code="70",
        )
    ]


@control(
    "C2-2",
    "C",
    "Monthly IS instalment returns are filed by the 15th of the following month",
    "CGI art. 21",
    "high",
    needs=("case",),
)
def c2_instalment_filing(data, year):
    """IS instalment returns filed after the 15th of the month following the
    period. Returns without a filing date are not judged."""
    late = [
        r
        for r in _instalment_returns(data)
        if r.get("date_filed") and r["date_filed"] > _instalment_deadline(r["period"])
    ]
    if not late:
        return []
    return [
        finding(
            f"{len(late)} IS instalment return(s) filed late: "
            + top(
                f"{r['period']:%m/%Y} filed {r['date_filed']} "
                f"(due {_instalment_deadline(r['period'])})"
                for r in late
            ),
            base=sum(r["tax_due"] or 0.0 for r in late),
        )
    ]


def _instalment_payments(data):
    """``(return, paid, proofs)`` for each declared instalment of the case
    years; ``None`` when no IS instalment payment proof is recorded at all."""
    if not any(p["tax_type"] == "is_instalment" for p in data.proofs):
        return None
    proofs = defaultdict(list)
    for p in data.proofs:
        if p.get("return_id"):
            proofs[p["return_id"]].append(p)
    result = []
    for ret in _instalment_returns(data):
        if (ret["tax_due"] or 0.0) <= data.rates["tolerance"]:
            continue
        linked = proofs.get(ret["id"], [])
        paid = sum(p["amount"] for p in linked) if linked else (ret.get("tax_paid") or 0.0)
        result.append((ret, paid, linked))
    return result


@control(
    "C20-1",
    "C",
    "Declared IS instalments are paid in full",
    "CGI art. 21",
    "high",
    needs=("case",),
)
def c20_instalments_paid(data, year):
    """Each declared IS instalment is covered by payment proofs. CGI 2025
    instalments are monthly (the catalogue's quarterly quarter-of-last-year
    rule is obsolete; the monthly amount is C2-1), so the payments are
    checked return by return. Runs only when IS instalment payment proofs
    are recorded."""
    payments = _instalment_payments(data)
    if not payments:
        return []
    tolerance = data.rates["tolerance"]
    unpaid = [(r, paid) for r, paid, _p in payments if r["tax_due"] - paid > tolerance]
    if not unpaid:
        return []
    total = sum(r["tax_due"] - paid for r, paid in unpaid)
    return [
        finding(
            f"{len(unpaid)} declared IS instalment(s) not fully paid, unpaid {fmt(total)}: "
            + top(
                f"{r['period']:%m/%Y} declared {fmt(r['tax_due'])}, paid {fmt(paid)}"
                for r, paid in unpaid
            ),
            impact=total,
            base=sum(r["tax_due"] for r, _paid in unpaid),
        )
    ]


@control(
    "C20-2",
    "C",
    "IS instalments are paid by the 15th of the following month",
    "CGI art. 21",
    "high",
    needs=("case",),
)
def c20_instalments_on_time(data, year):
    """Payment proofs of an IS instalment dated after the 15th of the month
    following the period (late-payment interest, no tax impact)."""
    payments = _instalment_payments(data)
    if not payments:
        return []
    late = []
    for ret, _paid, proofs in payments:
        deadline = _instalment_deadline(ret["period"])
        dates = [p["date"] for p in proofs if p.get("date") and p["date"] > deadline]
        if dates:
            late.append((ret, max(dates), deadline))
    if not late:
        return []
    return [
        finding(
            f"{len(late)} IS instalment(s) paid late: "
            + top(f"{r['period']:%m/%Y} paid {d} (due {due})" for r, d, due in late),
            base=sum(r["tax_due"] for r, _d, _due in late),
            severity="medium",
        )
    ]


# ------------------------------------------------- C5, C6, C7: supplier invoices
_INVOICE_PRIORITY = ("C6", "C7", "C5")


def _invoice_reasons(inv, data):
    """Why the expense of a supplier invoice is not deductible, by control.
    C5 and C6 reuse the mention checks of category F (invoice_checks): C5 the
    F1 to F4 mentions and the untaxed amount, C6 the DGI e-invoice reference
    (F7, which leaves out imports and invoices before ``e_invoicing_start``)."""
    issues = invoice_issues(inv, data.rates, taxpayer=data.taxpayer)
    reasons = {}
    if any(code == "F7" for code, _text in issues):
        reasons["C6"] = "no DGI invoicing-system reference"
    if inv.get("supplier_fca_active") == "no":
        reasons["C7"] = "supplier not active in the FCA"
    missing = [
        text
        for code, text in issues
        if code in ("F1", "F2", "F3", "F4") or text == "Amount before tax missing"
    ]
    if missing:
        reasons["C5"] = "; ".join(missing)
    return reasons


def _invoice_charge_control(code, title, legal_ref, severity, doc):
    def check(data, year):
        rate = is_rate(data, turnover(data.tb.get(year, [])))
        hits, base, impact = [], 0.0, 0.0
        for inv in data.invoices[year]:
            account = inv.get("account_code") or ""
            if account and not account.startswith("6"):
                continue  # fixed asset or balance-sheet purchase, not an expense
            reasons = _invoice_reasons(inv, data)
            if code not in reasons:
                continue
            amount = inv.get("amount_untaxed") or 0.0
            first = next(c for c in _INVOICE_PRIORITY if c in reasons)
            base += amount
            impact += amount * rate if first == code else 0.0
            note = "" if first == code else f" (IS counted under {first})"
            hits.append(
                f"{inv.get('supplier_name') or '?'} n° {inv.get('invoice_number') or '?'} "
                f"of {inv.get('invoice_date') or '?'}, {fmt(amount)}: {reasons[code]}{note}"
            )
        if not hits:
            return []
        return [
            finding(
                f"{len(hits)} supplier invoice(s), {fmt(base)} before VAT, booked as "
                "non-deductible expenses: " + top(hits),
                impact=impact,
                base=base,
            )
        ]

    check.__name__ = f"{code.lower()}_invoices"
    check.__doc__ = doc
    return control(code, "C", title, legal_ref, severity, needs=("invoices",))(check)


_INVOICE_DOC = (
    " Expense invoices only (account empty or class 6). An invoice failing "
    "several of C5, C6 and C7 carries its IS impact once, under the first of "
    "C6, C7, C5; the VAT of the same invoices is counted by categories D and F."
)
c5_invoices = _invoice_charge_control(
    "C5",
    "Expenses rest on invoices with the mandatory mentions",
    "CGI art. 8 bis (2) + 150 (5)",
    "high",
    "Supplier invoice with a missing or invalid NIU, a missing supplier or "
    "customer identity, number, date, description or untaxed amount (F1 to F4 "
    "and the untaxed amount)." + _INVOICE_DOC,
)
c6_invoices = _invoice_charge_control(
    "C6",
    "Expenses rest on invoices issued through the DGI invoicing system",
    "CGI art. 8 bis (2) + LPF L 8 bis",
    "critical",
    "Supplier invoice without a DGI invoicing-system reference (as F7)." + _INVOICE_DOC,
)
c7_invoices = _invoice_charge_control(
    "C7",
    "Expenses are paid to suppliers active in the FCA",
    "CGI art. 8 bis (2)",
    "high",
    "Supplier marked not active in the file of active taxpayers (FCA) at the "
    "invoice date; an unknown status is not judged." + _INVOICE_DOC,
)


# --------------------------------------------- C10: gifts, missions, receptions
_LEISURE = re.compile(
    r"\bchasse\b(?! d eau)|peche sportive|plaisance|yacht|avion de tourisme|jet prive"
    r"|residence d agrement|villa d agrement"
)
_ALLOWANCE = re.compile(
    r"allocation forfaitaire|indemnite forfaitaire|forfait (de )?(representation|deplacement)"
    r"|indemnite de representation"
)
_ACTUAL_COSTS = re.compile(
    r"frais (de )?(representation|deplacement|mission)|note de frais|rembours\w* (de )?frais"
)


@control(
    "C10-1",
    "C",
    "No expense for hunting, sport fishing, pleasure boats, tourist planes or leisure homes",
    "CGI art. 7-A-1",
    "medium",
    needs=("gl",),
)
def c10_leisure(data, year):
    """Expenses tied to hunting, sport fishing, pleasure boats, tourist planes
    or leisure residences are excluded whatever their form (art. 7-A-1-c).
    No numeric ceiling on gifts, missions and receptions is set in rates.py
    or the current app, so the catalogue's ceiling is checked through these
    exclusions and C10-2."""
    lines = _expense_lines(data, year, ("6",), _LEISURE)
    if not lines:
        return []
    total = _net(lines)
    return [
        finding(
            f"{len(lines)} expense line(s) for hunting, sport fishing, pleasure boats, tourist "
            f"planes or leisure residences, total {fmt(total)}: " + _describe(lines),
            impact=total * is_rate(data, turnover(data.tb.get(year, []))),
            base=total,
        )
    ]


@control(
    "C10-2",
    "C",
    "Lump-sum representation allowances are not combined with reimbursed costs",
    "CGI art. 7-A-1",
    "medium",
    needs=("gl",),
)
def c10_allowances(data, year):
    """Lump-sum representation or travel allowances are excluded when the
    same kind of costs is also reimbursed at actual cost (art. 7-A-1-c).
    The ledger does not say whether both go to the same managers, so the
    finding asks for review and carries no impact."""
    allowances = _expense_lines(data, year, ("6",), _ALLOWANCE)
    if not allowances:
        return []
    actual = [
        r
        for r in _expense_lines(data, year, ("6",), _ACTUAL_COSTS)
        if not _ALLOWANCE.search(_label(r))
    ]
    if not actual:
        return []
    return [
        finding(
            f"Lump-sum allowances {fmt(_net(allowances))} ({_describe(allowances)}) and "
            f"reimbursed representation or travel costs {fmt(_net(actual))} "
            f"({_describe(actual)}): if paid to the same persons the allowances are not "
            "deductible.",
            base=_net(allowances),
            severity="low",
        )
    ]


# --------------------------------------- C11, C12: head-office fees, commissions
_HEAD_OFFICE = re.compile(
    r"frais (de |du )?siege|management fees?|head office|assistance technique"
    r"|technical assistance|frais d assistance"
)


@control(
    "C11",
    "C",
    "Head-office fees and technical assistance stay within 2.5 % of taxable profit",
    "CGI art. 7-A-1-d",
    "medium",
    needs=("tb", "gl"),
)
def c11_head_office_fees(data, year):
    """Expense lines labelled as head-office fees, management fees or
    technical assistance, against 2.5 % of the taxable profit before these
    fees (TB result + IS-analysis add-backs + the fees). The ledger does not
    say whether the beneficiary is abroad: the labels used are those of
    group and foreign assistance. With no profit before the fees, the whole
    amount is above the cap."""
    lines = _expense_lines(data, year, ("6",), _HEAD_OFFICE)
    fees = _net(lines)
    if fees <= data.rates["tolerance"]:
        return []
    ratio = _rate(data, "head_office_fees_ratio", HEAD_OFFICE_FEES_RATIO)
    profit = _taxable(data, year) + fees
    cap = max(profit, 0.0) * ratio
    excess = fees - cap
    if excess <= data.rates["tolerance"]:
        return []
    return [
        finding(
            f"Head-office fees and technical assistance {fmt(fees)} above the cap {fmt(cap)} "
            f"({ratio:.1%} of the taxable profit before these fees {fmt(profit)}): "
            + _describe(lines),
            impact=excess * is_rate(data, turnover(data.tb[year])),
            base=excess,
        )
    ]


_COMMISSION = re.compile(r"\bcommissions?\b|\bcourtages?\b")
_SALES = re.compile(r"\bventes?\b|\bsales\b")
_FOREIGN = re.compile(r"etranger|foreign|abroad|offshore|non resident|international")


@control(
    "C12",
    "C",
    "Commissions paid abroad on purchases stay within 1 % of purchases",
    "CGI art. 7-A-1-d",
    "medium",
    needs=("tb", "gl"),
)
def c12_foreign_commissions(data, year):
    """Commissions and brokerage on 632 (not on sales: 6322 and labels
    mentioning sales are left out) against 1 % of the purchases (60 except
    the stock variation 603). The excess carries an impact only for lines
    whose label or partner shows a foreign beneficiary; otherwise the
    finding asks to confirm residence and carries no impact."""
    lines = [
        r
        for r in _expense_lines(data, year, ("632",), _COMMISSION, exclude=("6322",))
        if not _SALES.search(_label(r))
    ]
    total = _net(lines)
    if total <= data.rates["tolerance"]:
        return []
    ratio = _rate(data, "foreign_commissions_ratio", FOREIGN_COMMISSIONS_RATIO)
    purchases = max(closing(data.tb[year], ("60",), exclude=("603",)), 0.0)
    cap = purchases * ratio
    foreign = [r for r in lines if _FOREIGN.search(_label(r))]
    foreign_excess = _net(foreign) - cap
    head = f"({ratio:.0%} of purchases {fmt(purchases)}, cap {fmt(cap)})"
    if foreign_excess > data.rates["tolerance"]:
        return [
            finding(
                f"Commissions paid abroad {fmt(_net(foreign))} above the cap {head}: "
                + _describe(foreign),
                impact=foreign_excess * is_rate(data, turnover(data.tb[year])),
                base=foreign_excess,
            )
        ]
    if total - cap > data.rates["tolerance"]:
        return [
            finding(
                f"Commissions on purchases {fmt(total)} above the cap {head}; deductible "
                "only within the cap if paid abroad: confirm where the beneficiaries are "
                "resident. " + _describe(lines),
                base=total - cap,
                severity="low",
            )
        ]
    return []


# ---------------------------------------------------- C13: expatriate pensions
_EXPAT_PENSION = re.compile(
    r"(retraite|pension|prevoyance).*(expatri|etranger)|expatri.*(retraite|pension|prevoyance)"
)


@control(
    "C13",
    "C",
    "Expatriate pension contributions stay within 15 % of the base salary",
    "CGI art. 7-A-1-a",
    "low",
    needs=("gl",),
)
def c13_expat_pensions(data, year):
    """Personnel-charge lines (66 except salaries 661, 662) labelled as
    pension contributions for expatriates, against 15 % of the expatriates'
    salaries. The base is the gross salary of the employees marked as
    expatriates in the payroll register of the year (the register has no
    separate base salary: the gross is the upper bound of it). When the
    register is absent or marks no expatriate, the base is the non-national
    salary account (6621, else 662 in SYSCOHADA Révisé)."""
    lines = _expense_lines(data, year, ("66",), _EXPAT_PENSION, exclude=("661", "662"))
    contributions = _net(lines)
    if contributions <= data.rates["tolerance"]:
        return []
    base_salary = sum(
        r.get("gross_salary") or 0.0 for r in data.payroll.get(year, []) if r.get("expatriate")
    )
    source = "the expatriates' gross salaries in the payroll register"
    if base_salary <= 0:
        salaries = [r for r in data.gl[year] if r["account_code"].startswith("6621")] or [
            r for r in data.gl[year] if r["account_code"].startswith("662")
        ]
        base_salary = _net(salaries)
        source = "non-national base salaries"
    ratio = _rate(data, "expat_pension_ratio", EXPAT_PENSION_RATIO)
    if base_salary <= 0:
        return [
            finding(
                f"Expatriate pension contributions {fmt(contributions)} but no non-national "
                "salaries (662) to measure the 15 % cap: " + _describe(lines),
                base=contributions,
            )
        ]
    cap = base_salary * ratio
    excess = contributions - cap
    if excess <= data.rates["tolerance"]:
        return []
    return [
        finding(
            f"Expatriate pension contributions {fmt(contributions)} above {ratio:.0%} of "
            f"{source} {fmt(base_salary)} = {fmt(cap)}: " + _describe(lines),
            impact=excess * is_rate(data, turnover(data.tb.get(year, []))),
            base=excess,
            account_code="664",
        )
    ]


# --------------------------------------------- C14: shareholder interest (7-B)
def _shareholder_interest(data, year):
    """Shareholder interest (6741, 6742), average current account (462),
    and the excess above BEAC + 2 points, as the IS analysis computes it."""
    tb = data.tb[year]
    interest = closing(tb, is_analyses.ACCOUNTS["shareholder_interest"])
    current = [r for r in tb if r["account_code"].startswith("462")]
    opening = sum(r["opening_credit"] - r["opening_debit"] for r in current)
    closing_bal = sum(r["closing_credit"] - r["closing_debit"] for r in current)
    average = max((opening + closing_bal) / 2, 0.0)
    beac = data.beac_rates.get(year, data.rates["beac_rate_default"])
    allowed_rate = beac + data.rates["shareholder_interest_margin"]
    rate_excess = max(interest - average * allowed_rate, 0.0)
    return interest, average, allowed_rate, rate_excess


def _holdings(data):
    """Shareholders recorded on the taxpayer, by normalised name."""
    return party_index(data.taxpayer.get("shareholders"))


def _share(holder):
    return (holder.get("percentage") or 0.0) / 100


def _same(owners):
    """The single recorded shareholder all of ``owners`` designate, else None."""
    owners = list(owners)
    if owners and owners[0] is not None and all(o is owners[0] for o in owners):
        return owners[0]
    return None


def _thin_cap_scope(data, year, interest, average):
    """Interest and average advances of the shareholders holding 25 % or
    more, the only ones the equity and result limits of art. 7-B concern.
    Returns ``(interest, average, note)``.

    Without recorded shareholders everything is in scope and ``note`` is None
    (behaviour before the holdings were captured). With them, what the ledger
    attributes to a shareholder below 25 % is left out: a 462 sub-account
    named after that shareholder, or whose ledger lines all carry it as
    partner; an interest line (6741, 6742) whose partner or label names it,
    or whose entry credits only its 462 account. What cannot be attributed
    stays in scope. When no recorded shareholder reaches 25 % and the
    unrecorded part of the capital is below 25 %, nothing is in scope."""
    holders = _holdings(data)
    if not holders:
        return interest, average, None
    threshold = _rate(data, "thin_cap_holding_ratio", THIN_CAP_HOLDING_RATIO)
    major = sorted(h["name"] for h in holders.values() if _share(h) >= threshold)
    unrecorded = 1 - sum(_share(h) for h in holders.values())
    if not major and unrecorded < threshold - 1e-9:
        return 0.0, 0.0, f"No shareholder holds {threshold:.0%} or more."
    gl = data.gl.get(year, [])
    tb = data.tb[year]

    def minor(holder):
        return holder is not None and _share(holder) < threshold

    partners, current = defaultdict(list), defaultdict(list)
    for r in gl:
        if r["account_code"].startswith("462"):
            partners[r["account_code"]].append(match_party(r.get("partner"), holders))
            if r.get("entry_ref"):
                current[(r.get("journal"), r["entry_ref"])].append(r)
    names = {r["account_code"]: r.get("account_name") for r in tb}
    minor_average = 0.0
    for r in tb:
        if not r["account_code"].startswith("462"):
            continue
        owner = match_party(r.get("account_name"), holders) or _same(partners[r["account_code"]])
        if minor(owner):
            minor_average += (
                r["opening_credit"] - r["opening_debit"] + r["closing_credit"] - r["closing_debit"]
            ) / 2
    accounts = is_analyses.ACCOUNTS["shareholder_interest"]
    interest_lines = [r for r in gl if r["account_code"].startswith(accounts)]
    minor_interest = 0.0
    for r in interest_lines:
        owner = match_party(r.get("partner"), holders) or match_party(r.get("label"), holders)
        if owner is None:
            owner = _same(
                match_party(o.get("partner"), holders)
                or match_party(o.get("account_name") or names.get(o["account_code"]), holders)
                for o in current.get((r.get("journal"), r.get("entry_ref")), [])
            )
        if minor(owner):
            minor_interest += r["debit"] - r["credit"]
    if not interest_lines:
        minor_interest = sum(
            r["closing_debit"] - r["closing_credit"]
            for r in tb
            if r["account_code"].startswith(accounts)
            and minor(match_party(r.get("account_name"), holders))
        )
    minor_interest = min(max(minor_interest, 0.0), interest)
    minor_average = min(max(minor_average, 0.0), average)
    note = (
        f"Limited to the shareholders holding {threshold:.0%} or more "
        f"({', '.join(major) or 'not all shareholders are recorded'}): interest "
        f"{fmt(interest - minor_interest)} of {fmt(interest)}, average advances "
        f"{fmt(average - minor_average)} of {fmt(average)}."
    )
    return interest - minor_interest, average - minor_average, note


def _thin_cap(data, year):
    """Figures of the equity and result limits (C14-2, C14-3), on the
    interest and advances in scope (:func:`_thin_cap_scope`): the interest
    left after the rate limit, equity (10 to 15), the advance limit and the
    interest above it."""
    interest, average, _allowed, rate_excess = _shareholder_interest(data, year)
    scope_interest, scope_average, note = _thin_cap_scope(data, year, interest, average)
    after_rate = (interest - rate_excess) * scope_interest / interest if interest > 0 else 0.0
    equity = -closing(data.tb[year], ("10", "11", "12", "13", "14", "15"))
    limit = max(equity, 0.0) * _rate(data, "thin_cap_multiple", THIN_CAP_MULTIPLE)
    excess = 0.0
    if scope_average > limit and scope_average > 0:
        excess = after_rate * (scope_average - limit) / scope_average
    return {
        "interest": scope_interest,
        "average": scope_average,
        "after_rate": after_rate,
        "equity": equity,
        "limit": limit,
        "excess": excess,
        "note": f" {note}" if note else "",
    }


_C14_DOC = (
    " The rate limit concerns every shareholder; the equity and result limits "
    "concern the shareholders holding 25 % or more. When shareholders are "
    "recorded on the taxpayer, the interest and advances the ledger attributes "
    "to a shareholder below 25 % are left out of these two limits; when none "
    "is recorded the holding condition cannot be checked and they apply to "
    "all interest on 6741 and 6742. The tests are cumulative: each measures "
    "what remains after the previous ones, so the most restrictive one "
    "applies and nothing is counted twice."
)


@control(
    "C14-1",
    "C",
    "Shareholder interest rate stays within BEAC + 2 points",
    "CGI art. 7-B",
    "high",
)
def c14_interest_rate(data, year):
    """Interest on shareholder accounts above the average current account ×
    (BEAC rate + 2 points). The IS analysis *Shareholder interest* computes
    the same add-back: when analyses are recorded for the year C1 includes
    it and this finding carries no impact."""
    interest, average, allowed_rate, excess = _shareholder_interest(data, year)
    if excess <= data.rates["tolerance"]:
        return []
    counted = _counted_in_c1(data, year, "shareholder_interest")
    return [
        finding(
            f"Shareholder interest {fmt(interest)} above the average current account "
            f"{fmt(average)} × {allowed_rate:.2%} = {fmt(average * allowed_rate)}."
            + (COUNTED_IN_C1 if counted else ""),
            impact=0.0 if counted else excess * is_rate(data, turnover(data.tb[year])),
            base=excess,
            account_code="674",
        )
    ]


@control(
    "C14-2",
    "C",
    "Shareholder advances stay within 1.5 × equity",
    "CGI art. 7-B",
    "high",
)
def c14_thin_cap(data, year):
    """Interest on the part of the average current account (462) above
    1.5 × equity (10 to 15, as the current app) is not deductible."""
    figures = _thin_cap(data, year)
    if figures["interest"] <= data.rates["tolerance"]:
        return []
    excess = figures["excess"]
    if excess <= data.rates["tolerance"]:
        return []
    return [
        finding(
            f"Average shareholder current account {fmt(figures['average'])} above 1.5 × equity "
            f"{fmt(figures['equity'])} = {fmt(figures['limit'])}: the interest on the excess, "
            f"{fmt(excess)} of {fmt(figures['after_rate'])}, is not deductible." + figures["note"],
            impact=excess * is_rate(data, turnover(data.tb[year])),
            base=excess,
            account_code="674",
        )
    ]


@control(
    "C14-3",
    "C",
    "Shareholder interest stays within 25 % of the result before tax, interest and depreciation",
    "CGI art. 7-B",
    "high",
)
def c14_earnings_stripping(data, year):
    """Shareholder interest left after C14-1 and C14-2 above 25 % of the
    result before tax + that interest + depreciation (68)."""
    tb = data.tb[year]
    figures = _thin_cap(data, year)
    if figures["interest"] <= data.rates["tolerance"]:
        return []
    ebitda = result_before_tax(tb) + figures["interest"] + closing(tb, ("68",))
    ratio = _rate(data, "earnings_stripping_ratio", EARNINGS_STRIPPING_RATIO)
    cap = max(ebitda, 0.0) * ratio
    remaining = figures["after_rate"] - figures["excess"]
    excess = remaining - cap
    if excess <= data.rates["tolerance"]:
        return []
    return [
        finding(
            f"Shareholder interest {fmt(remaining)} (after the rate and equity tests) above "
            f"{ratio:.0%} of the result before tax, interest and depreciation {fmt(ebitda)} "
            f"= {fmt(cap)}." + figures["note"],
            impact=excess * is_rate(data, turnover(tb)),
            base=excess,
            account_code="674",
        )
    ]


for _func in (c14_interest_rate, c14_thin_cap, c14_earnings_stripping):
    _func.__doc__ += _C14_DOC


# ----------------------------------------------------- C15, C16: fixed assets
@control(
    "C15",
    "C",
    "Small equipment from the capitalisation limit is capitalised",
    "CGI art. 7-D",
    "medium",
    needs=("gl",),
)
def c15_small_equipment(data, year):
    """Lines on small equipment (6054, 6056) at or above the limit, from the
    IS analysis *Small equipment*. When analyses are recorded for the year
    C1 includes the add-back and this finding carries no impact."""
    lines = [line for line in is_analyses.small_equipment(data, year) if line["add_back"]]
    if not lines:
        return []
    total = sum(line["add_back"] for line in lines)
    counted = _counted_in_c1(data, year, "small_equipment")
    return [
        finding(
            f"{len(lines)} small-equipment line(s) of {fmt(data.rates['small_equipment_limit'])} "
            f"or more, total {fmt(total)}, to capitalise and depreciate: "
            + top(
                f"{line['date']} {line['account_code']} {line['label']}: {fmt(line['amount'])}"
                for line in lines
            )
            + (COUNTED_IN_C1 if counted else ""),
            impact=0.0 if counted else total * is_rate(data, turnover(data.tb.get(year, []))),
            base=total,
            account_code="605",
        )
    ]


@control(
    "C16",
    "C",
    "Depreciation is booked every year, so that deferred depreciation stays deductible",
    "CGI art. 7-D",
    "medium",
    needs=("fa",),
)
def c16_omitted_depreciation(data, year):
    """Only depreciation booked in the accounts can be deferred in a loss
    year and set against later profits. Assets held before the year, with a
    CGI depreciation rate and a net value left, but no charge for the year:
    the omitted depreciation is lost and a later catch-up is not deductible
    (no tax impact for the year). The age of deferred depreciation
    (catalogue: 10 years) cannot be checked: no schedule of deferred
    depreciation is recorded."""
    omitted = []
    for r in data.fa[year]:
        acquired = r.get("acquisition_date")
        if r.get("depreciation_year") or (r.get("net_value") or 0.0) <= data.rates["tolerance"]:
            continue
        if acquired and acquired >= datetime.date(year, 1, 1):
            continue
        cat = classify_asset(r.get("name"), r.get("account_code"), r.get("gross_value"), data.rates)
        if cat.rate and (r.get("gross_value") or 0.0) > 0:
            omitted.append((r, min(r["gross_value"] * cat.rate, r["net_value"])))
    if not omitted:
        return []
    total = sum(charge for _r, charge in omitted)
    return [
        finding(
            f"{len(omitted)} asset(s) with no depreciation booked for the year, about "
            f"{fmt(total)} at the CGI rates: "
            + top(
                f"{r.get('asset_code') or ''} {r.get('name') or ''} (net {fmt(r['net_value'])})"
                for r, _c in omitted
            ),
            base=total,
            account_code="28",
        )
    ]


# --------------------------------------------------------- C17: tax losses
_BANK = re.compile(r"banq|bank|credit|microfinance")


def _carryforward_years(data):
    if _BANK.search(_norm(data.taxpayer.get("sector"))):
        return _rate(data, "deficit_carryforward_years_banks", DEFICIT_CARRYFORWARD_YEARS_BANKS)
    return _rate(data, "deficit_carryforward_years", DEFICIT_CARRYFORWARD_YEARS)


@control(
    "C17",
    "C",
    "Tax losses are carried forward no more than 4 years (6 for banks)",
    "CGI art. 12",
    "high",
)
def c17_loss_carryforward(data, year):
    """A profitable year (reconstructed taxable result > 0) that opens with
    accumulated losses (net debit on 12) or follows loss years of the case:
    those losses can only be set off when at most 4 years old (6 for credit
    institutions, from the taxpayer's sector). No schedule of losses by
    year of origin is recorded, so the finding asks for it and carries no
    impact; C22-2 measures an unexplained gap in the declared base."""
    tolerance = data.rates["tolerance"]
    if _taxable(data, year) <= tolerance:
        return []
    opening = sum(
        r["opening_debit"] - r["opening_credit"]
        for r in data.tb[year]
        if r["account_code"].startswith("12")
    )
    losses = [(y, _taxable(data, y)) for y in data.years if y < year and data.tb.get(y)]
    losses = [(y, amount) for y, amount in losses if amount < -tolerance]
    if opening <= tolerance and not losses:
        return []
    limit = _carryforward_years(data)
    parts = [f"accumulated losses brought forward {fmt(opening)}"] if opening > tolerance else []
    parts += [f"tax loss {y} {fmt(-amount)}" for y, amount in losses]
    return [
        finding(
            f"Profitable year with {'; '.join(parts)}: only losses of {year - limit} or later "
            f"({limit} years) can be set off; obtain the schedule of losses by year of origin.",
            base=max(opening, 0.0) + sum(-amount for _y, amount in losses),
            account_code="12",
        )
    ]


# ------------------------------------------------- C18: rent paid to shareholders
_RENT_EXCLUDED = ("6221", "6222", "6226")  # land, buildings, ground rent


@control(
    "C18",
    "C",
    "No rent for movable property paid to a shareholder",
    "CGI art. 7-A-2",
    "high",
    needs=("gl",),
)
def c18_shareholder_rent(data, year):
    """Rent (622, land and buildings excluded) paid to a shareholder.

    With shareholders recorded on the taxpayer, the rent's partner (else the
    shareholder account its entry credits) is matched to them: rent to a
    shareholder holding 10 % or more is not deductible, rent to a smaller
    shareholder is left alone.

    Rent that matches no recorded shareholder, and all rent when none is
    recorded, falls back on the ledger: its partner also appears on a
    shareholder account (46), or its entry credits one. The 10 % condition
    is then not checked: the auditor confirms it."""
    gl = data.gl[year]
    holders = _holdings(data)
    threshold = _rate(data, "shareholder_rent_holding_ratio", SHAREHOLDER_RENT_HOLDING_RATIO)
    shareholders = {
        is_analyses.normalise_name(r.get("partner"))
        for r in gl
        if r["account_code"].startswith("46") and r.get("partner")
    } - {""}
    entries = defaultdict(list)
    for r in gl:
        if r.get("entry_ref"):
            entries[(r.get("journal"), r["entry_ref"])].append(r)
    confirmed, owners, lines = [], {}, []
    for r in _expense_lines(data, year, ("622",), exclude=_RENT_EXCLUDED):
        partner = is_analyses.normalise_name(r.get("partner"))
        credited = [
            o
            for o in entries.get((r.get("journal"), r.get("entry_ref")), [])
            if o["account_code"].startswith("46") and o["credit"] > 0
        ]
        owner = match_party(r.get("partner"), holders)
        if owner is None and credited:
            owner = _same(
                match_party(o.get("partner"), holders)
                or match_party(o.get("account_name"), holders)
                for o in credited
            )
        if owner is not None:
            if _share(owner) >= threshold:
                confirmed.append(r)
                owners[owner["name"]] = owner
        elif (partner and partner in shareholders) or credited:
            lines.append(r)
    rate = is_rate(data, turnover(data.tb.get(year, [])))
    out = []
    if confirmed:
        total = _net(confirmed)
        names = ", ".join(f"{h['name']} {h['percentage']:g} %" for h in owners.values())
        out.append(
            finding(
                f"{len(confirmed)} rent line(s) for movable property paid to a shareholder "
                f"holding {threshold:.0%} or more ({names}), total {fmt(total)}, not "
                "deductible: " + _describe(confirmed),
                impact=total * rate,
                base=total,
                account_code="622",
            )
        )
    if lines:
        total = _net(lines)
        unknown = "; not among the recorded shareholders" if holders else ""
        out.append(
            finding(
                f"{len(lines)} rent line(s) for movable property paid to a shareholder, total "
                f"{fmt(total)} (not deductible if the shareholder holds 10 % or more{unknown}): "
                + _describe(lines),
                impact=total * rate,
                base=total,
                account_code="622",
            )
        )
    return out


# --------------------------------------------- C21, C22: annual IS return
@control(
    "C21",
    "C",
    "Tax credits set against the IS due are documented",
    "CGI art. 21 ter",
    "medium",
)
def c21_tax_credits(data, year):
    """Credits set against the year's IS = IS booked (89) − IS payable at
    closing (credit on 441), assuming the previous year's balance was
    settled during the year. They must not exceed the IS instalments
    declared for the year (1 % tolerance). Withholding suffered (précompte,
    TSR) is not recorded as such: the finding asks for the certificates.
    Runs only when IS instalment returns are recorded for the year."""
    instalments = _instalment_returns(data, year)
    if not instalments:
        return []
    tb = data.tb[year]
    booked = closing(tb, ("89",))
    if booked <= data.rates["tolerance"]:
        return []
    payable = -closing(tb, ("441",))
    credits = booked - payable
    declared = sum(r["tax_due"] or 0.0 for r in instalments)
    excess = credits - declared
    if excess <= max(data.rates["tolerance"], booked * INSTALMENT_TOLERANCE):
        return []
    return [
        finding(
            f"IS booked {fmt(booked)}, IS payable at closing (441) {fmt(payable)}: credits of "
            f"{fmt(credits)} set off, but instalments declared total {fmt(declared)}; "
            f"{fmt(excess)} to support with withholding certificates (précompte, TSR).",
            impact=excess,
            base=credits,
            account_code="441",
        )
    ]


def _annual_is_returns(data, year):
    """Annual IS returns (DSF) of the year: tax type *IS* (or *IS instalment*
    for returns entered before that type existed),
    document *annual*. ``base`` is read as the taxable result declared and
    ``tax_due`` as the IS declared."""
    return [
        r
        for r in data.returns
        if r["tax_type"] in ("is", "is_instalment")
        and r.get("document_kind") == "annual"
        and (r.get("fiscal_year") == year or (r.get("period") and r["period"].year == year))
    ]


@control(
    "C22-1",
    "C",
    "IS declared in the annual return matches the IS booked",
    "Cross-control",
    "high",
)
def c22_declared_tax(data, year):
    """Annual return IS against the IS booked (89). Only a declared amount
    below the booked IS has a tax impact."""
    returns = _annual_is_returns(data, year)
    if not returns:
        return []
    declared = sum(r["tax_due"] or 0.0 for r in returns)
    booked = closing(data.tb[year], ("89",))
    gap = booked - declared
    if abs(gap) <= data.rates["tolerance"]:
        return []
    return [
        finding(
            f"IS declared in the annual return {fmt(declared)}, IS booked (89) {fmt(booked)}: "
            f"gap {fmt(gap)}.",
            impact=max(gap, 0.0),
            base=abs(gap),
            account_code="89",
        )
    ]


@control(
    "C22-2",
    "C",
    "Taxable result declared in the annual return matches the trial balance",
    "Cross-control",
    "high",
)
def c22_declared_base(data, year):
    """Declared taxable result (annual return base, when filled in) against
    the reconstruction (TB result + IS-analysis add-backs), less the tax
    losses of earlier case years within the carry-forward period (1 %
    tolerance). When that period starts before the case years, earlier
    losses may explain the gap: the finding then carries no impact and
    refers to C17."""
    returns = [r for r in _annual_is_returns(data, year) if r["base"]]
    if not returns:
        return []
    declared = sum(r["base"] for r in returns)
    taxable = _taxable(data, year)
    limit = _carryforward_years(data)
    window = range(year - limit, year)
    losses = sum(-min(_taxable(data, y), 0.0) for y in window if y in data.years and data.tb.get(y))
    gap = taxable - losses - declared
    tolerance = _rate(data, "annual_return_tolerance", ANNUAL_RETURN_TOLERANCE)
    if gap <= max(data.rates["tolerance"], abs(taxable) * tolerance):
        return []
    complete = all(y in data.years and data.tb.get(y) for y in window)
    note = "" if complete else f" Losses from before {min(data.years)} may explain it: see C17."
    return [
        finding(
            f"Taxable result declared {fmt(declared)}, reconstructed {fmt(taxable)} "
            f"(result before tax + IS add-backs), less case losses of the last {limit} years "
            f"{fmt(losses)}: {fmt(gap)} not declared." + note,
            impact=gap * is_rate(data, turnover(data.tb[year])) if complete else 0.0,
            base=gap,
        )
    ]
