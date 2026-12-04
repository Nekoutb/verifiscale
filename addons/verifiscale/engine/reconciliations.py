"""Reconciliations: two independent sources compared line by line.

Pure Python. Each function returns ``(label_a, label_b, lines)`` where a line
is ``{"key", "label", "value_a", "value_b"}``; the difference is a − b.
``data.returns`` holds the declared returns as dicts (tax_type, period
(date, first of month), base, tax_due and, for VAT, the optional split
vat_collected, vat_deductible, vat_deductible_assets, vat_credit_forward).
"""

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


FUNCTIONS = {
    "tb_gl": tb_gl,
    "suppliers": suppliers,
    "customers": customers,
    "inventory": inventory,
    "bank": bank,
    "is_instalments": is_instalments,
    "vat": vat,
}
NEEDS = {
    "tb_gl": ("tb", "gl"),
    "suppliers": ("tb",),
    "customers": ("tb",),
    "inventory": ("tb",),
    "bank": ("tb",),
    "is_instalments": ("gl",),
    "vat": ("gl",),
}


def reconcile(data, kind, year):
    if any(not getattr(data, need).get(year) for need in NEEDS[kind]):
        return None
    label_a, label_b, lines = FUNCTIONS[kind](data, year)
    for line in lines:
        line["value_a"] = round(line["value_a"])
        line["value_b"] = round(line["value_b"])
    return label_a, label_b, lines


def summary(lines, tolerance=1.0):
    differences = [line for line in lines if abs(line["value_a"] - line["value_b"]) > tolerance]
    total = sum(line["value_a"] - line["value_b"] for line in differences)
    return len(differences), total, f"{len(differences)} difference(s), net {fmt(total)}"
