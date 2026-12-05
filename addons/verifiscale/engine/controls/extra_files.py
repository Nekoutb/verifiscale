"""Checks on the other imported files: partner sub-ledgers, aged balances,
bank statements and inventory listings.

None of them is in the 143-control catalogue (engine-only checks, "-X" codes).
Each needs its file and stays silent without it; the figures are those of the
reconciliations of the same name (``engine/reconciliations.py``).
"""

import datetime
from collections import defaultdict

from .. import reconciliations as rec
from ..core import control, finding, fmt, top

SYSCOHADA = "AUDCIF / SYSCOHADA Révisé"
# Advances booked as such (suppliers in debit 409, customers in credit 419) are
# on the right side of the balance sheet already.
ADVANCES = {"ap": "409", "ar": "419"}
WRONG_SIDE = {
    "ap": "supplier(s) with a debit balance (advances, overpayments, payments without invoice)",
    "ar": "customer(s) with a credit balance (advances received, receipts without invoice)",
}
OLD_NOTE = {
    "ap": "An old unpaid debt is to be justified; a debt that is extinct or not justified "
    "is a profit.",
    "ar": "Check the recovery steps taken and the provisions or write-offs booked on them.",
}


def _by_partner(lines, side, amount):
    """Balance per partner (positive: owed to a supplier / by a customer),
    advances booked as such left out. Returns ``{partner: (name, balance)}``."""
    balances = {}
    for r in lines:
        if (r.get("account_code") or "").startswith(ADVANCES[side]):
            continue
        key = rec.partner_key(r)
        name, balance = balances.get(key, ("", 0.0))
        balances[key] = (name or r.get("partner_name") or key, balance + amount(r))
    return balances


def _wrong_side(data, side, balances, source):
    wrong = sorted(
        ((name, -balance) for name, balance in balances.values()),
        key=lambda item: -item[1],
    )
    wrong = [(name, amount) for name, amount in wrong if amount > data.rates["tolerance"]]
    if not wrong:
        return []
    total = sum(amount for _name, amount in wrong)
    items = top(f"{name}: {fmt(amount)}" for name, amount in wrong)
    return [
        finding(
            f"{len(wrong)} {WRONG_SIDE[side]} in the {source}, total {fmt(total)}: {items}. "
            "They are assets or liabilities of their own, not to be offset in the "
            "collective account.",
            base=total,
            account_code=rec.PARTNER_SIDES[side][0],
        )
    ]


@control(
    "A-X5",
    "A",
    "No supplier in debit or customer in credit in the sub-ledgers",
    "SYSCOHADA art. 34",
    "medium",
    needs=("subledgers",),
)
def a_x5_subledger_side(data, year):
    """Partners whose balance is on the unexpected side inside the collective
    account (the trial balance only shows the net of 401 or 411). Read from
    the sub-ledger when it gives balances (one row per partner, or entries
    with the opening balances), and left to A-X6 when an aged balance of the
    same side is imported.

    Not in the 143-control catalogue (engine-only check)."""
    results = []
    for side, (_prefix, _left_out, sign, _name) in rec.PARTNER_SIDES.items():
        lines = rec.partner_lines(data.subledgers[year], side)
        if not lines or not rec.subledger_is_balance(lines):
            continue
        if rec.partner_lines(data.aging.get(year, []), side):
            continue
        balances = _by_partner(lines, side, lambda r, s=sign: s * (r["debit"] - r["credit"]))
        results += _wrong_side(data, side, balances, "sub-ledger")
    return results


@control(
    "A-X6",
    "A",
    "No supplier in debit or customer in credit in the aged balances",
    "SYSCOHADA art. 34",
    "medium",
    needs=("aging",),
)
def a_x6_aging_side(data, year):
    """Same check as A-X5 on the aged payables and receivables.

    Not in the 143-control catalogue (engine-only check)."""
    results = []
    for side in rec.PARTNER_SIDES:
        lines = rec.partner_lines(data.aging[year], side)
        balances = _by_partner(lines, side, lambda r: r["balance"])
        results += _wrong_side(data, side, balances, "aged balance")
    return results


def _differences(data, outcome, what):
    if outcome is None:
        return []
    _label_a, _label_b, lines = outcome
    results = []
    for line in lines:
        difference = line["value_a"] - line["value_b"]
        if abs(difference) > data.rates["tolerance"]:
            results.append(
                finding(
                    f"{line['label']}: {what} {fmt(line['value_a'])} ≠ trial balance "
                    f"{fmt(line['value_b'])} (difference {fmt(difference)}).",
                    base=abs(difference),
                    account_code=line["key"].split("-")[-1],
                )
            )
    return results


@control(
    "G-X1",
    "G",
    "Partner sub-ledgers agree with the trial balance",
    f"{SYSCOHADA}: sub-ledgers centralised in the collective accounts",
    "medium",
    needs=("subledgers", "tb"),
)
def g_x1_subledger_tb(data, year):
    """Total of the supplier / customer sub-ledger against the closing balance
    of the accounts 40 / 41 (408 and 418 left out unless the file gives the
    accounts). A sub-ledger of entries without opening balances is compared
    as TB opening + its movements.

    Not in the 143-control catalogue (engine-only check)."""
    return _differences(data, rec.ap_subledger(data, year), "sub-ledger") + _differences(
        data, rec.ar_subledger(data, year), "sub-ledger"
    )


@control(
    "G-X2",
    "G",
    "Aged balances agree with the trial balance",
    f"{SYSCOHADA}: sub-ledgers centralised in the collective accounts",
    "medium",
    needs=("aging", "tb"),
)
def g_x2_aging_tb(data, year):
    """Total of the aged payables / receivables against the closing balance of
    the accounts 40 / 41.

    Not in the 143-control catalogue (engine-only check)."""
    return _differences(data, rec.ap_aging(data, year), "aged balance") + _differences(
        data, rec.ar_aging(data, year), "aged balance"
    )


@control(
    "G-X3",
    "G",
    "Receipts on the bank statements are in the books",
    "LPF: presumption of omitted receipts; SYSCOHADA account 52",
    "high",
    needs=("bank", "gl"),
)
def g_x3_bank_receipts(data, year):
    """Money received on the bank statements of the year (credits) against the
    debits of the bank account in the ledger. Only an excess of the statements
    over the books is reported; month-to-month timing differences are left to
    the reconciliation "Bank statements vs books".

    Not in the 143-control catalogue (engine-only check)."""
    results = []
    for account, rows in sorted(rec.bank_groups(data.bank[year]).items()):
        receipts = rec.bank_position(rows, year)["receipts"]
        booked = defaultdict(float)
        for r in data.gl[year]:
            if r["account_code"].startswith(account) and r.get("date"):
                booked[r["date"].month] += r["debit"]
        excess = sum(receipts.values()) - sum(booked.values())
        if excess <= data.rates["tolerance"]:
            continue
        months = [
            f"{m:02d}/{year}: {fmt(receipts[m] - booked.get(m, 0.0))}"
            for m in sorted(receipts)
            if receipts[m] - booked.get(m, 0.0) > data.rates["tolerance"]
        ]
        results.append(
            finding(
                f"Bank {account}: receipts on the statements {fmt(sum(receipts.values()))} "
                f"exceed the debits of the ledger {fmt(sum(booked.values()))} by {fmt(excess)} "
                f"({top(months)}). Receipts that are not booked are presumed to be omitted "
                "revenue unless explained (transfers between accounts, loans, entries "
                "booked net).",
                base=excess,
                account_code=account,
            )
        )
    return results


@control(
    "G-X4",
    "G",
    "Physical inventory agrees with the stock accounts",
    f"{SYSCOHADA}: annual physical inventory of stocks",
    "medium",
    needs=("inventory", "tb"),
)
def g_x4_inventory_tb(data, year):
    """Valued inventory listing against the closing balance of the stock
    accounts (class 3, depreciation 39 left out). A listing above the books
    means closing stock, hence profit, is understated: the IS on the gap is
    the estimated impact. Books above the listing are a shortage to justify.

    Not in the 143-control catalogue (engine-only check)."""
    results = []
    _label_a, _label_b, lines = rec.inventory_listing(data, year)
    for line in lines:
        gap = line["value_a"] - line["value_b"]
        if abs(gap) <= data.rates["tolerance"]:
            continue
        if gap > 0:
            note = (
                f"closing stock understated by {fmt(gap)}, and the result with it "
                f"(IS {fmt(gap * data.rates['is_rate'])})"
            )
        else:
            note = f"shortage of {fmt(-gap)} to justify (losses, or sales not invoiced)"
        results.append(
            finding(
                f"{line['label']}: inventory listing {fmt(line['value_a'])} ≠ trial balance "
                f"{fmt(line['value_b'])}: {note}.",
                impact=max(gap, 0.0) * data.rates["is_rate"],
                base=abs(gap),
                account_code=line["key"].split("-")[-1],
            )
        )
    return results


BUCKETS = ("not_due", "due_1_30", "due_31_60", "due_61_90", "due_over_90", "due_older")
OLD_DAYS = 360


@control(
    "G-X5",
    "G",
    "Old unsettled supplier and customer balances are justified",
    f"{SYSCOHADA}: debts and receivables at their true value (prudence)",
    "low",
    needs=("aging",),
)
def g_x5_old_balances(data, year):
    """Balances overdue by more than 90 days according to the buckets of the
    aged balance or, when the file has no bucket, items due (else dated) more
    than 360 days before the closing date. One finding per side.

    Not in the 143-control catalogue (engine-only check)."""
    closing = datetime.date(year, 12, 31)
    results = []
    for side, (prefix, _left_out, _sign, name) in rec.PARTNER_SIDES.items():
        lines = rec.partner_lines(data.aging[year], side)
        bucketed = any(r.get(key) for r in lines for key in BUCKETS)
        old = defaultdict(float)
        for r in lines:
            if bucketed:
                amount = (r.get("due_over_90") or 0.0) + (r.get("due_older") or 0.0)
            else:
                date = r.get("due_date") or r.get("document_date")
                amount = r["balance"] if date and (closing - date).days > OLD_DAYS else 0.0
            if amount > 0:
                old[r.get("partner_name") or rec.partner_key(r)] += amount
        total = sum(old.values())
        if total <= data.rates["tolerance"]:
            continue
        basis = (
            "overdue by more than 90 days"
            if bucketed
            else f"due or dated more than {OLD_DAYS} days before closing"
        )
        outstanding = sum(r["balance"] for r in lines)
        share = f" ({total / outstanding:.0%} of the aged balance)" if outstanding > 0 else ""
        items = top(
            f"{partner}: {fmt(amount)}"
            for partner, amount in sorted(old.items(), key=lambda item: -item[1])
        )
        results.append(
            finding(
                f"{name}: {len(old)} partner(s) with balances {basis}, total {fmt(total)}"
                f"{share}: {items}. {OLD_NOTE[side]}",
                base=total,
                account_code=prefix,
            )
        )
    return results
