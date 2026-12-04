"""Category D: VAT (TVA).

Data used: trial balance (TB), general ledger (GL), fixed-asset register (FA),
supplier invoices, the declared returns (``data.returns``) and the payment
proofs (``data.proofs``).

A VAT return carries the declared turnover (``base``), the net VAT of the month
(``tax_due`` = collected − deductible − credit brought forward) and, when the
auditor entered it, the split printed on the return (``vat_collected``,
``vat_deductible``, ``vat_deductible_assets``, ``vat_credit_forward``). Months
with the split are compared exactly; months without it are estimated
(per month):

* D15: net VAT of the books (443 − 445) against the declared net VAT;
* D22: VAT collected in the books (443) against the VAT collected declared,
  else declared turnover × VAT rate;
* D23: deductible VAT on goods and services declared against the books
  (445 except 4451), else the deductible VAT implied by the return
  (turnover × rate − net VAT) against all of 445;
* D24: deductible VAT on assets declared against the books (4451).

Those detailed gaps carry no impact: D27 consolidates the year and alone
carries the VAT not declared, so nothing is counted twice. Payment checks
(D19, D21) follow D3: they report the unpaid amount as base, not as impact.

Return-based controls register ``needs=()`` (run every year) and stay silent
when no VAT return is imported. Missing returns (D17) and the yearly synthesis
(D27) only run when at least one VAT return was imported for the case: with
none, "not filed" cannot be told apart from "not imported yet".
"""

import datetime
import re
import unicodedata
from collections import defaultdict

from ..core import add_months, closing, control, finding, fmt, movement, starts, top, turnover

# ------------------------------------------------------------------ rates
# Read with data.rates.get(key, DEFAULT) so that rates.py may override them.
VAT_REGIME_THRESHOLD = 50_000_000  # CGI art. 132: real regime (VAT) from 50 M turnover
VAT_FILING_DAY = 15  # CGI art. 149-150: return and payment by the 15th of the next month
VAT_DEDUCTION_YEARS = 2  # CGI art. 143: deduction until the end of the 2nd following year
VAT_PRORATA_MIN = 0.10  # CGI art. 147: below a 10 % prorata no deduction is allowed
VAT_ASSET_FIFTHS = 5  # CGI art. 145: deduction on assets vests by fifths over 5 years
VAT_RATE_TOLERANCE = 0.005  # D1: entry rate accepted within ± 0.5 point of the legal rate
CASH_PAYMENT_LIMIT = 100_000  # CGI art. 143: invoices from 100 000 paid in cash

COLLECTED = ("443",)  # TVA facturée
DEDUCTIBLE = ("445",)  # TVA récupérable
ASSET_VAT = ("4451",)  # TVA récupérable sur immobilisations (SYSCOHADA Révisé)
VAT_CREDIT = ("4449",)  # État, crédit de TVA à reporter
FIXED_ASSETS = ("21", "23", "24")  # depreciable fixed assets (land 22 bears no VAT)
NON_REAL_REGIMES = ("simplifie", "simplified", "liberatoire")
MONTHLY_KINDS = ("monthly", "dmm")


# ---------------------------------------------------------------- helpers
def _norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _rate(data, key, default):
    return data.rates.get(key, default)


def _regime(data):
    return (data.taxpayer or {}).get("regime") or data.regime or "reel"


def _vat_returns(data):
    return [
        r
        for r in data.returns
        if r.get("tax_type") == "tva"
        and r.get("document_kind") in MONTHLY_KINDS
        and r.get("period")
    ]


SPLIT_FIELDS = ("vat_collected", "vat_deductible", "vat_deductible_assets")


def _split(rets):
    """True when every return of the month carries the collected / deductible split."""
    return all(any(r.get(f) for f in SPLIT_FIELDS) for r in rets)


def _sum(rets, field):
    return sum(r.get(field) or 0.0 for r in rets)


def _declared_net(rets):
    """Net VAT of the month before the credit brought forward (collected −
    deductible), comparable with the ledger movements of the month."""
    return sum((r["tax_due"] or 0.0) + (r.get("vat_credit_forward") or 0.0) for r in rets)


def _returns_by_month(data, year):
    months = defaultdict(list)
    for r in _vat_returns(data):
        if r["period"].year == year:
            months[r["period"].month].append(r)
    return months


def _deadline(data, period):
    day = _rate(data, "vat_filing_day", VAT_FILING_DAY)
    return add_months(period.replace(day=1), 1).replace(day=day)


def _label(period):
    return period.strftime("%m/%Y")


def _gl_months(data, year, prefixes, credit=True):
    """Net GL amounts by month of ``year`` (credit − debit when ``credit``)."""
    months = defaultdict(float)
    for r in data.gl.get(year, []):
        if r.get("date") and r["date"].year == year and starts(r["account_code"], prefixes):
            amount = r["credit"] - r["debit"]
            months[r["date"].month] += amount if credit else -amount
    return months


def _entries(gl):
    """GL lines grouped by journal entry (lines without a reference are left out)."""
    entries = defaultdict(list)
    for r in gl:
        if r.get("entry_ref"):
            entries[(r.get("journal") or "", r["entry_ref"])].append(r)
    return entries


def _net(lines, prefixes, credit=False):
    amount = sum(r["debit"] - r["credit"] for r in lines if starts(r["account_code"], prefixes))
    return -amount if credit else amount


def _proofs(data, ret):
    """Payment proofs of a return: those linked to it, else unlinked VAT proofs
    dated in the month after the period declared."""
    linked = [p for p in data.proofs if p.get("return_id") == ret["id"]]
    if linked:
        return linked
    start = add_months(ret["period"].replace(day=1), 1)
    end = add_months(start, 1)
    return [
        p
        for p in data.proofs
        if not p.get("return_id")
        and p.get("tax_type") == ret["tax_type"]
        and p.get("date")
        and start <= p["date"] < end
    ]


def _vat_invoices(data, year):
    """Supplier invoices of the year that carry deductible-looking VAT."""
    return [
        inv
        for inv in data.invoices.get(year, [])
        if (inv.get("amount_vat") or 0.0) > 0 and not inv.get("vat_exempt")
    ]


def _inv_label(inv):
    return (
        f"{inv.get('supplier_name') or '?'} n° {inv.get('invoice_number') or '?'} "
        f"of {inv.get('invoice_date') or '?'}"
    )


def _excluded_vat(data, year, matches, accounts=()):
    """Deducted VAT on expenses matching ``matches(text)`` or ``accounts``.

    GL: entries with VAT deducted (445 net debit); the VAT is prorated on the
    matching expense (6) or asset (2) debits of the entry, or taken whole when
    another line of the entry (supplier, VAT) carries the matching label.
    Invoices: the VAT of matching invoices whose entry was not flagged in the
    GL; counted as impact only when a deduction date is recorded.
    """
    tol = data.rates["tolerance"]
    results, flagged_refs = [], set()
    items, impact, base = [], 0.0, 0.0
    for (_journal, ref), lines in sorted(_entries(data.gl.get(year, [])).items()):
        vat = _net(lines, DEDUCTIBLE)
        if vat <= tol:
            continue
        costs = [r for r in lines if starts(r["account_code"], ("6", "2")) and r["debit"] > 0]
        hits = [
            r
            for r in costs
            if matches(_norm(r.get("label"))) or starts(r["account_code"], accounts)
        ]
        total = sum(r["debit"] for r in costs)
        if hits and total:
            share = sum(r["debit"] for r in hits) / total
        elif any(matches(_norm(r.get("label"))) for r in lines):
            share = 1.0
        else:
            continue
        flagged_refs.add(ref)
        amount = vat * share
        impact += amount
        base += amount / data.rates["vat_rate"]
        label = next((r.get("label") for r in hits + lines if r.get("label")), "")
        items.append(f"{ref} {lines[0]['date']} «{label}»: VAT {fmt(amount)}")
    if items:
        results.append(
            finding(
                f"VAT deducted in the ledger on excluded expenses: {fmt(impact)}. " + top(items),
                impact=impact,
                base=base,
                account_code="445",
            )
        )
    items, impact, base = [], 0.0, 0.0
    for inv in _vat_invoices(data, year):
        if inv.get("entry_ref") and inv["entry_ref"] in flagged_refs:
            continue
        text = _norm(f"{inv.get('description')} {inv.get('supplier_name')}")
        if not (matches(text) or starts(inv.get("account_code") or "", accounts)):
            continue
        deducted = bool(inv.get("vat_deduction_date"))
        if deducted:
            impact += inv["amount_vat"]
            base += inv.get("amount_untaxed") or 0.0
        state = "deducted" if deducted else "deduction date not recorded"
        items.append(f"{_inv_label(inv)}: VAT {fmt(inv['amount_vat'])} ({state})")
    if items:
        results.append(
            finding(
                "Supplier invoices whose VAT is not deductible: " + top(items),
                impact=impact,
                base=base,
                account_code="445",
            )
        )
    return results


# -------------------------------------------------------------- controls
@control("D1", "D", "Sales entries bear VAT at the legal rate", "CGI art. 142", "high", ("gl",))
def d1_vat_rate(data, year):
    """Entry by entry, VAT collected (443) over the sales credited (70) must
    equal the legal rate (17.5 % + 10 % CAC = 19.25 %) within ± 0.5 point.
    Entries without VAT (exempt or export sales) are not checked here (see
    G8). An entry mixing taxed and exempt lines shows a lower rate."""
    vat_rate = data.rates["vat_rate"]
    tol_rate = _rate(data, "vat_rate_tolerance", VAT_RATE_TOLERANCE)
    items, impact, base = [], 0.0, 0.0
    for (_journal, ref), lines in sorted(_entries(data.gl[year]).items()):
        sales = _net(lines, ("70",), credit=True)
        vat = _net(lines, COLLECTED, credit=True)
        if sales <= data.rates["tolerance"] or vat <= data.rates["tolerance"]:
            continue
        rate = vat / sales
        if abs(rate - vat_rate) <= tol_rate:
            continue
        base += sales
        impact += max(vat_rate - rate, 0.0) * sales
        items.append(f"{ref}: VAT {fmt(vat)} on sales {fmt(sales)} = {rate:.2%}")
    if not items:
        return []
    return [
        finding(
            f"{len(items)} sales entr(y/ies) with a VAT rate other than {vat_rate:.2%}: "
            + top(items),
            impact=impact,
            base=base,
            account_code="443",
        )
    ]


@control("D2", "D", "VAT is charged under the real regime only", "CGI art. 132", "high")
def d2_vat_regime(data, year):
    """Only real-regime taxpayers charge VAT; turnover from the real-regime
    threshold (50 M) brings the taxpayer into the real regime. A real-regime
    taxpayer below the threshold (option) is not flagged."""
    tb = data.tb[year]
    regime = _regime(data)
    if regime not in NON_REAL_REGIMES:
        return []
    results = []
    collected = -movement(tb, COLLECTED)
    if collected > data.rates["tolerance"]:
        results.append(
            finding(
                f"Taxpayer in the {regime} regime collected VAT (443): {fmt(collected)}; "
                "only real-regime taxpayers may charge VAT, its customers may not deduct it.",
                base=collected,
                account_code="443",
            )
        )
    sales = turnover(tb)
    threshold = _rate(data, "vat_regime_threshold", VAT_REGIME_THRESHOLD)
    if sales >= threshold:
        results.append(
            finding(
                f"Turnover {fmt(sales)} reaches the real-regime threshold {fmt(threshold)} "
                f"but the taxpayer is in the {regime} regime: VAT is due on its sales.",
                base=sales,
                account_code="70",
            )
        )
    return results


@control(
    "D4",
    "D",
    "Deducted VAT meets the deduction conditions",
    "CGI art. 143",
    "critical",
    ("invoices",),
)
def d4_deduction_conditions(data, year):
    """Per supplier invoice with VAT: supplier active in the FCA, supplier in
    the real regime, invoice issued through the DGI system (reference), not
    paid in cash from the cash limit, VAT deducted by the end of the second
    year after the invoice. The supplier NIU is checked by F1 (not repeated)."""
    limit = _rate(data, "cash_payment_limit", CASH_PAYMENT_LIMIT)
    years = _rate(data, "vat_deduction_years", VAT_DEDUCTION_YEARS)
    results = []
    for inv in _vat_invoices(data, year):
        issues = []
        if inv.get("supplier_fca_active") == "no":
            issues.append("supplier not active in the FCA")
        if inv.get("supplier_regime") == "simplified":
            issues.append("supplier in the simplified regime")
        if not inv.get("dgi_reference"):
            issues.append("no DGI e-invoicing reference")
        if inv.get("payment_method") == "cash" and (inv.get("amount_total") or 0.0) >= limit:
            issues.append(f"paid in cash ({fmt(inv.get('amount_total') or 0.0)} ≥ {fmt(limit)})")
        issued, deducted = inv.get("invoice_date"), inv.get("vat_deduction_date")
        if issued and deducted and deducted.year - issued.year > years:
            issues.append(f"VAT deducted on {deducted}, after the {years}-year limit")
        if issues:
            results.append(
                finding(
                    f"{_inv_label(inv)}: VAT {fmt(inv['amount_vat'])} not deductible: "
                    + "; ".join(issues)
                    + ".",
                    impact=inv["amount_vat"],
                    base=inv.get("amount_untaxed") or 0.0,
                    account_code="445",
                )
            )
    return results


_WITHHELD = re.compile(r"\b(retenue?s?|ras|precompte)\b")


@control(
    "D5",
    "D",
    "VAT withheld at source is backed by a DGI certificate",
    "CGI art. 143 + 149 (2)",
    "high",
    ("gl",),
)
def d5_vat_withheld(data, year):
    """VAT withheld at source by customers reduces the VAT payable only with
    the certificate issued through the DGI system. The certificates are not
    captured: the VAT withholdings booked (lines on 44 labelled as VAT
    withheld) are listed for the auditor to obtain them."""
    items, total = [], 0.0
    for r in data.gl[year]:
        text = _norm(r.get("label"))
        if (
            starts(r["account_code"], ("44",))
            and r["debit"] > 0
            and "tva" in text.split()
            and _WITHHELD.search(text)
        ):
            total += r["debit"]
            items.append(f"{r['date']} {r.get('entry_ref') or ''} {fmt(r['debit'])}")
    if total <= data.rates["tolerance"]:
        return []
    return [
        finding(
            f"VAT withheld at source set against VAT payable: {fmt(total)}; obtain the DGI "
            "system certificate for each: " + top(items),
            base=total,
            account_code="44",
        )
    ]


_EXCLUDED = re.compile(
    r"\b(hebergements?|hotels?|logements?|restaurants?|restauration|repas|cocktails?|"
    r"spectacles?|traiteurs?|frais de receptions?)\b"
)
_CAR_RENTAL = re.compile(r"\blocations?\b.*\b(vehicules?|voitures?|tourisme)\b")


def _is_excluded(text):
    if _EXCLUDED.search(text):
        return True
    return bool(_CAR_RENTAL.search(text)) and not re.search(r"\b(utilitaires?|camions?)\b", text)


@control(
    "D6",
    "D",
    "No VAT deducted on excluded expenses",
    "CGI art. 144 (1)",
    "high",
    (),
)
def d6_excluded_expenses(data, year):
    """VAT on housing, lodging, meals, receptions, shows and passenger-car
    rental is not deductible. Detected by label keywords and the receptions
    account 6383, in the ledger and in the supplier invoices."""
    return _excluded_vat(data, year, _is_excluded, ("6383",))


_REEXPORT = re.compile(r"\bre ?export")


@control(
    "D7",
    "D",
    "No VAT deducted on imported goods re-exported",
    "CGI art. 144 (2)",
    "medium",
    (),
)
def d7_reexported_goods(data, year):
    """VAT on imported goods re-exported unused is not deductible. Detected by
    "re-export" keywords on entries with VAT deducted and on import invoices."""
    return _excluded_vat(data, year, lambda text: bool(_REEXPORT.search(text)))


@control(
    "D9",
    "D",
    "VAT on assets disposed of within four years is adjusted",
    "CGI art. 145",
    "medium",
    ("fa", "gl"),
)
def d9_asset_disposal(data, year):
    """Assets in the register of N-1 and gone from the register of N were
    disposed of (or scrapped) in N. Within four years after the acquisition
    year, a disposal without VAT calls for repaying the deducted VAT ×
    (1 − n/5), n = years elapsed. The disposal is taken as VAT-free when no
    disposal entry of the year (82 credit) bears VAT collected (443). The
    deducted VAT is estimated as gross value × VAT rate."""
    previous = data.fa.get(year - 1)
    if not previous:
        return []

    def key(a):
        return a.get("asset_code") or (a.get("name"), a.get("account_code"))

    current = {key(a) for a in data.fa[year]}
    for lines in _entries(data.gl[year]).values():
        if _net(lines, ("82",), credit=True) > 0 and _net(lines, COLLECTED, credit=True) > 0:
            return []
    fifths = _rate(data, "vat_asset_fifths", VAT_ASSET_FIFTHS)
    items, impact, base = [], 0.0, 0.0
    for asset in previous:
        acquired = asset.get("acquisition_date")
        gross = asset.get("gross_value") or 0.0
        if key(asset) in current or not acquired or gross <= 0:
            continue
        if starts(asset.get("account_code") or "", ("22",)):
            continue
        elapsed = year - acquired.year
        if elapsed >= fifths:
            continue
        due = gross * data.rates["vat_rate"] * (1 - elapsed / fifths)
        impact += due
        base += gross
        items.append(
            f"{asset.get('asset_code') or ''} {asset.get('name') or ''} acquired "
            f"{acquired}, gross {fmt(gross)}: {fmt(due)}"
        )
    if not items:
        return []
    return [
        finding(
            "Assets disposed of without VAT within four years; VAT to repay: " + top(items),
            impact=impact,
            base=base,
            account_code="4451",
        )
    ]


@control("D10", "D", "No VAT deduction below a 10 % prorata", "CGI art. 147", "critical")
def d10_prorata(data, year):
    """Prorata = turnover declared on the VAT returns of the year / ledger
    turnover (70). Checked only when the 12 monthly returns are imported; the
    declared base is taken as the taxable turnover. Below 10 %, the VAT
    deducted (445) is not deductible."""
    months = _returns_by_month(data, year)
    if len(months) < 12:
        return []
    tb = data.tb[year]
    sales = turnover(tb)
    declared = sum(r["base"] or 0.0 for rets in months.values() for r in rets)
    deducted = movement(tb, DEDUCTIBLE)
    minimum = _rate(data, "vat_prorata_min", VAT_PRORATA_MIN)
    if sales <= 0 or deducted <= data.rates["tolerance"] or declared / sales >= minimum:
        return []
    return [
        finding(
            f"Prorata {declared / sales:.1%} (declared taxable turnover {fmt(declared)} / "
            f"turnover {fmt(sales)}) below {minimum:.0%}: VAT deducted {fmt(deducted)} is "
            "not deductible.",
            impact=deducted,
            base=deducted / data.rates["vat_rate"],
            account_code="445",
        )
    ]


@control(
    "D12",
    "D",
    "VAT credit is not based on invoices paid in cash",
    "CGI art. 149-4",
    "high",
    ("tb", "invoices"),
)
def d12_refund_cash(data, year):
    """When a VAT credit (4449) is carried at year end, the VAT of supplier
    invoices paid in cash cannot back its refund."""
    credit = closing(data.tb[year], VAT_CREDIT)
    if credit <= data.rates["tolerance"]:
        return []
    cash = [inv for inv in _vat_invoices(data, year) if inv.get("payment_method") == "cash"]
    vat = sum(inv["amount_vat"] for inv in cash)
    if not cash:
        return []
    return [
        finding(
            f"VAT credit (4449) {fmt(credit)} at year end; {len(cash)} invoice(s) paid in cash "
            f"with VAT {fmt(vat)} cannot back a refund: "
            + top(f"{_inv_label(inv)} VAT {fmt(inv['amount_vat'])}" for inv in cash),
            impact=min(vat, credit),
            base=vat,
            account_code="4449",
        )
    ]


@control(
    "D14", "D", "Nil VAT returns only for months without sales", "CGI art. 149-150", "high", ("gl",)
)
def d14_nil_returns(data, year):
    """A nil return (no turnover, no VAT) is filed only for a month without
    operations: months declared nil while the ledger shows sales (70) or VAT
    collected (443). Missing returns are D17."""
    tol = data.rates["tolerance"]
    sales = _gl_months(data, year, ("70",))
    vat = _gl_months(data, year, COLLECTED)
    items, total = [], 0.0
    for month, rets in sorted(_returns_by_month(data, year).items()):
        if any(abs(r["base"] or 0.0) > tol or abs(r["tax_due"] or 0.0) > tol for r in rets):
            continue
        if sales.get(month, 0.0) > tol or vat.get(month, 0.0) > tol:
            total += max(sales.get(month, 0.0), 0.0)
            items.append(
                f"{month:02d}/{year}: sales {fmt(sales.get(month, 0.0))}, "
                f"VAT {fmt(vat.get(month, 0.0))}"
            )
    if not items:
        return []
    return [
        finding(
            "Nil VAT returns filed for months with sales in the ledger: " + top(items),
            base=total,
            account_code="443",
        )
    ]


def _monthly_gaps(data, year, gap):
    """``gap(month, returns) -> (amount, text)`` for months with a return."""
    items, total = [], 0.0
    for month, rets in sorted(_returns_by_month(data, year).items()):
        amount, text = gap(month, rets)
        if amount > data.rates["tolerance"]:
            total += amount
            items.append(f"{month:02d}/{year}: {text}")
    return items, total


@control("D15", "D", "Net VAT of the ledger matches the returns", "Cross-control", "high", ("gl",))
def d15_net_vat(data, year):
    """Month by month, net VAT of the ledger (443 credits − 445 debits)
    against the net VAT declared. Months where the ledger shows more VAT are
    listed (no impact: D27 consolidates the year)."""
    collected = _gl_months(data, year, COLLECTED)
    deducted = _gl_months(data, year, DEDUCTIBLE, credit=False)

    def gap(month, rets):
        declared = _declared_net(rets)
        books = collected.get(month, 0.0) - deducted.get(month, 0.0)
        return books - declared, f"ledger {fmt(books)}, declared {fmt(declared)}"

    items, total = _monthly_gaps(data, year, gap)
    if not items:
        return []
    return [
        finding(
            f"Net VAT of the ledger above the returns by {fmt(total)}: " + top(items),
            base=total,
            account_code="443",
        )
    ]


@control(
    "D16", "D", "VAT turnover matches the ledger and the annual return", "Cross-control", "high", ()
)
def d16_turnover(data, year):
    """Turnover declared on the VAT returns against the ledger sales (70):
    the GL months covered by a return, or the TB turnover when the 12 months
    are declared. Turnover on the annual return(s) of the year against the TB
    turnover."""
    tol = data.rates["tolerance"]
    results = []
    months = _returns_by_month(data, year)
    declared = sum(r["base"] or 0.0 for rets in months.values() for r in rets)
    books = None
    if months and data.gl.get(year):
        sales = _gl_months(data, year, ("70",))
        books = sum(sales.get(m, 0.0) for m in months)
    elif len(months) == 12 and data.tb.get(year):
        books = turnover(data.tb[year])
    if books is not None and abs(books - declared) > tol:
        results.append(
            finding(
                f"Turnover on the VAT returns ({len(months)} month(s)) {fmt(declared)}, "
                f"ledger sales (70) {fmt(books)}; difference {fmt(books - declared)}.",
                base=abs(books - declared),
                account_code="70",
            )
        )
    annual = [
        r
        for r in data.returns
        if r.get("document_kind") == "annual"
        and (r.get("fiscal_year") or (r["period"].year if r.get("period") else 0)) == year
        and (r.get("base") or 0.0) > 0
    ]
    if annual and data.tb.get(year):
        sales = turnover(data.tb[year])
        if all(abs(r["base"] - sales) > tol for r in annual):
            results.append(
                finding(
                    f"Turnover on the annual return {fmt(annual[0]['base'])}, ledger turnover "
                    f"(70) {fmt(sales)}; difference {fmt(sales - annual[0]['base'])}.",
                    base=abs(sales - annual[0]["base"]),
                    account_code="70",
                )
            )
    return results


@control("D17", "D", "Twelve monthly VAT returns are filed", "CGI art. 149", "critical", ())
def d17_missing_returns(data, year):
    """Every month needs a VAT return, nil if no operation. Checked for
    real-regime taxpayers once VAT returns are imported for the case, for the
    months whose filing deadline has passed."""
    if not _vat_returns(data) or _regime(data) in NON_REAL_REGIMES:
        return []
    months = _returns_by_month(data, year)
    today = datetime.date.today()
    missing = [
        m
        for m in range(1, 13)
        if m not in months and _deadline(data, datetime.date(year, m, 1)) < today
    ]
    if not missing:
        return []
    return [
        finding(
            f"{len(missing)} monthly VAT return(s) missing for {year}: "
            + ", ".join(f"{m:02d}" for m in missing)
            + ".",
        )
    ]


@control("D18", "D", "VAT returns are filed by the 15th", "CGI art. 149-150", "high", ())
def d18_late_filing(data, year):
    """Each VAT return is filed by the 15th of the month after the period
    (returns without a filing date are not checked)."""
    results = []
    for _month, rets in sorted(_returns_by_month(data, year).items()):
        for r in rets:
            deadline = _deadline(data, r["period"])
            if r.get("date_filed") and r["date_filed"] > deadline:
                results.append(
                    finding(
                        f"VAT return {_label(r['period'])} filed on {r['date_filed']}, "
                        f"due {deadline} ({(r['date_filed'] - deadline).days} days late).",
                        base=r["tax_due"] or 0.0,
                    )
                )
    return results


@control("D19", "D", "Each VAT return has a payment proof", "LPF art. M 2", "critical", ())
def d19_payment_proof(data, year):
    """Every return with VAT to pay has a payment receipt: a proof linked to
    it, or an unlinked VAT proof dated in the month after the period."""
    results = []
    for _month, rets in sorted(_returns_by_month(data, year).items()):
        for r in rets:
            if (r["tax_due"] or 0.0) > data.rates["tolerance"] and not _proofs(data, r):
                results.append(
                    finding(
                        f"VAT return {_label(r['period'])}: {fmt(r['tax_due'])} declared, "
                        "no payment proof.",
                        base=r["tax_due"],
                        account_code="4441",
                    )
                )
    return results


@control("D20", "D", "VAT is paid by the 15th", "CGI art. 149-150", "high", ())
def d20_late_payment(data, year):
    """The payments of each return are made by the 15th of the month after
    the period."""
    results = []
    for _month, rets in sorted(_returns_by_month(data, year).items()):
        for r in rets:
            deadline = _deadline(data, r["period"])
            late = [p for p in _proofs(data, r) if p.get("date") and p["date"] > deadline]
            if late:
                last = max(p["date"] for p in late)
                results.append(
                    finding(
                        f"VAT return {_label(r['period'])}: {fmt(sum(p['amount'] for p in late))} "
                        f"paid after {deadline} (last on {last}, "
                        f"{(last - deadline).days} days late).",
                        base=sum(p["amount"] for p in late),
                        account_code="4441",
                    )
                )
    return results


def _paid_gaps(data, year):
    for _month, rets in sorted(_returns_by_month(data, year).items()):
        for r in rets:
            proofs = _proofs(data, r)
            if proofs:
                yield r, (r["tax_due"] or 0.0) - sum(p["amount"] for p in proofs)


@control("D21-1", "D", "Declared VAT is paid in full", "Cross-control", "high", ())
def d21_underpaid(data, year):
    """Per return with payment proofs: the amount paid covers the net VAT
    declared. Returns without proof are D19."""
    return [
        finding(
            f"VAT return {_label(r['period'])}: declared {fmt(r['tax_due'])}, paid "
            f"{fmt(r['tax_due'] - gap)}; unpaid {fmt(gap)}.",
            base=gap,
            account_code="4441",
        )
        for r, gap in _paid_gaps(data, year)
        if gap > data.rates["tolerance"]
    ]


@control("D21-2", "D", "VAT paid does not exceed the declared VAT", "Cross-control", "high", ())
def d21_overpaid(data, year):
    """Per return with payment proofs: a payment above the VAT declared
    points to an under-declared return or a proof matched to the wrong month."""
    return [
        finding(
            f"VAT return {_label(r['period'])}: declared {fmt(r['tax_due'])}, paid "
            f"{fmt(r['tax_due'] - gap)}; {fmt(-gap)} paid above the return.",
            base=-gap,
            account_code="4441",
            severity="low",
        )
        for r, gap in _paid_gaps(data, year)
        if -gap > data.rates["tolerance"]
    ]


@control("D22", "D", "VAT collected in the ledger is declared", "Cross-control", "high", ("gl",))
def d22_collected(data, year):
    """Month by month, the ledger VAT collected (443 net credits) must not
    exceed the VAT collected declared or, for returns entered without the
    split, the declared turnover × VAT rate. Exempt or export turnover in the base only
    lowers the flags (no impact: D27 consolidates the year)."""
    vat_rate = data.rates["vat_rate"]
    collected = _gl_months(data, year, COLLECTED)

    def gap(month, rets):
        books = collected.get(month, 0.0)
        if _split(rets):
            declared = _sum(rets, "vat_collected")
            return books - declared, f"ledger {fmt(books)}, declared collected {fmt(declared)}"
        expected = sum(r["base"] or 0.0 for r in rets) * vat_rate
        return books - expected, f"ledger {fmt(books)}, declared turnover × rate {fmt(expected)}"

    items, total = _monthly_gaps(data, year, gap)
    if not items:
        return []
    return [
        finding(
            f"VAT collected in the ledger (443) above the returns by {fmt(total)}: " + top(items),
            base=total,
            account_code="443",
        )
    ]


@control("D23", "D", "Deductible VAT declared is booked", "Cross-control", "high", ("gl",))
def d23_deductible(data, year):
    """Deductible VAT on goods and services declared against the ledger (445
    net debits except 4451). For returns entered without the split: deductible
    VAT implied = declared turnover × VAT rate − net VAT declared, against all
    of 445. Only months where
    turnover × rate does not exceed the ledger VAT collected (otherwise exempt
    or export turnover distorts the estimate). No impact: D27 consolidates."""
    vat_rate = data.rates["vat_rate"]
    tol = data.rates["tolerance"]
    collected = _gl_months(data, year, COLLECTED)
    deducted = _gl_months(data, year, DEDUCTIBLE, credit=False)
    assets = _gl_months(data, year, ASSET_VAT, credit=False)

    def gap(month, rets):
        if _split(rets):
            declared = _sum(rets, "vat_deductible")
            books = deducted.get(month, 0.0) - assets.get(month, 0.0)
            return declared - books, f"declared {fmt(declared)}, ledger {fmt(books)}"
        expected = sum(r["base"] or 0.0 for r in rets) * vat_rate
        if expected > collected.get(month, 0.0) + tol:
            return 0.0, ""
        implied = expected - _declared_net(rets)
        books = deducted.get(month, 0.0)
        return implied - books, f"declared {fmt(implied)}, ledger {fmt(books)}"

    items, total = _monthly_gaps(data, year, gap)
    if not items:
        return []
    return [
        finding(
            f"Deductible VAT declared above the ledger (445) by {fmt(total)}: " + top(items),
            base=total,
            account_code="445",
        )
    ]


@control(
    "D24", "D", "VAT deducted on fixed assets matches their cost", "Cross-control", "high", ("gl",)
)
def d24_asset_vat(data, year):
    """Entry by entry, the VAT deducted (445) in fixed-asset acquisition
    entries (21, 23, 24 debits) must not exceed the VAT rate on the assets'
    cost. For returns entered with the split, the deductible VAT on assets
    declared must also not exceed the ledger (4451 net debits) month by month
    (no impact: D27 consolidates the year)."""
    vat_rate = data.rates["vat_rate"]
    findings = []
    booked = _gl_months(data, year, ASSET_VAT, credit=False)

    def gap(month, rets):
        if not _split(rets):
            return 0.0, ""
        declared = _sum(rets, "vat_deductible_assets")
        books = booked.get(month, 0.0)
        return declared - books, f"declared {fmt(declared)}, ledger {fmt(books)}"

    months, total = _monthly_gaps(data, year, gap)
    if months:
        findings.append(
            finding(
                f"Deductible VAT on fixed assets declared above the ledger (4451) by "
                f"{fmt(total)}: " + top(months),
                base=total,
                account_code="4451",
            )
        )
    items, impact = [], 0.0
    for (_journal, ref), lines in sorted(_entries(data.gl[year]).items()):
        cost = sum(r["debit"] for r in lines if starts(r["account_code"], FIXED_ASSETS))
        vat = _net(lines, DEDUCTIBLE)
        excess = vat - cost * vat_rate
        if cost > 0 and excess > max(
            data.rates["tolerance"], cost * _rate(data, "vat_rate_tolerance", VAT_RATE_TOLERANCE)
        ):
            impact += excess
            items.append(f"{ref}: VAT {fmt(vat)} on assets {fmt(cost)} (excess {fmt(excess)})")
    if items:
        findings.append(
            finding(
                f"VAT deducted on fixed assets above {vat_rate:.2%} of their cost: " + top(items),
                impact=impact,
                base=impact / vat_rate,
                account_code="4451",
            )
        )
    return findings


@control(
    "D25",
    "D",
    "VAT on imported services is self-assessed",
    "CGI art. 130 bis + 149",
    "high",
    ("invoices", "gl"),
)
def d25_reverse_charge(data, year):
    """Imported services (import invoices without a customs declaration) bear
    VAT self-assessed by the taxpayer: their ledger entry must credit VAT
    collected (443). Invoices without an entry found in the ledger are not
    checked."""
    entries = {ref: lines for (_j, ref), lines in _entries(data.gl[year]).items()}
    items, impact, base = [], 0.0, 0.0
    for inv in data.invoices[year]:
        if not inv.get("is_import") or inv.get("customs_ref") or inv.get("vat_exempt"):
            continue
        lines = entries.get(inv.get("entry_ref") or "")
        if not lines or _net(lines, COLLECTED, credit=True) > data.rates["tolerance"]:
            continue
        untaxed = inv.get("amount_untaxed") or 0.0
        impact += untaxed * data.rates["vat_rate"]
        base += untaxed
        items.append(f"{_inv_label(inv)} ({inv['entry_ref']}) {fmt(untaxed)}")
    if not items:
        return []
    return [
        finding(
            "Imported services without VAT self-assessed: " + top(items),
            impact=impact,
            base=base,
            account_code="443",
        )
    ]


@control("D26", "D", "VAT credit brought forward matches the prior closing", "CGI art. 149", "high")
def d26_credit_forward(data, year):
    """The VAT credit (4449; the catalogue's 4431 is the VAT collected) opened
    in N equals the credit closed in N-1 (needs the TB of N-1), and the credit
    brought forward on the January return (when entered) does not exceed the
    credit opened in the books. Any excess is an unjustified credit (impact)."""
    opening = sum(
        r["opening_debit"] - r["opening_credit"]
        for r in data.tb[year]
        if starts(r["account_code"], VAT_CREDIT)
    )
    tol = data.rates["tolerance"]
    findings = []
    january = _returns_by_month(data, year).get(1, [])
    declared = _sum(january, "vat_credit_forward")
    if declared - opening > tol:
        findings.append(
            finding(
                f"Credit brought forward on the 01/{year} VAT return {fmt(declared)}, VAT "
                f"credit opened in the books (4449) {fmt(opening)}; excess "
                f"{fmt(declared - opening)}.",
                impact=declared - opening,
                base=declared - opening,
                account_code="4449",
            )
        )
    previous = data.tb.get(year - 1)
    if not previous:
        return findings
    prior = closing(previous, VAT_CREDIT)
    diff = opening - prior
    if abs(diff) <= tol:
        return findings
    return findings + [
        finding(
            f"VAT credit (4449) opened in {year} {fmt(opening)}, closed in {year - 1} "
            f"{fmt(prior)}; difference {fmt(diff)}.",
            impact=max(diff, 0.0),
            base=abs(diff),
            account_code="4449",
        )
    ]


@control("D27", "D", "VAT not declared over the year", "Cross-control", "high")
def d27_synthesis(data, year):
    """Consolidated gap of the year: net VAT of the books (TB 443 net credit −
    445 net debit) against the net VAT declared on the year's returns. Missing
    months count as nothing declared. Runs once VAT returns are imported for
    the case."""
    if not _vat_returns(data):
        return []
    tb = data.tb[year]
    collected = -movement(tb, COLLECTED)
    deducted = movement(tb, DEDUCTIBLE)
    months = _returns_by_month(data, year)
    declared = sum(_declared_net(rets) for rets in months.values())
    gap = collected - deducted - declared
    if gap <= data.rates["tolerance"]:
        return []
    return [
        finding(
            f"VAT not declared in {year}: books {fmt(collected - deducted)} (collected "
            f"{fmt(collected)} − deducted {fmt(deducted)}), declared {fmt(declared)} on "
            f"{len(months)}/12 month(s); gap {fmt(gap)}.",
            impact=gap,
            base=gap / data.rates["vat_rate"],
            account_code="443",
        )
    ]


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
