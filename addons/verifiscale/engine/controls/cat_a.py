"""Category A: SYSCOHADA integrity of the trial balance and ledger."""

import re
from collections import Counter, defaultdict

from ..core import control, finding, fmt, gl_by_account, top, turnover

SYSCOHADA = "AUDCIF / SYSCOHADA Révisé"

# Opening entries (à-nouveaux): a ledger export often starts with the balances
# carried forward, booked on the first day in a journal of their own. They are
# not movements of the year: the trial balance shows them as opening balances.
# Same journals and labels as the FEC and journal readers (import_readers).
OPENING_JOURNALS = {"an", "ano", "anv", "anx", "ran", "rano", "anouv", "anouveau", "anouveaux"}
OPENING_LABEL = re.compile(
    r"\W*(?:[aà]\W*nouveaux?\b|solde\W+(?:initial|(?:d\W*)?ouverture)|"
    r"(?:opening|initial)\W+balance)",
    re.IGNORECASE,
)
_NOT_ALNUM = re.compile(r"[\W_]+")


def is_opening(line):
    """Ledger line of an opening (à-nouveau) entry, by its journal or label."""
    journal = line.get("journal")
    if journal and _NOT_ALNUM.sub("", journal).lower() in OPENING_JOURNALS:
        return True
    return bool(OPENING_LABEL.match(line.get("label") or ""))


def movements(lines):
    """Ledger lines of the year without the opening entries."""
    return [r for r in lines if not is_opening(r)]


def is_rate(data, year):
    """Income tax rate of the taxpayer for the year: the reduced rate when
    its turnover is within the limit (CGI art. 17), else the general rate,
    also when the turnover is not known."""
    sales = turnover(data.tb.get(year, []))
    if sales and sales <= data.rates["is_reduced_turnover_limit"]:
        return data.rates["is_rate_reduced"]
    return data.rates["is_rate"]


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
    """Net movement of each account in the trial balance against the ledger.
    A ledger that starts with opening entries (à-nouveaux) is compared without
    them, the trial balance showing them as opening balances; when the trial
    balance counts them in its movements, the whole ledger is compared."""
    tb = data.tb[year]
    if not any(r["period_debit"] or r["period_credit"] for r in tb):
        return []
    tb_mov = {r["account_code"]: (r["period_debit"], r["period_credit"]) for r in tb}

    def differences(lines):
        gl = gl_by_account(lines)
        wrong = []
        for code in sorted(set(tb_mov) | set(gl)):
            td, tc = tb_mov.get(code, (0.0, 0.0))
            gd, gc = gl.get(code, (0.0, 0.0))
            if abs((td - tc) - (gd - gc)) > data.rates["tolerance"]:
                wrong.append(f"{code}: TB {fmt(td - tc)} / GL {fmt(gd - gc)}")
        return wrong

    lines = data.gl[year]
    wrong = differences(lines)
    without_opening = movements(lines)
    if wrong and len(without_opening) < len(lines):
        wrong = min(wrong, differences(without_opening), key=len)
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
    other side of the balance sheet, not to offset (non-compensation). The
    accounts opened for them are on their expected side the other way round:
    409 (advances paid to suppliers) in debit, 419 (advances received from
    customers) in credit."""
    odd = []
    tol = data.rates["tolerance"]
    for r in data.tb[year]:
        balance = r["closing_debit"] - r["closing_credit"]
        code = r["account_code"]
        if code.startswith("409"):
            if balance < -tol:
                odd.append(f"{code} supplier advances credit {fmt(-balance)}")
        elif code.startswith("419"):
            if balance > tol:
                odd.append(f"{code} customer advances debit {fmt(balance)}")
        elif code.startswith("40") and balance > tol:
            odd.append(f"{code} supplier debit {fmt(balance)}")
        elif code.startswith("41") and balance < -tol:
            odd.append(f"{code} customer credit {fmt(-balance)}")
    if odd:
        return [finding(f"Balances on the unexpected side (advances or errors): {top(odd)}")]
    return []


SUSPENSE_ACCOUNTS = ("471", "474", "475")


@control(
    "A-X2", "A", "Suspense accounts are cleared at year end", f"{SYSCOHADA}, account 47", "medium"
)
def a_x2_suspense(data, year):
    """Suspense (471), periodic allocation (474) and transitional (475)
    accounts carry no balance at closing. The other 47 accounts are balance
    sheet items in their own right: unpaid calls on shares (472), operations
    for third parties (473), prepaid expenses (476), deferred income (477),
    translation differences (478, 479).

    Not in the 143-control catalogue (engine-only check)."""
    open_items = [
        (r["account_code"], r["closing_debit"] - r["closing_credit"])
        for r in data.tb[year]
        if r["account_code"].startswith(SUSPENSE_ACCOUNTS)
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


# SYSCOHADA art. 13: the Système minimal de trésorerie (SMT) is open to entities
# whose turnover does not exceed 60 M (trade), 40 M (crafts) or 30 M (services).
# Above the highest ceiling the Normal system (accrual accounting) is required.
SMT_TURNOVER_LIMIT = 60_000_000


@control(
    "A2",
    "A",
    "Each ledger line is dated and references a voucher",
    "SYSCOHADA art. 17.3",
    "high",
    needs=("gl",),
)
def a2_dated_voucher(data, year):
    """Every line must carry the date and the reference (entry number) of the
    supporting document."""
    no_date = [r for r in data.gl[year] if not r.get("date")]
    no_ref = [r for r in data.gl[year] if not (r.get("entry_ref") or "").strip()]
    results = []
    if no_date:
        results.append(
            finding(
                f"{len(no_date)} line(s) without a date: "
                + top(f"{r['account_code']} {fmt(r['debit'] or r['credit'])}" for r in no_date),
                base=sum(r["debit"] for r in no_date),
            )
        )
    if no_ref:
        results.append(
            finding(
                f"{len(no_ref)} line(s) without a voucher reference: "
                + top(
                    f"{r.get('date') or '?'} {r['account_code']} {fmt(r['debit'] or r['credit'])}"
                    for r in no_ref
                ),
                base=sum(r["debit"] for r in no_ref),
            )
        )
    return results


_LAST_NUMBER = re.compile(r"(\d+)(?!.*\d)")


@control(
    "A3",
    "A",
    "Entries are recorded in chronological order",
    "SYSCOHADA art. 16 al. 3-5 + art. 22",
    "high",
    needs=("gl",),
)
def a3_chronology(data, year):
    """Within a journal sequence, a higher entry number may not carry an
    earlier date than a lower one: that points to entries inserted or
    back-dated after the fact.

    Sequences are the entry references without their last number
    ("VT/2024/0012" -> "VT/2024/", number 12), per journal. Entries without a
    numbered reference or a date are left to A2."""
    entries = {}
    for r in data.gl[year]:
        ref = (r.get("entry_ref") or "").strip()
        match = _LAST_NUMBER.search(ref)
        if not (match and r.get("date")):
            continue
        key = (r.get("journal") or "", ref[: match.start()], int(match.group(1)), ref)
        entries[key] = min(entries.get(key, r["date"]), r["date"])
    sequences = defaultdict(list)
    for (journal, prefix, number, ref), date in entries.items():
        sequences[(journal, prefix)].append((number, ref, date))
    breaks = []
    for (journal, _prefix), items in sorted(sequences.items()):
        latest = None
        for _number, ref, date in sorted(items):
            if latest and date < latest[1]:
                breaks.append(f"{journal} {ref} dated {date} after {latest[0]} dated {latest[1]}")
            if not latest or date > latest[1]:
                latest = (ref, date)
    if breaks:
        return [finding(f"{len(breaks)} entr(ies) out of chronological order: {top(breaks)}")]
    return []


@control(
    "A4",
    "A",
    "Each ledger line shows its journal, account and description",
    "SYSCOHADA art. 17.5",
    "medium",
    needs=("gl",),
)
def a4_line_identification(data, year):
    """Each line must show its origin (journal), its account and its content
    (label). The voucher reference, the fourth element, is checked by A2."""
    gl = data.gl[year]
    missing = {
        "journal": [r for r in gl if not (r.get("journal") or "").strip()],
        "account": [r for r in gl if not (r.get("account_code") or "").strip()],
        "label": [r for r in gl if not (r.get("label") or "").strip()],
    }
    parts = [f"{len(rows)} without {what}" for what, rows in missing.items() if rows]
    if not parts:
        return []
    # Each incomplete line once, whatever it lacks.
    sample = {id(r): r for rows in missing.values() for r in rows}.values()
    return [
        finding(
            f"Of {len(gl)} line(s): {', '.join(parts)}. Examples: "
            + top(
                f"{r.get('date') or '?'} {r.get('entry_ref') or '?'} {r['account_code'] or '?'}"
                for r in sample
            )
        )
    ]


def _net(row, side):
    return row[f"{side}_debit"] - row[f"{side}_credit"]


@control(
    "A8",
    "A",
    "Opening balances equal the previous year's closing balances",
    "SYSCOHADA art. 34",
    "critical",
)
def a8_opening_vs_prior_closing(data, year):
    """Balance-sheet accounts (classes 1-5) of year N open at the closing
    balance of N-1; runs only when the N-1 trial balance is loaded.

    Accounts 11, 12 and 13 are compared together: the N-1 result is allocated
    at the start of N. When the N-1 trial balance is before the result entry
    (13 empty), the N-1 result (classes 6-8) is added to the N-1 closing."""
    prior = data.tb.get(year - 1)
    if not prior:
        return []
    tol = data.rates["tolerance"]
    equity = ("11", "12", "13")
    opening, closing_prior = defaultdict(float), defaultdict(float)
    for r in data.tb[year]:
        if r["account_code"][:1] in "12345":
            opening[r["account_code"]] += _net(r, "opening")
    for r in prior:
        if r["account_code"][:1] in "12345":
            closing_prior[r["account_code"]] += _net(r, "closing")
    wrong = []
    total = 0.0
    for code in sorted(set(opening) | set(closing_prior)):
        if code.startswith(equity):
            continue
        diff = opening.get(code, 0.0) - closing_prior.get(code, 0.0)
        if abs(diff) > tol:
            wrong.append(
                f"{code}: opening {fmt(opening.get(code, 0.0))} / N-1 closing "
                f"{fmt(closing_prior.get(code, 0.0))}"
            )
            total += abs(diff)
    equity_open = sum(v for c, v in opening.items() if c.startswith(equity))
    equity_prior = sum(v for c, v in closing_prior.items() if c.startswith(equity))
    if abs(sum(v for c, v in closing_prior.items() if c.startswith("13"))) <= tol:
        equity_prior += sum(_net(r, "closing") for r in prior if r["account_code"][:1] in "678")
    if abs(equity_open - equity_prior) > tol:
        wrong.append(
            f"11-13 (with N-1 result): opening {fmt(equity_open)} / N-1 closing {fmt(equity_prior)}"
        )
        total += abs(equity_open - equity_prior)
    if wrong:
        return [
            finding(
                f"{len(wrong)} account(s) do not open at the {year - 1} closing balance: "
                f"{top(wrong)}",
                base=total,
            )
        ]
    return []


_CORRECTION = re.compile(r"correction|erreur|rectif|r[ée]gularisation|redressement", re.IGNORECASE)
_PRIOR = re.compile(r"ant[ée]rieur|\bN\s*-\s*[1-9]\b|\b(?:19|20)\d\d\b", re.IGNORECASE)


@control(
    "A12",
    "A",
    "Corrections of prior-year errors go through retained earnings",
    "SYSCOHADA art. 20",
    "high",
    needs=("gl",),
)
def a12_prior_year_corrections(data, year):
    """An entry whose label describes the correction of a prior-year error
    (correction / error / rectification / regularisation keyword together with
    "antérieur", "N-1" or an earlier year) must be booked against retained
    earnings (12), not the result of the year (classes 6-7).

    Detection relies on labels, so corrections described otherwise are not
    found. The expense booked in classes 6-7 belongs to an earlier year and is
    not deductible from the year's result."""
    entries = defaultdict(list)
    for r in data.gl[year]:
        key = (r.get("journal") or "", r.get("entry_ref") or f"{r.get('date')}")
        entries[key].append(r)
    suspects, base, charge = [], 0.0, 0.0
    for (journal, ref), lines in sorted(entries.items()):
        labels = " ".join(r.get("label") or "" for r in lines)
        if not _CORRECTION.search(labels):
            continue
        prior = any(
            m.group(0)[:2] not in ("19", "20") or int(m.group(0)) < year
            for m in _PRIOR.finditer(labels)
        )
        if not prior or any(r["account_code"].startswith("12") for r in lines):
            continue
        pl = [r for r in lines if r["account_code"].startswith(("6", "7"))]
        if not pl:
            continue
        amount = sum(r["debit"] + r["credit"] for r in pl)
        net_charge = sum(r["debit"] - r["credit"] for r in pl)
        suspects.append(f"{journal} {ref}: {fmt(amount)}")
        base += amount
        charge += max(net_charge, 0.0)
    if suspects:
        return [
            finding(
                f"{len(suspects)} prior-year correction(s) booked in the result of the year "
                f"instead of retained earnings (12): {top(suspects)}. Net expense "
                f"{fmt(charge)} relates to earlier years and is not deductible.",
                impact=charge * is_rate(data, year),
                base=base,
            )
        ]
    return []


@control(
    "A14",
    "A",
    "Accounting system consistent with the previous year's turnover",
    "SYSCOHADA art. 13",
    "low",
)
def a14_accounting_system(data, year):
    """Above the SMT ceiling (60 M, the trade ceiling, the highest one) the
    Normal system is required. A trial balance with no customer (41) or
    supplier (40) account looks like cash-basis bookkeeping (SMT).

    Uses the N-1 turnover when the N-1 trial balance is loaded, else N's."""
    prior = data.tb.get(year - 1)
    basis = prior or data.tb[year]
    sales = turnover(basis)
    limit = data.rates.get("smt_turnover_limit", SMT_TURNOVER_LIMIT)
    if sales <= limit:
        return []
    codes = {r["account_code"] for r in data.tb[year]}
    if any(c.startswith(("40", "41")) for c in codes):
        return []
    return [
        finding(
            f"Turnover {'N-1' if prior else 'N'} {fmt(sales)} exceeds the SMT ceiling "
            f"{fmt(limit)}: the Normal system is required, but the trial balance has no "
            "customer (41) or supplier (40) account (cash-basis bookkeeping?)."
        )
    ]
