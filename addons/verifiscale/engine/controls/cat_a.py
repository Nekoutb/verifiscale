"""Category A: SYSCOHADA integrity of the trial balance and ledger."""

import re
from collections import Counter, defaultdict

from ..core import control, finding, fmt, gl_by_account, top

SYSCOHADA = "AUDCIF / SYSCOHADA Révisé"


@control(
    "A13-1",
    "A",
    "Trial balance closing balances are balanced",
    "SYSCOHADA art. 17.2 + 34",
    "critical",
)
def a13_1_tb_closing_balanced(data, year):
    tb = data.tb[year]
    debit = sum(r["closing_debit"] for r in tb)
    credit = sum(r["closing_credit"] for r in tb)
    if abs(debit - credit) > data.rates["tolerance"]:
        return [
            finding(
                f"Closing debit {fmt(debit)} ≠ closing credit {fmt(credit)} "
                f"(difference {fmt(debit - credit)}).",
                base=abs(debit - credit),
            )
        ]
    return []


@control(
    "A13-2",
    "A",
    "Trial balance opening balances are balanced",
    "SYSCOHADA art. 17.2 + 34",
    "critical",
)
def a13_2_tb_opening_balanced(data, year):
    tb = data.tb[year]
    debit = sum(r["opening_debit"] for r in tb)
    credit = sum(r["opening_credit"] for r in tb)
    if abs(debit - credit) > data.rates["tolerance"]:
        return [
            finding(
                f"Opening debit {fmt(debit)} ≠ opening credit {fmt(credit)}.",
                base=abs(debit - credit),
            )
        ]
    return []


@control(
    "A13b",
    "A",
    "Opening + movements = closing for each account",
    "SYSCOHADA art. 19",
    "high",
)
def a13b_tb_continuity(data, year):
    tb = data.tb[year]
    if not any(r["period_debit"] or r["period_credit"] for r in tb):
        return []  # movements not provided
    wrong = []
    for r in tb:
        expected = (r["opening_debit"] - r["opening_credit"]) + (
            r["period_debit"] - r["period_credit"]
        )
        actual = r["closing_debit"] - r["closing_credit"]
        if abs(expected - actual) > data.rates["tolerance"]:
            wrong.append(f"{r['account_code']}: expected {fmt(expected)}, closing {fmt(actual)}")
    if wrong:
        return [finding(f"{len(wrong)} account(s) do not add up: {top(wrong)}")]
    return []


@control(
    "A13-3",
    "A",
    "General ledger is balanced",
    "SYSCOHADA art. 17.2 + 34",
    "critical",
    needs=("gl",),
)
def a13_3_gl_balanced(data, year):
    gl = data.gl[year]
    debit = sum(r["debit"] for r in gl)
    credit = sum(r["credit"] for r in gl)
    if abs(debit - credit) > data.rates["tolerance"]:
        return [
            finding(
                f"Ledger debit {fmt(debit)} ≠ credit {fmt(credit)} "
                f"(difference {fmt(debit - credit)}).",
                base=abs(debit - credit),
            )
        ]
    return []


@control(
    "A1",
    "A",
    "Each journal entry is balanced",
    "SYSCOHADA art. 17.2",
    "critical",
    needs=("gl",),
)
def a1_gl_entries_balanced(data, year):
    entries = defaultdict(float)
    for r in data.gl[year]:
        if r.get("entry_ref"):
            entries[(r.get("journal") or "", r["entry_ref"])] += r["debit"] - r["credit"]
    wrong = [
        f"{j} {ref}: {fmt(diff)}"
        for (j, ref), diff in entries.items()
        if abs(diff) > data.rates["tolerance"]
    ]
    if wrong:
        return [finding(f"{len(wrong)} unbalanced entr(ies): {top(wrong)}")]
    return []


@control(
    "A13c",
    "A",
    "Trial balance movements match the general ledger",
    "SYSCOHADA art. 19",
    "high",
    needs=("tb", "gl"),
)
def a13c_tb_vs_gl(data, year):
    tb = data.tb[year]
    if not any(r["period_debit"] or r["period_credit"] for r in tb):
        return []
    gl = gl_by_account(data.gl[year])
    tb_mov = {r["account_code"]: (r["period_debit"], r["period_credit"]) for r in tb}
    wrong = []
    for code in sorted(set(tb_mov) | set(gl)):
        td, tc = tb_mov.get(code, (0.0, 0.0))
        gd, gc = gl.get(code, (0.0, 0.0))
        if abs((td - tc) - (gd - gc)) > data.rates["tolerance"]:
            wrong.append(f"{code}: TB {fmt(td - tc)} / GL {fmt(gd - gc)}")
    if wrong:
        return [finding(f"{len(wrong)} account(s) differ: {top(wrong)}")]
    return []


_CODE = re.compile(r"^[1-9]\d+$")


@control(
    "A5",
    "A",
    "Account codes follow the SYSCOHADA chart",
    "SYSCOHADA art. 18 + Titre VII",
    "high",
)
def a5_account_codes(data, year):
    wrong = sorted({r["account_code"] for r in data.tb[year] if not _CODE.match(r["account_code"])})
    if wrong:
        return [finding(f"Codes outside the chart (classes 1-9, digits only): {top(wrong)}")]
    return []


@control(
    "A-X1",
    "A",
    "Cash accounts have no credit balance",
    "LPF: presumption of omitted receipts; SYSCOHADA account 57",
    "high",
)
def a_x1_cash_credit(data, year):
    """A credit cash balance means more was paid out than received: the gap is
    presumed to come from undeclared receipts (TVA + IS at stake).

    Not in the 143-control catalogue (engine-only check)."""
    results = []
    for r in data.tb[year]:
        if r["account_code"].startswith("57"):
            balance = r["closing_debit"] - r["closing_credit"]
            if balance < -data.rates["tolerance"]:
                base = -balance
                impact = base * data.rates["vat_rate"] + base * data.rates["is_rate"]
                results.append(
                    finding(
                        f"Cash account {r['account_code']} has a credit balance of {fmt(base)}. "
                        f"Estimated impact: TVA {fmt(base * data.rates['vat_rate'])} + "
                        f"IS {fmt(base * data.rates['is_rate'])}.",
                        impact=impact,
                        base=base,
                        account_code=r["account_code"],
                    )
                )
    return results


@control(
    "A9-1",
    "A",
    "Supplier and customer accounts have the expected balance side",
    "SYSCOHADA art. 34",
    "medium",
)
def a9_1_third_party_side(data, year):
    """Debit supplier or credit customer balances are advances to show on the
    other side of the balance sheet, not to offset (non-compensation)."""
    odd = []
    for r in data.tb[year]:
        balance = r["closing_debit"] - r["closing_credit"]
        code = r["account_code"]
        if code.startswith("40") and balance > data.rates["tolerance"]:
            odd.append(f"{code} supplier debit {fmt(balance)}")
        elif code.startswith("41") and balance < -data.rates["tolerance"]:
            odd.append(f"{code} customer credit {fmt(-balance)}")
    if odd:
        return [finding(f"Balances on the unexpected side (advances or errors): {top(odd)}")]
    return []


@control(
    "A-X2", "A", "Suspense accounts are cleared at year end", f"{SYSCOHADA}, account 47", "medium"
)
def a_x2_suspense(data, year):
    """Not in the 143-control catalogue (engine-only check)."""
    open_items = [
        (r["account_code"], r["closing_debit"] - r["closing_credit"])
        for r in data.tb[year]
        if r["account_code"].startswith(("471", "472", "473", "474", "475", "476", "477"))
        and abs(r["closing_debit"] - r["closing_credit"]) > data.rates["tolerance"]
    ]
    if open_items:
        total = sum(abs(b) for _c, b in open_items)
        return [
            finding(
                "Suspense balances not cleared: " + top(f"{c}: {fmt(b)}" for c, b in open_items),
                base=total,
            )
        ]
    return []


@control(
    "A-X3",
    "A",
    "Ledger entries are dated within the fiscal year",
    f"{SYSCOHADA}: independence of periods",
    "medium",
    needs=("gl",),
)
def a_x3_dates_in_year(data, year):
    """Not in the 143-control catalogue (engine-only check)."""
    outside = [r for r in data.gl[year] if r["date"] and r["date"].year != year]
    if outside:
        dates = sorted({str(r["date"]) for r in outside})
        return [finding(f"{len(outside)} line(s) outside {year}: {top(dates)}")]
    return []


@control(
    "A-X4", "A", "No duplicate ledger lines", f"{SYSCOHADA}: double entry", "low", needs=("gl",)
)
def a_x4_duplicates(data, year):
    """Not in the 143-control catalogue (engine-only check)."""
    keys = Counter(
        (
            r["date"],
            r["account_code"],
            r["debit"],
            r["credit"],
            (r.get("label") or "").lower(),
            r.get("entry_ref") or "",
        )
        for r in data.gl[year]
        if r["debit"] or r["credit"]
    )
    dupes = [(k, n) for k, n in keys.items() if n > 1]
    if dupes:
        total = sum((k[2] + k[3]) * (n - 1) for k, n in dupes)
        items = [f"{k[0]} {k[1]} {fmt(k[2] or k[3])} ×{n}" for k, n in dupes]
        return [finding(f"{len(dupes)} line(s) repeated: {top(items)}", base=total)]
    return []


@control(
    "A9-2",
    "A",
    "Bank accounts with a credit balance are overdrafts",
    "SYSCOHADA art. 34",
    "medium",
)
def a9_2_bank_overdraft(data, year):
    """A credit bank balance is an overdraft (565), not to offset against the
    other bank accounts (non-compensation)."""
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
