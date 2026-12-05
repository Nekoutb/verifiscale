"""Reconciliations: two independent sources compared line by line.

Pure Python. Each function returns ``(label_a, label_b, lines)`` where a line
is ``{"key", "label", "value_a", "value_b"}``; the difference is a − b.
A function returns None when the file it compares is not there (for instance
the suppliers sub-ledger when only the customers one was imported).
``data.returns`` holds the declared returns as dicts (tax_type, period
(date, first of month), base, tax_due and, for VAT, the optional split
vat_collected, vat_deductible, vat_deductible_assets, vat_credit_forward).
"""

import datetime
from collections import defaultdict

from .core import fmt

VAT_SPLIT = ("vat_collected", "vat_deductible", "vat_deductible_assets")

KINDS = [
    ("tb_gl", "Trial balance vs ledger"),
    ("suppliers", "Suppliers (40)"),
    ("customers", "Customers (41)"),
    ("inventory", "Inventory (class 3)"),
    ("bank", "Bank (52)"),
    ("is_instalments", "IS instalments"),
    ("vat", "VAT (TVA)"),
    ("entries_sources", "Ledger vs other entries files (FEC, journals)"),
    ("ap_subledger", "Supplier sub-ledger vs trial balance (40)"),
    ("ar_subledger", "Customer sub-ledger vs trial balance (41)"),
    ("ap_aging", "Aged payables vs trial balance (40)"),
    ("ar_aging", "Aged receivables vs trial balance (41)"),
    ("bank_statement", "Bank statements vs books (52)"),
    ("inventory_listing", "Inventory listing vs trial balance (class 3)"),
]
MONTHS = range(1, 13)


def _gl_net(gl, prefixes):
    totals = defaultdict(float)
    names = {}
    for r in gl:
        if r["account_code"].startswith(prefixes):
            totals[r["account_code"]] += r["debit"] - r["credit"]
            names.setdefault(r["account_code"], r.get("account_name") or "")
    return totals, names


def tb_gl(data, year):
    tb = data.tb.get(year, [])
    gl_totals, names = _gl_net(data.gl.get(year, []), tuple("123456789"))
    tb_mov = {r["account_code"]: r["period_debit"] - r["period_credit"] for r in tb}
    names.update({r["account_code"]: r.get("account_name") or "" for r in tb})
    lines = [
        {
            "key": code,
            "label": f"{code} {names.get(code, '')}".strip(),
            "value_a": tb_mov.get(code, 0.0),
            "value_b": gl_totals.get(code, 0.0),
        }
        for code in sorted(set(tb_mov) | set(gl_totals))
    ]
    return "Trial balance movement", "Ledger movement", lines


def _continuity(data, year, prefixes):
    """Closing balance in the TB against opening balance + ledger movements."""
    tb = [r for r in data.tb.get(year, []) if r["account_code"].startswith(prefixes)]
    gl_totals, names = _gl_net(data.gl.get(year, []), prefixes)
    lines = []
    for code in sorted({r["account_code"] for r in tb} | set(gl_totals)):
        rec = next((r for r in tb if r["account_code"] == code), None)
        opening = (rec["opening_debit"] - rec["opening_credit"]) if rec else 0.0
        closing = (rec["closing_debit"] - rec["closing_credit"]) if rec else 0.0
        label = (rec.get("account_name") if rec else names.get(code)) or ""
        lines.append(
            {
                "key": code,
                "label": f"{code} {label}".strip(),
                "value_a": closing,
                "value_b": opening + gl_totals.get(code, 0.0),
            }
        )
    return "Trial balance closing", "Opening + ledger", lines


def suppliers(data, year):
    return _continuity(data, year, ("40",))


def customers(data, year):
    return _continuity(data, year, ("41",))


def bank(data, year):
    return _continuity(data, year, ("52",))


def inventory(data, year):
    """Stock at closing against opening stock less the stock variation booked."""
    tb = data.tb.get(year, [])

    def net(prefixes, field):
        return sum(
            r[f"{field}_debit"] - r[f"{field}_credit"]
            for r in tb
            if r["account_code"].startswith(prefixes)
        )

    groups = [
        ("goods", "Goods (31 / 6031)", ("31",), ("6031",), -1),
        (
            "materials",
            "Materials and supplies (32-33 / 6032-6033)",
            ("32", "33"),
            ("6032", "6033"),
            -1,
        ),
        ("products", "Products (34-36 / 73)", ("34", "35", "36"), ("73",), -1),
    ]
    lines = []
    for key, label, stock, variation, sign in groups:
        closing = net(stock, "closing")
        opening = net(stock, "opening")
        var = net(variation, "closing")  # 603x debit = stock decrease; 73 credit = increase
        if not (closing or opening or var):
            continue
        lines.append(
            {"key": key, "label": label, "value_a": closing, "value_b": opening + sign * var}
        )
    return "Stock at closing", "Opening − variation", lines


def _monthly_gl(gl, prefixes, credit_positive=True):
    months = defaultdict(float)
    for r in gl:
        if r["account_code"].startswith(prefixes) and r.get("date"):
            amount = r["credit"] - r["debit"] if credit_positive else r["debit"] - r["credit"]
            months[r["date"].month] += amount
    return months


def _monthly_returns(data, year, tax_type, field):
    months = defaultdict(float)
    for ret in data.returns:
        if ret["tax_type"] == tax_type and ret["period"] and ret["period"].year == year:
            months[ret["period"].month] += ret[field] or 0.0
    return months


def is_instalments(data, year):
    """Declared IS instalments against the minimum-tax rate on monthly turnover."""
    rates = data.rates["minimum_tax_rate"]
    rate = rates.get(data.regime, rates["default"])
    sales = _monthly_gl(data.gl.get(year, []), ("70",))
    declared = _monthly_returns(data, year, "is_instalment", "tax_due")
    lines = [
        {
            "key": f"{year}-{m:02d}",
            "label": f"{m:02d}/{year}",
            "value_a": declared.get(m, 0.0),
            "value_b": sales.get(m, 0.0) * rate,
        }
        for m in MONTHS
        if declared.get(m) or sales.get(m)
    ]
    return "Declared instalments", f"{rate:.1%} of ledger sales", lines


def vat(data, year):
    """Declared VAT against the ledger, month by month: taxable sales, then the
    VAT collected and deductible when the return was entered with its split,
    else the net VAT (before the credit brought forward)."""
    gl = data.gl.get(year, [])
    sales = _monthly_gl(gl, ("70",))
    collected = _monthly_gl(gl, ("443",))
    deducted = _monthly_gl(gl, ("445",), credit_positive=False)
    returns = defaultdict(list)
    for ret in data.returns:
        if ret["tax_type"] == "tva" and ret["period"] and ret["period"].year == year:
            returns[ret["period"].month].append(ret)

    def total(rets, *fields):
        return sum(r.get(f) or 0.0 for r in rets for f in fields)

    lines = []
    for m in MONTHS:
        rets = returns.get(m, [])
        label = f"{m:02d}/{year}"
        if rets or sales.get(m):
            lines.append(
                {
                    "key": f"{year}-{m:02d}-base",
                    "label": f"{label} taxable sales",
                    "value_a": total(rets, "base"),
                    "value_b": sales.get(m, 0.0),
                }
            )
        split = rets and all(any(r.get(f) for f in VAT_SPLIT) for r in rets)
        if split:
            lines += [
                {
                    "key": f"{year}-{m:02d}-collected",
                    "label": f"{label} VAT collected",
                    "value_a": total(rets, "vat_collected"),
                    "value_b": collected.get(m, 0.0),
                },
                {
                    "key": f"{year}-{m:02d}-deductible",
                    "label": f"{label} VAT deductible",
                    "value_a": total(rets, "vat_deductible", "vat_deductible_assets"),
                    "value_b": deducted.get(m, 0.0),
                },
            ]
        elif rets or collected.get(m) or deducted.get(m):
            lines.append(
                {
                    "key": f"{year}-{m:02d}-vat",
                    "label": f"{label} net VAT",
                    "value_a": total(rets, "tax_due", "vat_credit_forward"),
                    "value_b": collected.get(m, 0.0) - deducted.get(m, 0.0),
                }
            )
    return "Declared", "Ledger", lines


# ------------------------------------------------------------ imported files
# Sub-ledgers, aged balances, bank statements and inventory listings against
# the books. These functions return None when the file is not there.
ENTRY_LABELS = {"gl": "General ledger", "fec": "FEC", "journal": "Journals"}
# side: class of the control accounts, accounts left out when the file gives no
# account (accruals, never in a partner ledger), sign of a normal balance.
PARTNER_SIDES = {
    "ap": ("40", ("408",), -1, "Suppliers"),
    "ar": ("41", ("418",), 1, "Customers"),
}


def entries_sources(data, year):
    """Movement per account of the entries the controls use (general ledger,
    else FEC, else journals) against the other entries files of the year."""
    other = data.entries_other.get(year) or {}
    used = ENTRY_LABELS.get(data.entries_source.get(year), "Ledger")
    mine, names = defaultdict(float), {}
    for r in data.gl.get(year, []):
        mine[r["account_code"]] += r["debit"] - r["credit"]
        names.setdefault(r["account_code"], r.get("account_name") or "")
    lines = []
    for kind in sorted(other):
        totals = other[kind]
        label = ENTRY_LABELS.get(kind, kind)
        lines += [
            {
                "key": f"{kind}-{code}",
                "label": f"{code} {names.get(code, '')}".strip() + f" ({label})",
                "value_a": mine.get(code, 0.0),
                "value_b": totals.get(code, 0.0),
            }
            for code in sorted(set(mine) | set(totals))
        ]
    return f"{used} (used by the controls)", "Other entries file", lines


def partner_key(line):
    return line.get("partner_code") or line.get("partner_name") or line.get("account_code") or ""


def partner_lines(lines, side):
    return [r for r in lines if r.get("side") == side]


def subledger_is_balance(lines):
    """True when the lines of a sub-ledger add up to closing balances: one row
    per partner, or entries with the opening balances carried forward. Entries
    alone (no opening row) only give the movements of the year."""
    dated = any(r.get("date") for r in lines)
    return not dated or any(r.get("line_type") == "opening" for r in lines)


def _tb_net(tb, field, prefixes, exclude=()):
    return sum(
        r[f"{field}_debit"] - r[f"{field}_credit"]
        for r in tb
        if r["account_code"].startswith(prefixes) and not r["account_code"].startswith(exclude)
    )


def _account_groups(lines, prefix, size):
    """Lines by control account: the first ``size`` digits of their account
    when it belongs to the class, else one group ("") for the whole class."""
    groups = defaultdict(list)
    for r in lines:
        code = r.get("account_code") or ""
        groups[code[:size] if code.startswith(prefix) and len(code) >= size else ""].append(r)
    return groups


def _scope(group, groups, prefix, left_out):
    """TB accounts of a group: (prefixes, excluded prefixes, label)."""
    if group:
        return (group,), (), group
    explicit = tuple(g for g in groups if g)
    note = f" ({', '.join(left_out)} left out)" if left_out else ""
    return (prefix,), (*left_out, *explicit), f"{prefix}{note}"


def _partners(data, year, side, lines, amount, movements=False):
    prefix, left_out, sign, name = PARTNER_SIDES[side]
    tb = data.tb.get(year, [])
    groups = _account_groups(lines, prefix, 3)
    result = []
    for group in sorted(groups):
        prefixes, exclude, label = _scope(group, groups, prefix, left_out)
        value = sum(amount(r) for r in groups[group])
        if movements:
            value += sign * _tb_net(tb, "opening", prefixes, exclude)
            label += " (TB opening + movements of the sub-ledger)"
        result.append(
            {
                "key": f"{side}-{group or prefix}",
                "label": f"{name} {label}",
                "value_a": value,
                "value_b": sign * _tb_net(tb, "closing", prefixes, exclude),
            }
        )
    return result


def _subledger(data, year, side):
    lines = partner_lines(data.subledgers.get(year, []), side)
    if not lines:
        return None
    sign = PARTNER_SIDES[side][2]
    result = _partners(
        data,
        year,
        side,
        lines,
        lambda r: sign * (r["debit"] - r["credit"]),
        movements=not subledger_is_balance(lines),
    )
    return "Sub-ledger", "Trial balance closing", result


def ap_subledger(data, year):
    """Supplier sub-ledger against the supplier accounts (40) of the TB."""
    return _subledger(data, year, "ap")


def ar_subledger(data, year):
    """Customer sub-ledger against the customer accounts (41) of the TB."""
    return _subledger(data, year, "ar")


def _aging(data, year, side):
    lines = partner_lines(data.aging.get(year, []), side)
    if not lines:
        return None
    result = _partners(data, year, side, lines, lambda r: r["balance"])
    return "Aged balance", "Trial balance closing", result


def ap_aging(data, year):
    """Aged payables against the supplier accounts (40) of the TB."""
    return _aging(data, year, "ap")


def ar_aging(data, year):
    """Aged receivables against the customer accounts (41) of the TB."""
    return _aging(data, year, "ar")


def bank_groups(lines):
    """Statement lines by ledger account; the bank accounts (52) as a whole as
    soon as one statement was imported without its ledger account."""
    groups = defaultdict(list)
    for r in lines:
        groups[r.get("account_code") or ""].append(r)
    return {"52": list(lines)} if "" in groups else dict(groups)


def bank_position(lines, year):
    """Balances and movements of the statements of one bank account.

    Statements are as printed by the bank: a credit is money received and a
    positive balance is money available (a debit balance of 52 in the books).
    ``closing`` is the latest closing balance up to 31/12, else the opening
    balance plus the movements; ``expected`` is the opening balance plus the
    movements up to the closing row (None unless both rows exist)."""
    end = datetime.date(year, 12, 31)
    dated = sorted((r for r in lines if r.get("date")), key=lambda r: r["date"])
    moves = [r for r in dated if r["line_type"] == "movement"]
    openings = [r for r in dated if r["line_type"] == "opening"]
    closings = [r for r in dated if r["line_type"] == "closing" and r["date"] <= end]
    first = openings[0] if openings else None
    last = closings[-1] if closings else None

    def net(until):
        return sum(r["credit"] - r["debit"] for r in moves if first["date"] <= r["date"] <= until)

    receipts, payments = defaultdict(float), defaultdict(float)
    for r in moves:
        if r["date"].year == year:
            receipts[r["date"].month] += r["credit"]
            payments[r["date"].month] += r["debit"]
    closing = last["balance"] if last else (first["balance"] + net(end) if first else None)
    expected = first["balance"] + net(last["date"]) if first and last else None
    return {
        "opening": first["balance"] if first else None,
        "closing": closing,
        "expected": expected,
        "receipts": receipts,
        "payments": payments,
    }


def bank_statement(data, year):
    """Bank statements against the bank accounts (52): receipts and payments of
    each month against the debits and credits of the ledger, the closing
    balance against the TB, and the statements against themselves (closing =
    opening + movements: a gap means missing lines or a missing statement)."""
    lines = data.bank.get(year, [])
    if not lines:
        return None
    gl, tb = data.gl.get(year, []), data.tb.get(year, [])
    result = []
    for account, rows in sorted(bank_groups(lines).items()):
        position = bank_position(rows, year)
        debits, credits = defaultdict(float), defaultdict(float)
        for r in gl:
            if r["account_code"].startswith(account) and r.get("date"):
                debits[r["date"].month] += r["debit"]
                credits[r["date"].month] += r["credit"]
        for m in MONTHS if gl else ():
            for key, label, stated, booked in (
                ("in", "receipts", position["receipts"], debits),
                ("out", "payments", position["payments"], credits),
            ):
                if stated.get(m) or booked.get(m):
                    result.append(
                        {
                            "key": f"{account}-{year}-{m:02d}-{key}",
                            "label": f"{account} {m:02d}/{year} {label}",
                            "value_a": stated.get(m, 0.0),
                            "value_b": booked.get(m, 0.0),
                        }
                    )
        if tb and position["closing"] is not None:
            result.append(
                {
                    "key": f"{account}-{year}-closing",
                    "label": f"{account} closing balance",
                    "value_a": position["closing"],
                    "value_b": _tb_net(tb, "closing", (account,)),
                }
            )
        if position["expected"] is not None:
            result.append(
                {
                    "key": f"{account}-{year}-continuity",
                    "label": f"{account} statements: closing against opening + movements",
                    "value_a": position["closing"],
                    "value_b": position["expected"],
                }
            )
    return "Bank statements", "Books (ledger, trial balance)", result


def inventory_listing(data, year):
    """Valued physical inventory against the stock accounts of the TB (class 3,
    depreciation 39 left out), by stock account when the listing gives it."""
    lines = data.inventory.get(year, [])
    if not lines:
        return None
    tb = data.tb.get(year, [])
    groups = _account_groups(lines, "3", 2)
    result = []
    for group in sorted(groups):
        prefixes, exclude, label = _scope(group, groups, "3", ("39",))
        result.append(
            {
                "key": f"stock-{group or 3}",
                "label": f"Stocks {label}",
                "value_a": sum(r["value"] for r in groups[group]),
                "value_b": _tb_net(tb, "closing", prefixes, exclude),
            }
        )
    return "Inventory listing", "Trial balance closing", result


FUNCTIONS = {
    "tb_gl": tb_gl,
    "suppliers": suppliers,
    "customers": customers,
    "inventory": inventory,
    "bank": bank,
    "is_instalments": is_instalments,
    "vat": vat,
    "entries_sources": entries_sources,
    "ap_subledger": ap_subledger,
    "ar_subledger": ar_subledger,
    "ap_aging": ap_aging,
    "ar_aging": ar_aging,
    "bank_statement": bank_statement,
    "inventory_listing": inventory_listing,
}
NEEDS = {
    "tb_gl": ("tb", "gl"),
    "suppliers": ("tb",),
    "customers": ("tb",),
    "inventory": ("tb",),
    "bank": ("tb",),
    "is_instalments": ("gl",),
    "vat": ("gl",),
    "entries_sources": ("gl", "entries_other"),
    "ap_subledger": ("subledgers", "tb"),
    "ar_subledger": ("subledgers", "tb"),
    "ap_aging": ("aging", "tb"),
    "ar_aging": ("aging", "tb"),
    "bank_statement": ("bank",),
    "inventory_listing": ("inventory", "tb"),
}


def reconcile(data, kind, year):
    if any(not getattr(data, need).get(year) for need in NEEDS[kind]):
        return None
    outcome = FUNCTIONS[kind](data, year)
    if outcome is None:  # the file of this reconciliation is not there
        return None
    label_a, label_b, lines = outcome
    for line in lines:
        line["value_a"] = round(line["value_a"])
        line["value_b"] = round(line["value_b"])
    return label_a, label_b, lines


def summary(lines, tolerance=1.0):
    differences = [line for line in lines if abs(line["value_a"] - line["value_b"]) > tolerance]
    total = sum(line["value_a"] - line["value_b"] for line in differences)
    return len(differences), total, f"{len(differences)} difference(s), net {fmt(total)}"
