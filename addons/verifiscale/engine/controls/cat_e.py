"""Category E: payroll taxes, withholding at source and TSR.

Data used: the payroll register (``data.payroll``, one line per employee and
month), the declared returns and their payment proofs (``data.returns``,
``data.proofs``), the ledger and the trial balance. A check whose data is
absent is skipped rather than flagged: return-based checks only run for a year
in which the auditor entered at least one return.

Facts captured on the taxpayer arrive in ``data.taxpayer``: ``landlords`` is a
list of ``{"name", "status", "niu"}`` (E16), ``shareholders`` a list of
``{"name", "percentage", "kind", "niu"}`` (category C). Ledger partners are
matched to them with :func:`match_party`.
"""

import re
import unicodedata
from collections import defaultdict

from ..core import add_months, closing, control, finding, fmt, top
from ..is_analyses import normalise_name
from .cat_a import is_opening

# Rates and thresholds (CGI 2025). ``data.rates`` may override any key.
DEFAULTS = {
    # IRPP on salaries (CGI art. 29, 34, 69): yearly scale on the net taxable
    # income after 30 % professional costs (capped) and the 500 000 abatement,
    # plus 10 % CAC.
    "irpp_scale": ((2_000_000, 0.10), (3_000_000, 0.15), (5_000_000, 0.25), (None, 0.35)),
    "irpp_abatement": 500_000,
    "irpp_pro_costs_rate": 0.30,
    "irpp_pro_costs_cap": 4_800_000,  # yearly (400 000 a month)
    "irpp_exempt_gross": 62_000,  # monthly gross below which no IRPP is due (art. 81)
    "cac_rate": 0.10,
    # CNPS old-age pension (PVID), employee share, on gross capped per month
    "cnps_employee_rate": 0.042,
    "cnps_ceiling": 750_000,
    # Housing levy (CFC, Loi 77/10): employee 1 % + employer 1.5 % of gross;
    # employment fund (FNE, Loi 90/048): employer 1 % of gross
    "cfc_employee_rate": 0.01,
    "cfc_employer_rate": 0.015,
    "fne_rate": 0.01,
    # Withholding at source
    "public_withholding_rate": 0.055,  # art. 92: payments by the State, CTD, EPA
    "public_withholding_rate_igs": 0.022,  # art. 92: 2 % + CAC for IGS taxpayers
    "public_withholding_limit": 5_000_000,
    "fees_withholding_rate": 0.05,  # art. 92 bis: fees of liberal professions
    "agents_withholding_rate": 0.10,  # art. 93 bis: agents and direct sellers
    "rent_withholding_min_rate": 0.05,  # art. 92-93: 5 % or 10 % by landlord
    # Rate by landlord status (confirmed with the user 2026-12-05)
    # (docs/tax-controls-design.md: "5 % bailleurs particuliers / 10 % autres").
    # "exempt" is a landlord whose rents bear no withholding: the auditor
    # records it, the law's list of exempt landlords is not modelled.
    "rent_withholding_rates": {"individual": 0.05, "other": 0.10, "exempt": 0.0},
    # TSR (art. 225-228): 15 % general, 10 % and 3 % reduced rates
    "tsr_rates": (0.15, 0.10, 0.03),
    "tsr_rate_tolerance": 0.003,
    # Rounding of payslips and returns, in XAF, and relative tolerance
    "payroll_tolerance": 1_000,
    "relative_tolerance": 0.02,
}

STAFF_PREFIXES = ("661", "662", "663")  # salaries, wages and allowances
IRPP_PAYABLE = ("4471",)
CNPS_PAYABLE = ("4311",)
TSR_PAYABLE = ("4475",)
WITHHOLDING_PAYABLE = ("447",)
WITHHOLDING_EXCLUDED = ("4471", "4475")  # IRPP and TSR have their own controls
RENT_PREFIXES = ("6220", "6221", "6222", "6232")  # rent of land and buildings
FEES_PREFIXES = ("6324",)  # honoraires
AGENTS_PREFIXES = ("6322",)  # commissions et courtages


def rate(data, key):
    return data.rates.get(key, DEFAULTS[key])


def norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.findall(r"[a-z0-9]+", text))


def tol(data, amount=0.0):
    """Tolerance for a comparison of amounts of the size of ``amount``."""
    return max(rate(data, "payroll_tolerance"), abs(amount) * 0.01)


# ------------------------------------------------- parties captured by hand
def party_index(parties):
    """Recorded parties (shareholders, landlords) by normalised name."""
    index = {}
    for party in parties or []:
        name = normalise_name(party.get("name"))
        if name:
            index[name] = party
    return index


def match_party(text, index):
    """The recorded party named by ``text`` (a ledger partner, a label, an
    account name): every word of the recorded name is in the text, legal
    forms, accents and word order ignored. The longest name wins."""
    words = set(normalise_name(text).split())
    best, size = None, 0
    for name, party in index.items():
        tokens = set(name.split())
        if tokens <= words and len(tokens) > size:
            best, size = party, len(tokens)
    return best


# --------------------------------------------------------------- returns
def returns_of(data, year, tax_types, kinds=("monthly", "dmm")):
    if isinstance(tax_types, str):
        tax_types = (tax_types,)
    return [
        r
        for r in data.returns
        if r["tax_type"] in tax_types
        and r["period"]
        and r["period"].year == year
        and (kinds is None or r["document_kind"] in kinds)
    ]


def returns_entered(data, year):
    """The auditor entered returns for the year: missing ones are meaningful."""
    return any(r["period"] and r["period"].year == year for r in data.returns)


def by_month(rets, field="tax_due"):
    months = defaultdict(float)
    for r in rets:
        months[r["period"].month] += r[field] or 0.0
    return months


def deadline(period):
    """Monthly returns and payments are due by the 15th of the following month."""
    return add_months(period, 1).replace(day=15)


def unpaid(data, rets):
    """Returns whose payment proofs do not cover the tax declared."""
    out = []
    for r in rets:
        gap = (r["tax_due"] or 0.0) - (r["tax_paid"] or 0.0)
        if gap > tol(data, r["tax_due"] or 0.0):
            out.append((r, gap))
    return out


def label(period):
    return period.strftime("%m/%Y")


def months_text(year, months):
    return ", ".join(f"{m:02d}/{year}" for m in sorted(months))


# --------------------------------------------------------------- payroll
def payroll_by_month(lines):
    months = defaultdict(list)
    for line in lines:
        if line.get("month"):
            months[line["month"].month].append(line)
    return months


def has_staff(data, year):
    if data.payroll.get(year):
        return True
    if closing(data.tb.get(year, []), STAFF_PREFIXES) > rate(data, "payroll_tolerance"):
        return True
    return any(
        r["account_code"].startswith(STAFF_PREFIXES) and r["debit"] > 0
        for r in data.gl.get(year, [])
    )


def who(line):
    return line.get("employee_name") or line.get("employee_id") or "?"


def cnps_employee_due(data, gross):
    return min(gross, rate(data, "cnps_ceiling")) * rate(data, "cnps_employee_rate")


def irpp_monthly(data, line):
    """IRPP + CAC due for one month of salary (CGI art. 29, 34, 69)."""
    gross = line.get("gross_salary") or 0.0
    if gross < rate(data, "irpp_exempt_gross"):
        return 0.0
    taxable = line.get("taxable_salary") or (gross + (line.get("benefits_in_kind") or 0.0))
    pro_costs = min(
        taxable * rate(data, "irpp_pro_costs_rate"), rate(data, "irpp_pro_costs_cap") / 12
    )
    cnps = line.get("cnps_employee") or cnps_employee_due(data, gross)
    yearly = max((taxable - pro_costs - cnps) * 12 - rate(data, "irpp_abatement"), 0.0)
    tax, lower = 0.0, 0.0
    for upper, pct in rate(data, "irpp_scale"):
        if upper is None or yearly <= upper:
            tax += (yearly - lower) * pct
            break
        tax += (upper - lower) * pct
        lower = upper
    return tax * (1 + rate(data, "cac_rate")) / 12


def payroll_levy(data, year, tax_type, pct, what):
    """Declared monthly levy on gross salaries (CFC, FNE) against the payroll."""
    lines = data.payroll[year]
    if not returns_entered(data, year):
        return []
    expected = {
        m: sum(r["gross_salary"] for r in ls) * pct for m, ls in payroll_by_month(lines).items()
    }
    rets = returns_of(data, year, tax_type)
    total = sum(expected.values())
    if not rets:
        if total > tol(data, total):
            return [
                finding(
                    f"No {what} return for {year} while the payroll register gives "
                    f"{fmt(total)} due ({pct:.1%} of gross salaries "
                    f"{fmt(total / pct if pct else 0)}).",
                    impact=total,
                    base=total / pct if pct else 0.0,
                )
            ]
        return []
    declared = by_month(rets)
    gaps = {
        m: due - declared.get(m, 0.0)
        for m, due in expected.items()
        if due - declared.get(m, 0.0) > tol(data, due)
    }
    out = []
    if gaps:
        out.append(
            finding(
                f"{what} declared below {pct:.1%} of the payroll gross salaries in "
                f"{len(gaps)} month(s): "
                + top(
                    f"{m:02d}/{year} due {fmt(expected[m])}, declared {fmt(declared.get(m, 0.0))}"
                    for m in sorted(gaps)
                ),
                impact=sum(gaps.values()),
                base=sum(gaps.values()) / pct if pct else 0.0,
            )
        )
    out += unpaid_finding(data, rets, what)
    return out


def unpaid_finding(data, rets, what, severity=None):
    items = unpaid(data, rets)
    if not items:
        return []
    total = sum(gap for _r, gap in items)
    return [
        finding(
            f"{len(items)} {what} return(s) not fully paid, {fmt(total)} unpaid: "
            + top(
                f"{label(r['period'])} declared {fmt(r['tax_due'])}, paid {fmt(r['tax_paid'])}"
                for r, _gap in items
            ),
            impact=total,
            base=total,
            severity=severity,
        )
    ]


def missing_months(data, year, tax_type, what):
    """Months with staff but no return of ``tax_type``."""
    if not has_staff(data, year) or not returns_entered(data, year):
        return []
    lines = data.payroll.get(year) or []
    months = payroll_by_month(lines)
    required = set(months) or set(range(1, 13))
    filed = {r["period"].month for r in returns_of(data, year, tax_type)}
    missing = required - filed
    if not missing:
        return []
    impact = 0.0
    if tax_type == "irpp":
        impact = sum(r.get("irpp_withheld") or 0.0 for m in missing for r in months.get(m, []))
    elif tax_type == "cnps":
        impact = sum(
            (r.get("cnps_employee") or 0.0) + (r.get("cnps_employer") or 0.0)
            for m in missing
            for r in months.get(m, [])
        )
    source = "the payroll register" if months else "the salaries booked (661-663)"
    return [
        finding(
            f"No {what} return for {len(missing)} month(s) with staff ({source}): "
            f"{months_text(year, missing)}.",
            impact=impact,
            base=impact,
        )
    ]


def gl_credits_by_month(gl, prefixes, exclude=()):
    """Credits of the month on the accounts, opening entries left out."""
    months = defaultdict(float)
    for r in gl:
        code = r["account_code"]
        if (
            code.startswith(prefixes)
            and not code.startswith(exclude)
            and r.get("date")
            and not is_opening(r)
        ):
            months[r["date"].month] += r["credit"]
    return months


def reconcile(data, year, tax_type, prefixes, what, flag_missing=False):
    """Declared tax against the credits booked on the tax account, by month."""
    booked = gl_credits_by_month(data.gl[year], prefixes)
    rets = returns_of(data, year, tax_type)
    account = prefixes[0]
    if not rets:
        total = sum(booked.values())
        if flag_missing and returns_entered(data, year) and total > tol(data, total):
            return [
                finding(
                    f"{fmt(total)} booked on {account} in {year} but no {what} return filed.",
                    impact=total,
                    base=total,
                    account_code=account,
                )
            ]
        return []
    declared = by_month(rets)
    diffs = {}
    for m in range(1, 13):
        diff = booked.get(m, 0.0) - declared.get(m, 0.0)
        if abs(diff) > tol(data, max(booked.get(m, 0.0), declared.get(m, 0.0))):
            diffs[m] = diff
    if not diffs:
        return []
    under = sum(d for d in diffs.values() if d > 0)
    return [
        finding(
            f"{what} declared differs from the credits booked on {account} in "
            f"{len(diffs)} month(s): "
            + top(
                f"{m:02d}/{year} booked {fmt(booked.get(m, 0.0))}, declared "
                f"{fmt(declared.get(m, 0.0))}"
                for m in sorted(diffs)
            )
            + f". Booked above declared: {fmt(under)}.",
            impact=under,
            base=sum(abs(d) for d in diffs.values()),
            account_code=account,
        )
    ]


# ---------------------------------------------------------------- IRPP
@control(
    "E1",
    "E",
    "IRPP withheld on salaries follows the scale",
    "CGI art. 29, 34, 69, 71",
    "high",
    needs=("payroll",),
)
def e1_irpp_scale(data, year):
    """Recompute each month's IRPP + CAC: taxable salary (gross + benefits in
    kind when the taxable column is empty) less 30 % professional costs
    (capped at 4.8 M a year) and the employee CNPS, × 12, less the 500 000
    abatement, through the 10/15/25/35 % scale, + 10 % CAC, ÷ 12. Skipped when
    the register has no IRPP column (nothing withheld at all)."""
    lines = data.payroll[year]
    if not any(r.get("irpp_withheld") for r in lines):
        return []
    short = []
    for r in lines:
        due = irpp_monthly(data, r)
        gap = due - (r.get("irpp_withheld") or 0.0)
        if gap > tol(data, due):
            short.append((r, due, gap))
    if not short:
        return []
    total = sum(gap for _r, _due, gap in short)
    return [
        finding(
            f"IRPP withheld below the scale on {len(short)} payslip(s), {fmt(total)} short: "
            + top(
                f"{label(r['month'])} {who(r)}: withheld {fmt(r.get('irpp_withheld') or 0)}, "
                f"due {fmt(due)}"
                for r, due, _gap in sorted(short, key=lambda s: -s[2])
            ),
            impact=total,
            base=sum(r.get("taxable_salary") or r["gross_salary"] for r, _d, _g in short),
            account_code="4471",
        )
    ]


@control(
    "E2",
    "E",
    "No IRPP withheld on monthly salaries below the exemption",
    "CGI art. 81",
    "low",
    needs=("payroll",),
)
def e2_irpp_exemption(data, year):
    """Salaries below 62 000 a month are exempt: IRPP withheld on them is
    wrongly withheld (to refund to the employee)."""
    limit = rate(data, "irpp_exempt_gross")
    lines = [
        r
        for r in data.payroll[year]
        if 0 < r["gross_salary"] < limit and (r.get("irpp_withheld") or 0.0) > 0
    ]
    if not lines:
        return []
    total = sum(r["irpp_withheld"] for r in lines)
    return [
        finding(
            f"IRPP {fmt(total)} withheld on {len(lines)} salary(ies) below {fmt(limit)} a "
            "month: "
            + top(
                f"{label(r['month'])} {who(r)}: gross {fmt(r['gross_salary'])}, "
                f"IRPP {fmt(r['irpp_withheld'])}"
                for r in lines
            ),
            base=total,
            account_code="4471",
        )
    ]


_BENEFITS = re.compile(
    r"\b(logement (du |de |des )?(personnel|dg|directeur|salarie|cadre|expatrie)"
    r"|loyer (du |de |des )?(personnel|dg|directeur|salarie|cadre|expatrie)"
    r"|avantages? en nature|domestique|gardien(nage)? (du |de )?domicile"
    r"|vehicule de fonction|villa (du |de )?(dg|directeur))"
)


@control(
    "E3",
    "E",
    "Benefits in kind are valued in the payroll",
    "CGI art. 33",
    "medium",
    needs=("payroll", "gl"),
)
def e3_benefits_in_kind(data, year):
    """Art. 33 values benefits in kind at a standard share of the salary
    (housing 15 %, vehicle 10 %, food 10 %, domestic staff 5 % ...). The
    register gives one total per payslip, not the benefit types, so the check
    is the closest one the data supports: expenses booked for staff benefits
    (housing, domestic staff, company car...) while the payroll values no
    benefit in kind at all."""
    if any(r.get("benefits_in_kind") for r in data.payroll[year]):
        return []
    lines = [
        r
        for r in data.gl[year]
        if r["account_code"].startswith("6")
        and r["debit"] > 0
        and _BENEFITS.search(norm(f"{r.get('label') or ''} {r.get('account_name') or ''}"))
    ]
    if not lines:
        return []
    total = sum(r["debit"] - r["credit"] for r in lines)
    if total <= tol(data, total):
        return []
    return [
        finding(
            f"{len(lines)} expense line(s) for staff benefits, total {fmt(total)}, while the "
            "payroll register values no benefit in kind: "
            + top(
                f"{r['date']} {r['account_code']} {r.get('label') or ''}: {fmt(r['debit'])}"
                for r in lines
            ),
            base=total,
        )
    ]


@control(
    "E4",
    "E",
    "IRPP withheld is filed and paid by the 15th of the following month",
    "CGI art. 82",
    "high",
    needs=(),
)
def e4_irpp_deadline(data, year):
    rets = returns_of(data, year, "irpp")
    if not rets:
        return []
    late = [r for r in rets if r["date_filed"] and r["date_filed"] > deadline(r["period"])]
    by_id = {r["id"]: r for r in rets}
    late_paid = [
        p
        for p in data.proofs
        if p["return_id"] in by_id
        and p["date"]
        and p["date"] > deadline(by_id[p["return_id"]]["period"])
    ]
    out = []
    if late or late_paid:
        out.append(
            finding(
                f"{len(late)} IRPP return(s) filed and {len(late_paid)} payment(s) made after "
                "the 15th of the following month: "
                + top(
                    [f"{label(r['period'])} filed {r['date_filed']}" for r in late]
                    + [
                        f"{label(by_id[p['return_id']]['period'])} paid {p['date']} "
                        f"({fmt(p['amount'])})"
                        for p in late_paid
                    ]
                ),
                base=sum(p["amount"] for p in late_paid),
                account_code="4471",
            )
        )
    out += unpaid_finding(data, rets, "IRPP")
    return out


# ---------------------------------------------------------- withholding
_PUBLIC = re.compile(
    r"\b(etat|ministere|tresor|tresor public|commune|mairie|communaute urbaine|ctd|epa"
    r"|conseil regional|prefecture|universite)\b"
)
# A company form in the name means a private business ("PHARMACIE DE LA
# MAIRIE SARL"), whatever public word it contains.
_COMPANY_FORM = re.compile(r"\b(sarl|sarlu|sas|sasu|ets|etablissements?|gie|scs|snc)\b")


def _public_body(text):
    return bool(_PUBLIC.search(text)) and not _COMPANY_FORM.search(text)


def entries(gl):
    groups = defaultdict(list)
    for r in gl:
        if r.get("entry_ref"):
            groups[(r.get("journal") or "", r["entry_ref"])].append(r)
    return groups


@control(
    "E5",
    "E",
    "Withholding on public payments is booked",
    "CGI art. 92",
    "high",
    needs=("gl",),
)
def e5_public_withholding(data, year):
    """The State, CTD and EPA withhold 5.5 % on the invoices they pay (2.2 %
    when the taxpayer is under the IGS regime, CGI 2026 art. 92). The
    ledger has no flag for public customers, so the closest check is: customer
    settlements (credit 41) whose partner or label names a public body, under
    the 5 M limit, in an entry without any tax account (44) debited for the
    withholding: the receipt may be booked net and the tax credit lost or the
    turnover understated."""
    limit = rate(data, "public_withholding_limit")
    igs = (data.taxpayer or {}).get("regime") == "igs" or data.regime == "igs"
    pct = rate(data, "public_withholding_rate_igs" if igs else "public_withholding_rate")
    flagged = []
    for _key, rows in entries(data.gl[year]).items():
        if any(r["account_code"].startswith("44") and r["debit"] > 0 for r in rows):
            continue
        for r in rows:
            if (
                r["account_code"].startswith("41")
                and 0 < r["credit"] < limit
                and _public_body(norm(f"{r.get('partner') or ''} {r.get('label') or ''}"))
            ):
                flagged.append(r)
    if not flagged:
        return []
    total = sum(r["credit"] for r in flagged)
    return [
        finding(
            f"{len(flagged)} settlement(s) by public bodies, total {fmt(total)}, without the "
            f"{pct:.1%} withholding booked: "
            + top(
                f"{r['date']} {r['entry_ref']} {r.get('partner') or r.get('label') or ''}: "
                f"{fmt(r['credit'])}"
                for r in flagged
            ),
            base=total,
            account_code="41",
        )
    ]


def withholding_gap(data, year, prefixes, pattern, pct, what, account):
    """Expenses subject to a withholding against the withholding booked on 447
    (same entry, or a 447 line naming the same kind of expense), for the year."""
    gl = data.gl[year]
    base_lines = [
        r
        for r in gl
        if r["account_code"].startswith("6")
        and (
            r["account_code"].startswith(prefixes)
            or (r["account_code"].startswith("632") and pattern.search(norm(r.get("label") or "")))
        )
    ]
    base = sum(r["debit"] - r["credit"] for r in base_lines)
    if base <= tol(data, base):
        return []
    keys = {(r.get("journal") or "", r["entry_ref"]) for r in base_lines if r.get("entry_ref")}
    withheld = sum(
        r["credit"] - r["debit"]
        for r in gl
        if r["account_code"].startswith(WITHHOLDING_PAYABLE)
        and not r["account_code"].startswith(WITHHOLDING_EXCLUDED)
        and (
            (r.get("entry_ref") and (r.get("journal") or "", r["entry_ref"]) in keys)
            or pattern.search(norm(r.get("label") or ""))
        )
    )
    due = base * pct
    gap = due - withheld
    if gap <= tol(data, due):
        return []
    return [
        finding(
            f"{what} {fmt(base)} booked: {pct:.1%} withholding due {fmt(due)}, withheld "
            f"(447) {fmt(withheld)}.",
            impact=gap,
            base=base,
            account_code=account,
        )
    ]


_FEES = re.compile(r"\bhonorair")
_AGENTS = re.compile(r"\b(commission|courtage|mandataire|vente directe|distributeur)")


@control(
    "E6",
    "E",
    "5 % withholding on professional fees",
    "CGI art. 92 bis",
    "high",
    needs=("gl",),
)
def e6_fees_withholding(data, year):
    """Fees (6324, or 632 lines labelled honoraires) against the withholding
    credited to 447 in the same entries or labelled as fees."""
    return withholding_gap(
        data,
        year,
        FEES_PREFIXES,
        _FEES,
        rate(data, "fees_withholding_rate"),
        "Professional fees",
        "6324",
    )


@control(
    "E7",
    "E",
    "10 % withholding on agents and direct sellers",
    "CGI art. 93 bis",
    "medium",
    needs=("gl",),
)
def e7_agents_withholding(data, year):
    """Commissions (6322, or 632 lines labelled commission, brokerage, agent,
    direct sale) against the withholding credited to 447."""
    return withholding_gap(
        data,
        year,
        AGENTS_PREFIXES,
        _AGENTS,
        rate(data, "agents_withholding_rate"),
        "Commissions to agents and direct sellers",
        "6322",
    )


@control(
    "E8",
    "E",
    "TSR rate and grossed-up base",
    "CGI art. 225-228",
    "high",
    needs=("gl",),
)
def e8_tsr_rate(data, year):
    """For each entry crediting the TSR account (4475): TSR ÷ expense of the
    entry must be one of the legal rates (15 %, 10 %, 3 %). The expense is the
    gross amount, TSR included when the payer bears it; a ratio of r ÷ (1 + r)
    means the TSR was computed on the net amount."""
    rates_ = sorted(rate(data, "tsr_rates"))
    margin = rate(data, "tsr_rate_tolerance")
    flagged = []
    for _key, rows in entries(data.gl[year]).items():
        tsr = sum(r["credit"] - r["debit"] for r in rows if r["account_code"].startswith("4475"))
        base = sum(r["debit"] - r["credit"] for r in rows if r["account_code"].startswith("6"))
        if tsr <= 0 or base <= 0:
            continue
        ratio = tsr / base
        target = next((p for p in rates_ if p >= ratio - margin), None)
        if target is None or abs(ratio - target) <= margin:
            continue
        flagged.append((rows[0], base, tsr, ratio, target))
    if not flagged:
        return []
    gap = sum(base * target - tsr for _r, base, tsr, _ratio, target in flagged)
    return [
        finding(
            f"TSR below the legal rate in {len(flagged)} entry(ies): "
            + top(
                f"{r['date']} {r['entry_ref']}: TSR {fmt(tsr)} on {fmt(base)} = {ratio:.2%} "
                f"(rate {target:.0%}; on the grossed-up base the TSR is {fmt(base * target)})"
                for r, base, tsr, ratio, target in flagged
            ),
            impact=gap,
            base=sum(base for _r, base, _t, _ra, _ta in flagged),
            account_code="4475",
        )
    ]


# ------------------------------------------------------ cross-controls
@control(
    "E10",
    "E",
    "Personnel costs agree with the payroll returns",
    "Cross-control",
    "high",
)
def e10_personnel_costs(data, year):
    """Salaries booked (661-663) against the salary base declared on the IRPP
    returns (DIPE), and against the gross of the payroll register. CNPS bases
    are capped per employee, so they are not compared to the books."""
    books = closing(data.tb[year], STAFF_PREFIXES)
    if books <= tol(data):
        return []
    margin = max(tol(data), books * rate(data, "relative_tolerance"))
    out = []
    declared = sum(r["base"] or 0.0 for r in returns_of(data, year, "irpp"))
    if declared > 0 and books - declared > margin:
        out.append(
            finding(
                f"Salaries booked (661-663) {fmt(books)}, salary base declared on the IRPP "
                f"returns {fmt(declared)}: {fmt(books - declared)} not declared.",
                base=books - declared,
                account_code="66",
            )
        )
    lines = data.payroll.get(year) or []
    if lines:
        gross = sum(r["gross_salary"] + (r.get("benefits_in_kind") or 0.0) for r in lines)
        if abs(books - gross) > margin:
            out.append(
                finding(
                    f"Salaries booked (661-663) {fmt(books)}, payroll register gross "
                    f"(benefits in kind included) {fmt(gross)}: difference "
                    f"{fmt(books - gross)}.",
                    base=abs(books - gross),
                    account_code="66",
                )
            )
    return out


@control(
    "E11",
    "E",
    "An IRPP return for every month with salaries",
    "CGI art. 82",
    "critical",
    needs=(),
)
def e11_irpp_returns(data, year):
    """Months with payroll lines (or every month when salaries are booked and no
    register is imported) need an IRPP return."""
    return missing_months(data, year, "irpp", "IRPP")


@control(
    "E12",
    "E",
    "IRPP declared agrees with the ledger (4471)",
    "Cross-control",
    "high",
    needs=("gl",),
)
def e12_irpp_ledger(data, year):
    return reconcile(data, year, "irpp", IRPP_PAYABLE, "IRPP")


@control(
    "E13",
    "E",
    "A CNPS return and payment for every month with salaries",
    "Code prévoyance sociale",
    "critical",
    needs=(),
)
def e13_cnps_returns(data, year):
    out = missing_months(data, year, "cnps", "CNPS")
    out += unpaid_finding(data, returns_of(data, year, "cnps"), "CNPS")
    return out


@control(
    "E14",
    "E",
    "CNPS declared agrees with the ledger (4311)",
    "Cross-control",
    "high",
    needs=("gl",),
)
def e14_cnps_ledger(data, year):
    return reconcile(data, year, "cnps", CNPS_PAYABLE, "CNPS")


@control(
    "E14-1",
    "E",
    "Employee CNPS withheld at the pension rate",
    "Cross-control",
    "high",
    needs=("payroll",),
)
def e14_cnps_employee(data, year):
    """Employee pension contribution: 4.2 % of the gross capped at 750 000 a
    month. Skipped when the register has no employee CNPS column."""
    lines = data.payroll[year]
    if not any(r.get("cnps_employee") for r in lines):
        return []
    short = []
    for r in lines:
        due = cnps_employee_due(data, r["gross_salary"])
        gap = due - (r.get("cnps_employee") or 0.0)
        if gap > tol(data, due):
            short.append((r, due, gap))
    if not short:
        return []
    total = sum(gap for _r, _d, gap in short)
    return [
        finding(
            f"Employee CNPS below {rate(data, 'cnps_employee_rate'):.1%} of the capped gross on "
            f"{len(short)} payslip(s), {fmt(total)} short: "
            + top(
                f"{label(r['month'])} {who(r)}: withheld {fmt(r.get('cnps_employee') or 0)}, "
                f"due {fmt(due)}"
                for r, due, _g in short
            ),
            impact=total,
            base=sum(min(r["gross_salary"], rate(data, "cnps_ceiling")) for r, _d, _g in short),
            account_code="4311",
        )
    ]


@control(
    "E15",
    "E",
    "TSR declared agrees with the ledger (4475)",
    "Cross-control",
    "high",
    needs=("gl",),
)
def e15_tsr_ledger(data, year):
    return reconcile(data, year, "tsr", TSR_PAYABLE, "TSR", flag_missing=True)


@control(
    "E16",
    "E",
    "Rent withholding covers the rents booked",
    "CGI art. 92-93",
    "medium",
    needs=("gl",),
)
def e16_rent_withholding(data, year):
    """Rents of land and buildings (6220-6222, 6232) against the
    rent-withholding returns of the year. The rate depends on the landlord:
    rents are grouped by ledger partner (else by label) and matched to the
    landlords recorded on the taxpayer, each taxed at the rate of its status
    (5 % individual, 10 % other, none when exempt). Rents of landlords that
    are not recorded, and all rents when no landlord is recorded, are taken at
    the lower 5 % rate: the minimum withholding due."""
    if not returns_entered(data, year):
        return []
    lines = [r for r in data.gl[year] if r["account_code"].startswith(RENT_PREFIXES)]
    rents = sum(r["debit"] - r["credit"] for r in lines)
    if rents <= tol(data, rents):
        return []
    pct = rate(data, "rent_withholding_min_rate")
    rets = returns_of(data, year, "rent_withholding")
    declared = sum(r["tax_due"] or 0.0 for r in rets)
    landlords = party_index(data.taxpayer.get("landlords"))
    if not landlords:
        due = rents * pct
        if due - declared <= tol(data, due):
            return []
        return [
            finding(
                f"Rents booked {fmt(rents)}: withholding due at least {fmt(due)} ({pct:.0%}), "
                f"declared {fmt(declared)} on {len(rets)} rent-withholding return(s).",
                impact=due - declared,
                base=rents,
                account_code="622",
            )
        ]
    by_status = rate(data, "rent_withholding_rates")
    known, unknown = defaultdict(float), 0.0
    for r in lines:
        landlord = match_party(r.get("partner"), landlords)
        if landlord is None and not normalise_name(r.get("partner")):
            landlord = match_party(r.get("label"), landlords)
        amount = r["debit"] - r["credit"]
        if landlord is None or landlord.get("status") not in by_status:
            unknown += amount
        else:
            known[(landlord["name"], by_status[landlord["status"]])] += amount
    due = sum(amount * pct_ for (_name, pct_), amount in known.items()) + unknown * pct
    if due - declared <= tol(data, due):
        return []
    parts = [
        f"{name} {fmt(amount)} × {pct_:.0%}" if pct_ else f"{name} {fmt(amount)} exempt"
        for (name, pct_), amount in sorted(known.items())
    ]
    if abs(unknown) > rate(data, "payroll_tolerance"):
        parts.append(f"landlords not recorded {fmt(unknown)} × at least {pct:.0%}")
    taxable = sum(amount for (_name, pct_), amount in known.items() if pct_) + unknown
    return [
        finding(
            f"Rents booked {fmt(rents)}: withholding due {fmt(due)} by landlord "
            f"({top(parts)}), declared {fmt(declared)} on {len(rets)} rent-withholding "
            "return(s).",
            impact=due - declared,
            base=taxable,
            account_code="622",
        )
    ]


@control(
    "E17",
    "E",
    "CFC housing levy declared and paid",
    "Loi 77/10",
    "high",
    needs=("payroll",),
)
def e17_cfc(data, year):
    """CFC declared each month against the payroll gross × (1 % employee +
    1.5 % employer), and its payment."""
    pct = rate(data, "cfc_employee_rate") + rate(data, "cfc_employer_rate")
    return payroll_levy(data, year, "cfc", pct, "CFC")


@control(
    "E18",
    "E",
    "FNE levy declared and paid",
    "Loi 90/048",
    "high",
    needs=("payroll",),
)
def e18_fne(data, year):
    """FNE declared each month against 1 % of the payroll gross, and its payment."""
    return payroll_levy(data, year, "fne", rate(data, "fne_rate"), "FNE")
