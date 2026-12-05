"""Category I: other annual taxes and contributions.

Patente and property-tax notices are returns with ``tax_type`` patente /
foncier (usually ``document_kind`` notice); their base is the base printed on
the notice (turnover, administrative value). Checks are skipped when the
auditor entered no return or notice at all for the case.
"""

import re
from collections import defaultdict

from ..core import add_months, closing, control, finding, fmt, top, turnover
from .cat_e import (
    label,
    norm,
    payroll_by_month,
    returns_entered,
    returns_of,
    tol,
    unpaid_finding,
    who,
)

DEFAULTS = {
    # Property tax (CGI art. 581): 0.1 % of the administrative value
    "foncier_rate": 0.001,
    # CFC employee share (Loi 77/10)
    "cfc_employee_rate": 0.01,
    # Audiovisual levy (RAV): monthly amount by bracket of gross salary
    "rav_scale": (
        (50_000, 0),
        (100_000, 750),
        (200_000, 1_950),
        (300_000, 3_250),
        (400_000, 4_550),
        (500_000, 5_850),
        (600_000, 7_150),
        (700_000, 8_450),
        (800_000, 9_750),
        (900_000, 11_050),
        (1_000_000, 12_350),
        (None, 13_000),
    ),
}

LAND_BUILDINGS = ("22", "231", "232", "233")  # land; buildings (SYSCOHADA Révisé)
STAMP_ACCOUNTS = ("6462", "6478", "4477")
FORMALITY_ACCOUNTS = ("6325",)  # frais d'actes et de contentieux


def rate(data, key):
    return data.rates.get(key, DEFAULTS[key])


def notices(data, year, tax_type):
    return returns_of(data, year, tax_type, kinds=None)


def rav_due(data, gross):
    for upper, amount in rate(data, "rav_scale"):
        if upper is None or gross <= upper:
            return amount
    return 0


# --------------------------------------------------------------- patente
@control(
    "I1",
    "I",
    "Business licence (patente) notice and payment",
    "CGI art. C 1-21",
    "critical",
    needs=(),
)
def i1_patente(data, year):
    """A patente notice for every year with returns entered (the comparative
    year of a closing trial balance has none), paid (linked proofs, or proofs of tax
    type patente dated in the year)."""
    if not returns_entered(data, year):
        return []
    rets = notices(data, year, "patente")
    if not rets:
        return [finding(f"No business licence (patente) notice for {year}.", account_code="6412")]
    due = sum(r["tax_due"] or 0.0 for r in rets)
    paid = sum(r["tax_paid"] or 0.0 for r in rets) + sum(
        p["amount"]
        for p in data.proofs
        if p["tax_type"] == "patente"
        and not p["return_id"]
        and p["date"]
        and p["date"].year == year
    )
    if due - paid > tol(data, due):
        return [
            finding(
                f"Patente {year}: {fmt(due)} assessed, {fmt(paid)} paid.",
                impact=due - paid,
                base=due,
                account_code="6412",
            )
        ]
    return []


@control(
    "I2",
    "I",
    "Patente base and amount",
    "CGI annexe Patente",
    "high",
    needs=(),
)
def i2_patente_amount(data, year):
    """The patente of year N is assessed on the turnover of N-1: the notice
    base is compared with the turnover (70) of the previous year's trial
    balance. When the rate of the taxpayer's activity class is recorded on the
    taxpayer (``data.taxpayer["patente_rate"]``, else the ``patente_rate``
    rate key), the notice amount is recomputed as base × rate and the
    shortfall of base is valued at that rate; without it the shortfall is
    valued at the notice's own rate and the amount is not recomputed. The
    legal scale by class (floors and ceilings included) is not modelled: the
    rate entered is the one that applies to this taxpayer."""
    rets = [r for r in notices(data, year, "patente") if (r["base"] or 0.0) > 0]
    if not rets:
        return []
    base = sum(r["base"] for r in rets)
    due = sum(r["tax_due"] or 0.0 for r in rets)
    pct = data.taxpayer.get("patente_rate") or data.rates.get("patente_rate")
    label_ = data.taxpayer.get("patente_class")
    what = f"Patente {year} ({label_})" if label_ else f"Patente {year}"
    out = []
    previous = data.tb.get(year - 1)
    if previous:
        sales = turnover(previous)
        if sales - base > tol(data, sales):
            out.append(
                finding(
                    f"{what} assessed on a turnover of {fmt(base)}, turnover booked "
                    f"in {year - 1}: {fmt(sales)}.",
                    impact=(sales - base) * (pct or due / base),
                    base=sales - base,
                    account_code="70",
                )
            )
    if pct and base * pct - due > tol(data, base * pct):
        out.append(
            finding(
                f"{what}: {fmt(base)} × {pct:.3%} = {fmt(base * pct)}, assessed {fmt(due)}.",
                impact=base * pct - due,
                base=base,
                account_code="6412",
            )
        )
    return out


# ---------------------------------------------------------- property tax
@control(
    "I3",
    "I",
    "Property tax notice for land and buildings",
    "CGI art. 577-585",
    "high",
)
def i3_foncier(data, year):
    """Land (22) or buildings (231-233) on the balance sheet need a property
    tax notice for the year, paid."""
    if not returns_entered(data, year):
        return []
    gross = closing(data.tb[year], LAND_BUILDINGS)
    rets = notices(data, year, "foncier")
    if not rets:
        if gross > tol(data, gross):
            return [
                finding(
                    f"Land and buildings {fmt(gross)} at the end of {year} (22, 231-233) and no "
                    "property tax notice.",
                    base=gross,
                    account_code="22",
                )
            ]
        return []
    return unpaid_finding(data, rets, "property tax")


@control(
    "I4",
    "I",
    "Property tax = 0.1 % of the administrative value",
    "CGI art. 581",
    "medium",
    needs=(),
)
def i4_foncier_amount(data, year):
    pct = rate(data, "foncier_rate")
    rets = [r for r in notices(data, year, "foncier") if (r["base"] or 0.0) > 0]
    short = [
        (r, r["base"] * pct - (r["tax_due"] or 0.0))
        for r in rets
        if r["base"] * pct - (r["tax_due"] or 0.0) > tol(data, r["base"] * pct)
    ]
    if not short:
        return []
    return [
        finding(
            f"Property tax below {pct:.1%} of the administrative value: "
            + top(
                f"{r.get('reference') or label(r['period'])}: value {fmt(r['base'])}, "
                f"due {fmt(r['base'] * pct)}, assessed {fmt(r['tax_due'] or 0)}"
                for r, _gap in short
            ),
            impact=sum(gap for _r, gap in short),
            base=sum(r["base"] for r, _gap in short),
        )
    ]


# ------------------------------------------------------- payroll levies
@control(
    "I5",
    "I",
    "Audiovisual levy (RAV) withheld and declared",
    "Loi de finances",
    "medium",
    needs=("payroll",),
)
def i5_rav(data, year):
    """RAV by bracket of monthly gross salary. (1) When the register has a RAV
    column: payslips withholding less than the scale. (2) RAV returns of the
    year against the RAV withheld (or, without a RAV column, the scale)."""
    lines = data.payroll[year]
    has_column = any(r.get("rav") for r in lines)
    out = []
    if has_column:
        short = [
            (r, rav_due(data, r["gross_salary"]))
            for r in lines
            if rav_due(data, r["gross_salary"]) - (r.get("rav") or 0.0) > 1
        ]
        if short:
            total = sum(due - (r.get("rav") or 0.0) for r, due in short)
            out.append(
                finding(
                    f"RAV withheld below the scale on {len(short)} payslip(s), {fmt(total)} "
                    "short: "
                    + top(
                        f"{label(r['month'])} {who(r)}: gross {fmt(r['gross_salary'])}, RAV "
                        f"{fmt(r.get('rav') or 0)}, due {fmt(due)}"
                        for r, due in short
                    ),
                    impact=total,
                    base=total,
                )
            )
    if not returns_entered(data, year):
        return out
    expected = {
        m: sum(
            (r.get("rav") or 0.0) if has_column else rav_due(data, r["gross_salary"]) for r in ls
        )
        for m, ls in payroll_by_month(lines).items()
    }
    rets = returns_of(data, year, "rav")
    declared = defaultdict(float)
    for r in rets:
        declared[r["period"].month] += r["tax_due"] or 0.0
    gaps = {
        m: due - declared[m] for m, due in expected.items() if due - declared[m] > tol(data, due)
    }
    if gaps:
        source = "withheld" if has_column else "due"
        out.append(
            finding(
                f"RAV declared below the RAV {source} in {len(gaps)} month(s): "
                + top(
                    f"{m:02d}/{year} {source} {fmt(expected[m])}, declared {fmt(declared[m])}"
                    for m in sorted(gaps)
                ),
                impact=sum(gaps.values()),
                base=sum(gaps.values()),
            )
        )
    return out


@control(
    "I7",
    "I",
    "Employee CFC withheld and declared",
    "Loi 77/10",
    "medium",
    needs=("payroll",),
)
def i7_cfc_employee(data, year):
    """Employee CFC (1 % of gross) on each payslip, and the CFC withheld each
    month covered by the CFC return. Skipped when the register has no employee
    CFC column; the employer and total CFC are checked by E17."""
    lines = data.payroll[year]
    if not any(r.get("cfc_employee") for r in lines):
        return []
    pct = rate(data, "cfc_employee_rate")
    out = []
    short = [
        (r, r["gross_salary"] * pct)
        for r in lines
        if r["gross_salary"] * pct - (r.get("cfc_employee") or 0.0)
        > tol(data, r["gross_salary"] * pct)
    ]
    if short:
        total = sum(due - (r.get("cfc_employee") or 0.0) for r, due in short)
        out.append(
            finding(
                f"Employee CFC below {pct:.0%} of gross on {len(short)} payslip(s), "
                f"{fmt(total)} short: "
                + top(
                    f"{label(r['month'])} {who(r)}: withheld {fmt(r.get('cfc_employee') or 0)}, "
                    f"due {fmt(due)}"
                    for r, due in short
                ),
                impact=total,
                base=total / pct,
            )
        )
    rets = returns_of(data, year, "cfc")
    if rets:
        declared = defaultdict(float)
        for r in rets:
            declared[r["period"].month] += r["tax_due"] or 0.0
        withheld = {
            m: sum(r.get("cfc_employee") or 0.0 for r in ls)
            for m, ls in payroll_by_month(lines).items()
        }
        gaps = {m: w - declared[m] for m, w in withheld.items() if w - declared[m] > tol(data, w)}
        if gaps:
            out.append(
                finding(
                    f"Employee CFC withheld but not declared in {len(gaps)} month(s): "
                    + top(
                        f"{m:02d}/{year} withheld {fmt(withheld[m])}, declared {fmt(declared[m])}"
                        for m in sorted(gaps)
                    ),
                    impact=sum(gaps.values()),
                    base=sum(gaps.values()),
                )
            )
    return out


# ----------------------------------------------------------- instalments
@control(
    "I6",
    "I",
    "IS instalments paid every quarter",
    "CGI art. 21",
    "high",
    needs=(),
)
def i6_is_instalments(data, year):
    """Each quarter needs an IS instalment paid: payments linked to the
    instalment returns of the quarter, or unlinked instalment proofs (a payment
    made by the 15th belongs to the previous month)."""
    if not returns_entered(data, year):
        return []
    paid = defaultdict(float)
    for r in returns_of(data, year, "is_instalment"):
        paid[(r["period"].month - 1) // 3 + 1] += r["tax_paid"] or 0.0
    for p in data.proofs:
        if p["tax_type"] != "is_instalment" or p["return_id"] or not p["date"]:
            continue
        period = add_months(p["date"], -1)
        if period.year == year:
            paid[(period.month - 1) // 3 + 1] += p["amount"]
    missing = [q for q in (1, 2, 3, 4) if paid[q] <= 0]
    if not missing:
        return []
    return [
        finding(
            f"No IS instalment paid for {len(missing)} quarter(s) of {year}: "
            + ", ".join(f"Q{q}" for q in missing)
            + ".",
            account_code="4449",
        )
    ]


# ------------------------------------------------------------ stamp duty
_FORMALITY = re.compile(
    r"\b(enregistrement|statuts|acte notari|notaire|bail|augmentation de capital"
    r"|cession de (parts|actions)|proces verbal|pv d ag|formalit)"
)


@control(
    "I8",
    "I",
    "Stamp duty on formalities is booked",
    "CGI art. 358-557",
    "low",
    needs=("gl",),
)
def i8_stamp_duty(data, year):
    """Expenses for deeds and formalities (6325, or labels naming a lease,
    deed, articles, registration...) with no stamp duty booked in the year
    (6462, 6478, 4477, or a line labelled timbre)."""
    gl = data.gl[year]
    formalities = [
        r
        for r in gl
        if r["account_code"].startswith("6")
        and r["debit"] > 0
        and (
            r["account_code"].startswith(FORMALITY_ACCOUNTS)
            or _FORMALITY.search(norm(r.get("label") or ""))
        )
    ]
    if not formalities:
        return []
    stamps = any(
        r["account_code"].startswith(STAMP_ACCOUNTS) or "timbre" in norm(r.get("label") or "")
        for r in gl
    )
    if stamps:
        return []
    total = sum(r["debit"] for r in formalities)
    return [
        finding(
            f"{len(formalities)} formality expense(s), total {fmt(total)}, and no stamp duty "
            "booked in the year: "
            + top(
                f"{r['date']} {r['account_code']} {r.get('label') or ''}: {fmt(r['debit'])}"
                for r in formalities
            ),
            base=total,
        )
    ]
