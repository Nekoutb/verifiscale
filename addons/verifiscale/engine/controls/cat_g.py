"""Category G: cross-checks and consistency between accounts and returns.

Each control compares independent sources (trial balance, ledger, declared
returns, payment proofs, supplier invoices). A control whose second source is
absent returns nothing: the existence of the returns themselves is checked
in categories D, E and I.
"""

import datetime
import re
from collections import defaultdict

from ..core import closing, control, finding, fmt, movement, result_before_tax, top, turnover
from ..is_analyses import normalise_name
from .cat_a import movements
from .cat_d import vat_books

# Relative gap tolerated between two sources of one figure (rate key
# "cross_check_ratio"): 1 % of the reference figure.
CROSS_CHECK_RATIO = 0.01
# G4: year-on-year change of a ratio that raises an alert (> 20 %), and the
# smallest change in percentage points worth reporting.
RATIO_CHANGE_ALERT = 0.20
RATIO_MIN_POINTS = 0.01
# G3 / G10: sector benchmarks. None are published in the CGI; the user
# provides them as rate keys, keyed by a word of the taxpayer's sector:
#   "sector_margin_benchmarks": {"commerce": (0.10, 0.35), ...}  (gross margin range)
#   "sector_tax_effort_benchmarks": {"commerce": 0.05, ...}      (minimum taxes / turnover)
SECTOR_MARGIN_BENCHMARKS = {}
SECTOR_TAX_EFFORT_BENCHMARKS = {}
# G9: a sale and a purchase of the same amount with one partner within this
# many days is a cycle; amounts below the minimum are ignored.
CYCLE_WINDOW_DAYS = 31
CYCLE_MIN_AMOUNT = 100_000
# G12: IRCM on dividends, 15 % + 10 % CAC (CGI art. 70); the 10 % and 30 %
# cases are rate keys (rates.py).
IRCM_RATE = 0.165
# G14: TSR general rate (CGI art. 225); reduced rates 10 % and 3 % exist.
TSR_RATE = 0.15

TREASURY = ("50", "51", "52", "53", "54", "55", "56", "57")
# G8: sales outside the Region in the SYSCOHADA chart (7012 and 7014 goods,
# 7022 and 7024 finished products... 7062 and 7064 services): exports.
EXPORT_SALES = re.compile(r"^70[1-6][24]")
SALARIES = ("661", "662", "663")
SERVICES = ("62", "63")
FOREIGN = re.compile(
    r"non[\s-]?r[ée]sident|nonresident|[ée]tranger|foreign|abroad|offshore|overseas|"
    r"hors[\s-]cemac",
    re.IGNORECASE,
)


def _ratio_tolerance(data, reference):
    ratio = data.rates.get("cross_check_ratio", CROSS_CHECK_RATIO)
    return max(data.rates["tolerance"], abs(reference) * ratio)


def _year_of(ret):
    return ret.get("fiscal_year") or (ret["period"].year if ret.get("period") else None)


def _returns(data, year, tax_type, kinds=("monthly", "dmm")):
    return [
        r
        for r in data.returns
        if r["tax_type"] == tax_type and r["document_kind"] in kinds and _year_of(r) == year
    ]


def _has_returns(data, year):
    """Returns were captured for the year: their absence means something."""
    return any(_year_of(r) == year and r["document_kind"] != "notice" for r in data.returns)


def _sector_value(data, table):
    sector = (data.taxpayer.get("sector") or "").lower()
    for word, value in table.items():
        if word.lower() in sector:
            return word, value
    return None, None


# --------------------------------------------------------------------- G1
@control("G1", "G", "Turnover declared for VAT matches the books", "Cross-control", "high")
def g1_turnover(data, year):
    """Three-way turnover check: taxable sales declared on the monthly VAT
    returns (sum of the bases), turnover in the books (class 70) and the
    turnover of the annual return (annual VAT return captured). Exempt and
    export sales, when declared outside the base, explain a gap. The monthly
    detail is the VAT reconciliation and D16; missing months are D17.

    No impact: the turnover not declared is the base; the VAT not declared
    over the year is measured on the VAT accounts by D27, which carries it."""
    books = turnover(data.tb[year])
    monthly = _returns(data, year, "tva")
    annual = _returns(data, year, "tva", kinds=("annual",))
    if not monthly and not annual or books <= 0:
        return []
    tol = _ratio_tolerance(data, books)
    parts, gaps = [f"books (class 70) {fmt(books)}"], []
    if monthly:
        declared = sum(r["base"] or 0.0 for r in monthly)
        months = len({r["period"].month for r in monthly if r.get("period")})
        parts.append(f"monthly VAT returns {fmt(declared)} ({months} month(s))")
        gaps.append(books - declared)
    if annual:
        declared_annual = sum(r["base"] or 0.0 for r in annual)
        parts.append(f"annual return {fmt(declared_annual)}")
        gaps.append(books - declared_annual)
        if monthly and abs(declared - declared_annual) > tol:
            parts.append(f"monthly and annual differ by {fmt(declared - declared_annual)}")
    if all(abs(g) <= tol for g in gaps) and len(parts) <= len(gaps) + 1:
        return []
    shortfall = max(gaps[0], 0.0)
    vat = shortfall * data.rates["vat_rate"]
    note = f" (VAT at the standard rate {fmt(vat)}: see D27)" if shortfall else ""
    return [
        finding(
            "Turnover: " + "; ".join(parts) + f". Undeclared turnover {fmt(shortfall)}{note}.",
            base=shortfall,
            account_code="70",
        )
    ]


# --------------------------------------------------------------------- G3
def _goods_margin(tb):
    sales = -closing(tb, ("701",))
    cost = closing(tb, ("601",)) + closing(tb, ("6031",))
    return sales, cost


@control("G3", "G", "Gross margin on goods is plausible", "Analyse", "medium")
def g3_gross_margin(data, year):
    """Gross margin on goods = (sales 701 − purchases 601 − variation 6031)
    / sales. Flags goods sold below cost, and a margin outside the sector
    range when the user has given one (rate key sector_margin_benchmarks: no
    official benchmark is published, none is assumed)."""
    sales, cost = _goods_margin(data.tb[year])
    if sales <= 0 or not cost:
        return []
    margin = (sales - cost) / sales
    text = f"Sales of goods {fmt(sales)}, cost of goods sold {fmt(cost)}: margin {margin:.1%}"
    if sales - cost < -data.rates["tolerance"]:
        return [
            finding(
                text + ". Goods sold below cost: unrecorded sales or overstated purchases.",
                base=cost - sales,
                account_code="701",
            )
        ]
    table = data.rates.get("sector_margin_benchmarks", SECTOR_MARGIN_BENCHMARKS)
    word, bounds = _sector_value(data, table)
    if bounds and not bounds[0] <= margin <= bounds[1]:
        expected = sales * bounds[0]
        return [
            finding(
                text + f", outside the '{word}' sector range {bounds[0]:.0%}-{bounds[1]:.0%}.",
                base=max(expected - (sales - cost), 0.0),
                account_code="701",
            )
        ]
    return []


# --------------------------------------------------------------------- G4
def _ratios(tb):
    sales = turnover(tb)
    if sales <= 0:
        return None
    goods_sales, goods_cost = _goods_margin(tb)
    ratios = {
        "Personnel / turnover": closing(tb, ("66",)) / sales,
        "External services / turnover": closing(tb, SERVICES) / sales,
        "Financial charges / turnover": closing(tb, ("67",)) / sales,
        "Result before tax / turnover": result_before_tax(tb) / sales,
    }
    if goods_sales > 0 and goods_cost:
        ratios["Gross margin on goods"] = (goods_sales - goods_cost) / goods_sales
    return sales, ratios


@control("G4", "G", "Main ratios are stable from one year to the next", "Analyse", "medium")
def g4_ratio_changes(data, year):
    """Turnover and the main ratios against the previous year (its trial
    balance must be in the case): a change above 20 % (and of at least one
    percentage point for ratios) is reported for explanation."""
    prior = data.tb.get(year - 1)
    current = _ratios(data.tb[year])
    previous = _ratios(prior) if prior else None
    if not current or not previous:
        return []
    (sales, ratios), (prior_sales, prior_ratios) = current, previous
    alert = data.rates.get("ratio_change_alert", RATIO_CHANGE_ALERT)
    moved = []
    change = (sales - prior_sales) / prior_sales
    if abs(change) > alert:
        moved.append(f"Turnover {fmt(prior_sales)} → {fmt(sales)} ({change:+.0%})")
    for name, value in ratios.items():
        old = prior_ratios.get(name)
        if old is None or abs(value - old) < RATIO_MIN_POINTS:
            continue
        if not old or abs(value - old) / abs(old) > alert:
            moved.append(f"{name} {old:.1%} → {value:.1%}")
    if moved:
        return [finding(f"Changes against {year - 1} above {alert:.0%}: " + "; ".join(moved) + ".")]
    return []


# --------------------------------------------------------------------- G5
@control(
    "G5", "G", "Stocks, purchases and cost of goods sold are consistent", "Cross-control", "high"
)
def g5_stock_consistency(data, year):
    """Cost of goods sold = opening stock + purchases − closing stock (goods:
    31, 601, 701). B3 checks that the variation account (6031) equals the
    change in stock; this control checks the formula against the sales: the
    closing stock cannot exceed opening stock + purchases, and goods consumed
    without any sale of goods point to unrecorded sales."""
    tb = data.tb[year]
    opening = sum(
        r["opening_debit"] - r["opening_credit"] for r in tb if r["account_code"].startswith("31")
    )
    final = closing(tb, ("31",))
    purchases = closing(tb, ("601",))
    if not (opening or final or purchases):
        return []
    cost = opening + purchases - final
    sales = -closing(tb, ("701",))
    tol = data.rates["tolerance"]
    text = (
        f"Opening stock {fmt(opening)} + purchases {fmt(purchases)} − closing stock "
        f"{fmt(final)} = cost of goods sold {fmt(cost)}"
    )
    if cost < -tol:
        return [
            finding(
                text + ": the closing stock exceeds what was available (overstated stock or "
                "unrecorded purchases).",
                base=-cost,
                account_code="31",
            )
        ]
    if cost > tol and sales <= tol:
        return [
            finding(
                text + ", but no sale of goods (701) is booked: unrecorded sales?",
                impact=cost * data.rates["vat_rate"],
                base=cost,
                account_code="701",
            )
        ]
    return []


# --------------------------------------------------------------------- G6
@control("G6", "G", "Change in cash matches the cash flows booked", "Cross-control", "medium")
def g6_treasury(data, year):
    """The change in treasury (50-57, closing − opening) equals the net flows
    booked in the ledger on the same accounts (opening entries apart: they
    are balances, not flows), and internal transfers (58) are cleared at year
    end. The flows test needs the ledger."""
    tb = data.tb[year]
    tol = data.rates["tolerance"]
    results = []
    opening = sum(
        r["opening_debit"] - r["opening_credit"]
        for r in tb
        if r["account_code"].startswith(TREASURY)
    )
    change = closing(tb, TREASURY) - opening
    gl = [r for r in movements(data.gl.get(year, [])) if r["account_code"].startswith(TREASURY)]
    if gl:
        flows = sum(r["debit"] - r["credit"] for r in gl)
        if abs(change - flows) > tol:
            results.append(
                finding(
                    f"Treasury moved by {fmt(change)} in the trial balance, flows booked in the "
                    f"ledger {fmt(flows)}: gap {fmt(change - flows)}.",
                    base=abs(change - flows),
                    account_code="5",
                )
            )
    transfers = closing(tb, ("58",))
    if abs(transfers) > tol:
        results.append(
            finding(
                f"Internal transfers (58) not cleared at year end: {fmt(transfers)}.",
                base=abs(transfers),
                account_code="58",
            )
        )
    return results


# --------------------------------------------------------------------- G7
@control("G7", "G", "Personnel costs match the payroll returns", "Cross-control", "high")
def g7_payroll_returns(data, year):
    """Salaries booked (661-663) against the gross salaries declared on the
    monthly payroll returns (DIPE: IRPP returns' base). Without IRPP returns,
    the CNPS returns are used, but only a declared base above the books is
    flagged: the CNPS base is capped. The payroll register against the
    accounts is E10."""
    books = closing(data.tb[year], SALARIES)
    irpp = _returns(data, year, "irpp")
    cnps = _returns(data, year, "cnps")
    if books <= 0 or not (irpp or cnps):
        return []
    source = irpp or cnps
    label = "DIPE (IRPP returns)" if irpp else "CNPS returns"
    declared = sum(r["base"] or 0.0 for r in source)
    gap = books - declared
    if abs(gap) <= _ratio_tolerance(data, books) or (not irpp and gap > 0):
        return []
    side = "salaries not declared" if gap > 0 else "declared above the books"
    return [
        finding(
            f"Salaries booked (661-663) {fmt(books)}, declared on the {label} {fmt(declared)}: "
            f"{side} {fmt(abs(gap))}.",
            base=abs(gap),
            account_code="66",
        )
    ]


# --------------------------------------------------------------------- G9
@control(
    "G9",
    "G",
    "No sale-purchase cycle with a related partner",
    "Anti-fraude",
    "high",
    needs=("gl",),
)
def g9_cycles(data, year):
    """A partner both customer (41 debit) and supplier (40 credit) for the
    same amount within 31 days: a round trip that can inflate turnover or
    deductible purchases. Partners are compared by normalised name; lines
    without a partner are ignored."""
    window = datetime.timedelta(days=CYCLE_WINDOW_DAYS)
    tol = data.rates["tolerance"]
    sales, purchases = defaultdict(list), defaultdict(list)
    for r in data.gl[year]:
        partner = normalise_name(r.get("partner"))
        if not partner or not r.get("date"):
            continue
        if r["account_code"].startswith("41") and r["debit"] >= CYCLE_MIN_AMOUNT:
            sales[partner].append(r)
        elif r["account_code"].startswith("40") and r["credit"] >= CYCLE_MIN_AMOUNT:
            purchases[partner].append(r)
    results = []
    for partner in sorted(set(sales) & set(purchases)):
        pairs = [
            (s, p)
            for s in sales[partner]
            for p in purchases[partner]
            if abs(s["debit"] - p["credit"]) <= tol and abs(s["date"] - p["date"]) <= window
        ]
        if pairs:
            name = pairs[0][0].get("partner")
            results.append(
                finding(
                    f"{name}: {len(pairs)} sale(s) matched by a purchase of the same amount "
                    "within 31 days: "
                    + top(
                        f"sold {s['date']}, bought {p['date']}: {fmt(s['debit'])}" for s, p in pairs
                    ),
                    base=sum(s["debit"] for s, _p in pairs),
                    account_code="41",
                )
            )
    return results


# --------------------------------------------------------------------- G10
def _tax_effort(data, year, tb):
    taxes = sum(
        r["tax_due"] or 0.0
        for r in data.returns
        if _year_of(r) == year and r["tax_type"] != "cnps" and r["document_kind"] != "notice"
    )
    sales = turnover(tb) if tb else 0.0
    if not taxes or sales <= 0:
        return None
    return taxes, sales, taxes / sales


@control("G10", "G", "Tax effort is consistent", "Analyse", "low")
def g10_tax_effort(data, year):
    """Tax effort = taxes declared on the year's returns (social
    contributions excluded) / turnover. Compared with the sector minimum when
    the user has given one (rate key sector_tax_effort_benchmarks), else with
    the previous year: a fall above 20 % is reported."""
    effort = _tax_effort(data, year, data.tb[year])
    if not effort:
        return []
    taxes, sales, ratio = effort
    text = f"Taxes declared {fmt(taxes)} / turnover {fmt(sales)} = {ratio:.2%}"
    table = data.rates.get("sector_tax_effort_benchmarks", SECTOR_TAX_EFFORT_BENCHMARKS)
    word, minimum = _sector_value(data, table)
    if minimum is not None:
        if ratio < minimum:
            return [finding(text + f", below the '{word}' sector minimum {minimum:.2%}.")]
        return []
    prior = _tax_effort(data, year - 1, data.tb.get(year - 1))
    alert = data.rates.get("ratio_change_alert", RATIO_CHANGE_ALERT)
    if prior and (prior[2] - ratio) / prior[2] > alert:
        return [finding(text + f", down from {prior[2]:.2%} in {year - 1}.")]
    return []


# --------------------------------------------------------------------- G11
@control("G11", "G", "IS instalments paid match the instalments due", "CGI art. 21", "high")
def g11_is_instalments(data, year):
    """Instalments due = instalment rate × turnover of the year (CGI 2025 art.
    21: monthly instalments of 2.2 % of turnover, 5.5 % under the simplified
    regime; the catalogue's "1/4 × IS N-1" predates that rule). Paid = proofs
    linked to the year's IS instalment returns, plus unlinked IS instalment
    proofs dated February of the year to January of the next. Runs only when
    instalment returns or proofs were captured (their existence is I6).

    The yearly gap holds what two detailed controls already count: the
    instalments declared below the rate, month by month (C2-1, which needs
    the ledger) and the declared instalments left unpaid (C20-1, which needs
    instalment payment proofs). The impact here is only what they cannot
    count for lack of their data."""
    rates = data.rates["minimum_tax_rate"]
    rate = rates.get(data.regime, rates["default"])
    returns = _returns(data, year, "is_instalment", kinds=("monthly", "dmm", "annual"))
    start, end = datetime.date(year, 2, 1), datetime.date(year + 1, 1, 31)
    loose = [
        p
        for p in data.proofs
        if p["tax_type"] == "is_instalment"
        and not p.get("return_id")
        and p.get("date")
        and start <= p["date"] <= end
    ]
    if not returns and not loose:
        return []
    sales = turnover(data.tb[year])
    due = max(sales, 0.0) * rate
    paid = sum(r["tax_paid"] or 0.0 for r in returns) + sum(p["amount"] for p in loose)
    declared = sum(r["tax_due"] or 0.0 for r in returns)
    shortfall = due - paid
    if shortfall <= _ratio_tolerance(data, due):
        return []
    counted, notes = 0.0, []
    # C2-1 runs on the ledger once a return of the year is entered.
    dated = any(r.get("period") and r["period"].year == year for r in data.returns)
    if data.gl.get(year) and dated and due > declared:
        counted += due - declared
        notes.append(f"{fmt(due - declared)} declared below the rate (C2-1)")
    if declared > paid and any(p["tax_type"] == "is_instalment" for p in data.proofs):
        counted += declared - paid
        notes.append(f"{fmt(declared - paid)} declared and not paid (C20-1)")
    note = f" Counted by the detailed controls: {'; '.join(notes)}." if notes else ""
    return [
        finding(
            f"Instalments due {rate:.1%} × turnover {fmt(sales)} = {fmt(due)}; declared "
            f"{fmt(declared)}, paid {fmt(paid)}: {fmt(shortfall)} unpaid.{note}",
            impact=max(shortfall - counted, 0.0),
            base=shortfall,
            account_code="449",
        )
    ]


def _ircm_dividend_rates(data, year):
    """(rate for resident shareholders, weighted rate due, explanation) for
    the dividends of ``year`` (CGI art. 70). ``ircm_rate``, when set, forces
    the resident rate."""
    rates = data.rates
    if "ircm_rate" in rates:
        base_rate, basis = rates["ircm_rate"], "rate set for the case"
    else:
        tb = data.tb.get(year) or []
        if tb:
            sales = turnover(tb)
        else:
            sales = sum(
                r["credit"] - r["debit"]
                for r in data.gl.get(year, [])
                if r["account_code"].startswith("70")
            )
        limit = rates.get("ircm_dividend_reduced_turnover_limit", 3_000_000_000)
        if 0 < sales <= limit:
            base_rate = rates.get("ircm_dividend_rate_reduced", 0.11)
            basis = f"turnover {fmt(sales)} within {fmt(limit)}"
        else:
            base_rate = rates.get("ircm_dividend_rate", IRCM_RATE)
            basis = "general rate"
    haven = sum(
        s.get("percentage") or 0.0
        for s in (data.taxpayer or {}).get("shareholders", [])
        if s.get("tax_haven")
    )
    haven = min(max(haven, 0.0), 100.0) / 100
    if not haven:
        return base_rate, base_rate, basis
    haven_rate = rates.get("ircm_tax_haven_rate", 0.33)
    rate = haven * haven_rate + (1 - haven) * base_rate
    return base_rate, rate, f"{basis}; {haven:.0%} held from tax havens at {haven_rate:.0%}"


# --------------------------------------------------------------------- G12
@control(
    "G12",
    "G",
    "Dividends paid bear IRCM withheld and declared",
    "CGI art. 70",
    "high",
    needs=("gl",),
)
def g12_dividends(data, year):
    """Dividends distributed in the year (credits on 465 Associés, dividendes
    à payer; debits on 6587 per the catalogue) bear IRCM, declared on the
    IRCM returns (CGI art. 70): 16.5 % (15 % + CAC), 11 % (10 % + CAC) when
    the company's turnover of the year is at most 3 bn, 33 % (30 % + CAC) on
    the share of shareholders flagged as resident in a tax haven (art. 8
    ter). The due rate weights those rates by the shareholders' holdings.
    IRCM declared on other income (interest) raises the declared figure and
    can hide a shortfall on the dividends: each IRCM return is therefore also
    checked on its own, tax declared against the lowest applicable rate of
    its base. The larger of the two shortfalls is the impact (a reduced
    treaty rate, when it applies, explains it). Runs only when returns were
    captured for the year."""
    if not _has_returns(data, year):
        return []
    gl = data.gl[year]
    dividends = sum(r["credit"] for r in gl if r["account_code"].startswith("465")) + sum(
        r["debit"] - r["credit"] for r in gl if r["account_code"].startswith("6587")
    )
    if dividends <= data.rates["tolerance"]:
        return []
    base_rate, rate, basis = _ircm_dividend_rates(data, year)
    tol = data.rates["tolerance"]
    due = dividends * rate
    returns = [
        r
        for r in data.returns
        if r["tax_type"] == "ircm" and _year_of(r) == year and r["document_kind"] != "notice"
    ]
    declared = sum(r["tax_due"] or 0.0 for r in returns)
    shortfall = max(due - declared, 0.0)
    low = [
        (r, (r["base"] or 0.0) * base_rate - (r["tax_due"] or 0.0))
        for r in returns
        if (r["base"] or 0.0) * base_rate - (r["tax_due"] or 0.0) > tol
    ]
    below_rate = sum(gap for _r, gap in low)
    if max(shortfall, below_rate) <= tol:
        return []
    text = (
        f"Dividends {fmt(dividends)} × {rate:.2%} ({basis}) = IRCM {fmt(due)}; declared "
        f"{fmt(declared)}: {fmt(shortfall)} not declared."
    )
    if low:
        text += f" IRCM declared below {base_rate:.1%} of its base by {fmt(below_rate)}: " + top(
            f"{r['period']:%m/%Y} base {fmt(r['base'])}, IRCM {fmt(r['tax_due'])}"
            for r, _gap in low
        )
    return [
        finding(
            text,
            impact=max(shortfall, below_rate),
            base=dividends,
            account_code="465",
        )
    ]


# --------------------------------------------------------------------- G13
@control("G13", "G", "Rents paid bear the rent withholding", "CGI art. 92-93", "medium")
def g13_rents(data, year):
    """Rents of land and buildings booked (6221-6222, or 622 when not
    detailed) while no rent withholding is declared for the year. The rate
    and exhaustiveness of the withholding are E16. Runs only when returns
    were captured for the year."""
    tb = data.tb[year]
    if not _has_returns(data, year):
        return []
    detailed = ("6221", "6222")
    if any(r["account_code"].startswith(detailed) for r in tb):
        rents = closing(tb, detailed)
    else:
        rents = closing(tb, ("622",), exclude=("6223", "6224", "6225", "6226", "6228"))
    if rents <= data.rates["tolerance"]:
        return []
    declared = sum(
        r["tax_due"] or 0.0
        for r in data.returns
        if r["tax_type"] == "rent_withholding" and _year_of(r) == year
    )
    if declared:
        return []
    return [
        finding(
            f"Rents booked {fmt(rents)}, no rent withholding declared for {year}.",
            base=rents,
            account_code="622",
        )
    ]


# --------------------------------------------------------------------- G14
@control("G14", "G", "Services from non-residents bear the TSR", "CGI art. 225", "high")
def g14_foreign_services(data, year):
    """Services from non-residents: ledger debits on 62-63 whose label or
    partner names a non-resident, and imported invoices booked to 62-63. The
    TSR declared for the year must reach 15 % of them (reduced rates of 10 %
    and 3 % apply to some services: the auditor qualifies them; rate checks
    are E8). Runs only when returns were captured for the year."""
    if not _has_returns(data, year):
        return []
    lines = [
        r
        for r in data.gl.get(year, [])
        if r["account_code"].startswith(SERVICES)
        and r["debit"]
        and FOREIGN.search(f"{r.get('label') or ''} {r.get('partner') or ''}")
    ]
    refs = {r.get("entry_ref") for r in lines if r.get("entry_ref")}
    invoices = [
        inv
        for inv in data.invoices.get(year, [])
        if inv.get("is_import")
        and (inv.get("account_code") or "").startswith(SERVICES)
        and inv.get("entry_ref") not in refs
    ]
    items = [f"{r['date']} {r.get('label') or r['account_code']}: {fmt(r['debit'])}" for r in lines]
    items += [
        f"{inv.get('supplier_name') or '?'} n° {inv.get('invoice_number') or '?'}: "
        f"{fmt(inv.get('amount_untaxed') or 0.0)}"
        for inv in invoices
    ]
    base = sum(r["debit"] for r in lines) + sum(
        inv.get("amount_untaxed") or 0.0 for inv in invoices
    )
    if base <= data.rates["tolerance"]:
        return []
    rate = data.rates.get("tsr_rate", TSR_RATE)
    due = base * rate
    declared = sum(
        r["tax_due"] or 0.0
        for r in data.returns
        if r["tax_type"] == "tsr" and _year_of(r) == year and r["document_kind"] != "notice"
    )
    shortfall = due - declared
    if shortfall <= data.rates["tolerance"]:
        return []
    note = "no TSR declared" if not declared else f"TSR declared {fmt(declared)}"
    return [
        finding(
            f"Services from non-residents {fmt(base)} × {rate:.0%} = TSR {fmt(due)}; {note}. "
            + top(items),
            impact=shortfall,
            base=base,
            account_code="62",
        )
    ]


# --------------------------------------------------------------------- G8, G2
@control("G8", "G", "VAT collected matches taxable sales", "Analyse", "medium")
def g8_vat_collected(data, year):
    """Theoretical VAT on the period's sales (70) against the VAT collected
    (443, before its settlement into 444): the effective VAT rate on turnover.
    Sales booked outside the Region (SYSCOHADA 7012, 7014, 7022... 7064) are
    exports, taxed at the zero rate, and left out of the expected VAT. Other
    exempt or export sales are not known here and must be explained."""
    tb = data.tb[year]
    rate = data.rates["vat_rate"]
    sales = -movement(tb, ("70",)) or -closing(tb, ("70",))
    export_rows = [r for r in tb if EXPORT_SALES.match(r["account_code"])]
    exports = -movement(export_rows, ("70",)) or -closing(export_rows, ("70",))
    exports = min(max(exports, 0.0), max(sales, 0.0))
    collected, _deducted = vat_books(data, year, closing_fallback=True)
    expected = max(sales - exports, 0.0) * rate
    gap = expected - collected
    if gap > data.rates["tolerance"] and sales > 0:
        local = (
            f"Sales {fmt(sales)} less exports (70x2, 70x4) {fmt(exports)} = {fmt(sales - exports)}"
            if exports
            else f"Sales {fmt(sales)}"
        )
        return [
            finding(
                f"{local} × {rate:.2%} = {fmt(expected)} expected, "
                f"VAT collected (443) {fmt(collected)}; gap {fmt(gap)} (unless exempt or export "
                "sales explain it).",
                impact=gap,
                base=gap / rate,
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
    """Deductible VAT (445, before its settlement into 444) cannot exceed the
    VAT rate on purchases and investments of the period."""
    tb = data.tb[year]
    purchases = movement(tb, ("60", "61", "62", "63", "21", "22", "23", "24"), exclude=("603",))
    _collected, deducted = vat_books(data, year, closing_fallback=True)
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
