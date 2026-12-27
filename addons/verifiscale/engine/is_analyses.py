"""IS analyses: one function per kind, returning proposed lines.

Pure Python. Each line is a dict with ``key`` (stable, so an auditor's
override survives a recompute), ``date``, ``account_code``, ``label``,
``partner``, ``amount``, ``verdict`` (ok / add_back / review), ``add_back`` and
``note``. SYSCOHADA account prefixes and thresholds confirmed by the user
on 2026-12-04.
"""

import re
import unicodedata
from collections import defaultdict

from .core import fmt, turnover

KINDS = [
    ("cash_payments", "Cash payments (art. 7 bis)"),
    ("small_equipment", "Small equipment"),
    ("shareholder_interest", "Shareholder current-account interest"),
    ("donations", "Donations"),
    ("insurance", "Insurance premiums"),
    ("personnel", "Personnel charges"),
    ("depreciation", "Depreciation"),
    ("provisions", "Provisions"),
    ("shareholder_accounts", "Shareholder accounts"),
    ("sundry_accounts", "Sundry debtors and creditors"),
]

ACCOUNTS = {
    "small_equipment": ("6056", "6054"),
    "shareholder_interest": ("6741", "6742"),
    "shareholder_current": ("462",),
    "donations": ("6582", "6583"),
    "insurance": ("625",),
    "personnel": ("66",),
    "provisions": ("691", "697", "6911", "6971"),
    "shareholder_accounts": ("46",),
    "sundry_accounts": ("47",),
}

_BENEFITS = re.compile(
    r"avantage|gratification|prime exceptionnelle|cadeau|voyage|indemnit[ée] de d[ée]part",
    re.IGNORECASE,
)
_DOUBTFUL = re.compile(r"douteu|litig", re.IGNORECASE)


def normalise_name(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\b(sa|sarl|sas|ets|ste|societe|cie|s a)\b", " ", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _line(rec, verdict, add_back, note="", amount=None, key=None):
    amount = rec["debit"] - rec["credit"] if amount is None else amount
    return {
        "key": key
        or "|".join(
            str(x)
            for x in (
                rec.get("date"),
                rec.get("journal"),
                rec.get("entry_ref"),
                rec["account_code"],
                round(amount),
            )
        ),
        "date": rec.get("date"),
        "account_code": rec["account_code"],
        "label": rec.get("label") or rec.get("account_name") or "",
        "partner": rec.get("partner") or "",
        "amount": round(amount),
        "verdict": verdict,
        "add_back": round(add_back),
        "note": note,
    }


def _expense_lines(gl, prefixes):
    return [r for r in gl if r["account_code"].startswith(prefixes) and r["debit"] > 0]


# ------------------------------------------------------------------- analyses
def cash_payments(data, year):
    """Expenses paid in cash from the limit are not deductible."""
    limit = data.rates["cash_payment_limit"]
    gl = data.gl.get(year, [])
    entries = defaultdict(list)
    for r in gl:
        if r.get("entry_ref"):
            entries[(r.get("journal"), r["entry_ref"])].append(r)
    lines = []
    for r in gl:
        if not (r["account_code"].startswith("57") and r["credit"] >= limit):
            continue
        others = [o for o in entries.get((r.get("journal"), r.get("entry_ref")), []) if o is not r]
        counterparts = {o["account_code"][:1] for o in others if o["debit"]}
        if others and counterparts <= {"5"}:
            lines.append(_line(r, "ok", 0, "Transfer between treasury accounts", r["credit"]))
        elif counterparts & {"6", "2", "4"} or not others:
            note = "" if others else "Counterpart unknown (no entry reference): check the use."
            verdict = "add_back" if others else "review"
            lines.append(_line(r, verdict, r["credit"] if others else 0, note, r["credit"]))
        else:
            lines.append(_line(r, "review", 0, "Check the counterpart", r["credit"]))
    return lines


def small_equipment(data, year):
    """Items booked as small equipment from the limit must be capitalised."""
    limit = data.rates["small_equipment_limit"]
    lines = []
    for r in _expense_lines(data.gl.get(year, []), ACCOUNTS["small_equipment"]):
        amount = r["debit"] - r["credit"]
        if amount >= limit:
            lines.append(
                _line(r, "add_back", amount, f"≥ {fmt(limit)}: capitalise and depreciate instead")
            )
    return lines


def shareholder_interest(data, year):
    """Interest on shareholder current accounts above BEAC rate + margin."""
    gl_lines = _expense_lines(data.gl.get(year, []), ACCOUNTS["shareholder_interest"])
    if not gl_lines:
        return []
    tb = data.tb.get(year, [])
    current = [r for r in tb if r["account_code"].startswith(ACCOUNTS["shareholder_current"])]
    opening = sum(r["opening_credit"] - r["opening_debit"] for r in current)
    closing_bal = sum(r["closing_credit"] - r["closing_debit"] for r in current)
    average = max((opening + closing_bal) / 2, 0.0)
    beac = data.beac_rates.get(year, data.rates["beac_rate_default"])
    allowed_rate = beac + data.rates["shareholder_interest_margin"]
    allowed = average * allowed_rate
    total = sum(r["debit"] - r["credit"] for r in gl_lines)
    excess = max(total - allowed, 0.0)
    note = (
        f"Average current account {fmt(average)} × ({beac:.2%} BEAC + "
        f"{data.rates['shareholder_interest_margin']:.2%}) = {fmt(allowed)} deductible; "
        f"interest {fmt(total)}"
    )
    return [
        _line(
            r,
            "add_back" if excess else "ok",
            excess * (r["debit"] - r["credit"]) / total if total else 0,
            note,
        )
        for r in gl_lines
    ]


def is_sports_donation(data, r):
    """A donation line to an elite sports club or approved sports body
    (CGI art. 7-A-5), from the donee registry."""
    return normalise_name(r.get("partner") or r.get("label")) in data.sports_donees


def sports_donations(data, year):
    """Total donations of ``year`` to elite sports donees, from the ledger."""
    return sum(
        r["debit"] - r["credit"]
        for r in _expense_lines(data.gl.get(year, []), ACCOUNTS["donations"])
        if is_sports_donation(data, r)
    )


def donations(data, year):
    """Only donations to approved donees, within a share of turnover, are
    deductible: 0.5 % of turnover, and a separate 5 % for elite sports clubs
    and approved sports bodies (CGI art. 7-A-5)."""
    lines = []
    approved = {"general": [], "sports": []}
    for r in _expense_lines(data.gl.get(year, []), ACCOUNTS["donations"]):
        name = normalise_name(r.get("partner") or r.get("label"))
        status = data.donees.get(name)
        if status:
            sports = is_sports_donation(data, r)
            line = _line(r, "ok", 0, "Approved sports donee" if sports else "Approved donee")
            approved["sports" if sports else "general"].append(line)
        else:
            reason = "Donee not approved" if status is False else "Donee not in the registry"
            line = _line(r, "add_back", r["debit"] - r["credit"], reason)
        lines.append(line)
    sales = max(turnover(data.tb.get(year, [])), 0.0)
    ratios = {
        "general": data.rates["donation_turnover_ratio"],
        "sports": data.rates.get("donation_sports_turnover_ratio", 0.05),
    }
    for kind, group in approved.items():
        limit = sales * ratios[kind]
        total = sum(line["amount"] for line in group)
        if total > limit and total:
            excess = total - limit
            for line in group:
                line["verdict"] = "add_back"
                line["add_back"] = round(excess * line["amount"] / total)
                line["note"] = f"{line['note']}; total above the limit {fmt(limit)}"
    return lines


def insurance(data, year):
    """Premiums paid to insurers that are not approved are not deductible."""
    lines = []
    for r in _expense_lines(data.gl.get(year, []), ACCOUNTS["insurance"]):
        name = normalise_name(r.get("partner") or r.get("label"))
        if name and any(ins and ins in name for ins in data.insurers):
            lines.append(_line(r, "ok", 0, "Approved insurer"))
        else:
            lines.append(
                _line(
                    r, "add_back", r["debit"] - r["credit"], "Insurer not in the approved registry"
                )
            )
    return lines


def personnel(data, year):
    """Benefits and exceptional payments to review (deductibility depends on the case)."""
    return [
        _line(r, "review", 0, "Benefit or exceptional payment: check it is declared in payroll")
        for r in _expense_lines(data.gl.get(year, []), ACCOUNTS["personnel"])
        if _BENEFITS.search(r.get("label") or "")
    ]


def depreciation(data, year):
    """Depreciation above the CGI art. 7 rate (± 0.5 point), and depreciation of land."""
    from .rates import depreciation_check  # noqa: PLC0415

    lines = []
    for r in data.fa.get(year, []):
        if not r["depreciation_year"]:
            continue
        cat, allowed, excess, flagged = depreciation_check(data.rates, r)
        rec = {
            "account_code": r["account_code"],
            "label": r["name"],
            "debit": r["depreciation_year"],
            "credit": 0.0,
            "date": r.get("acquisition_date"),
        }
        note = f"{cat.label}: {cat.rate:.2%} of {fmt(r['gross_value'])} = {fmt(allowed)} allowed"
        lines.append(
            _line(
                rec,
                "add_back" if flagged else "ok",
                excess,
                note,
                key=f"fa|{r.get('asset_code') or r['name']}",
            )
        )
    return lines


def provisions(data, year):
    """Only provisions for specific, probable losses are deductible."""
    lines = []
    for r in _expense_lines(data.gl.get(year, []), ACCOUNTS["provisions"]):
        if _DOUBTFUL.search(r.get("label") or ""):
            lines.append(
                _line(r, "review", 0, "Doubtful debt: deductible if individually justified")
            )
        else:
            lines.append(
                _line(r, "add_back", r["debit"] - r["credit"], "General provision: not deductible")
            )
    return lines


def _balance_lines(data, year, prefixes, side, note):
    lines = []
    for r in data.tb.get(year, []):
        if not r["account_code"].startswith(prefixes):
            continue
        balance = r["closing_debit"] - r["closing_credit"]
        if (side == "debit" and balance > data.rates["tolerance"]) or (
            side == "any" and abs(balance) > data.rates["tolerance"]
        ):
            rec = {
                "account_code": r["account_code"],
                "label": r.get("account_name") or "",
                "debit": max(balance, 0.0),
                "credit": max(-balance, 0.0),
            }
            lines.append(
                _line(rec, "review", 0, note, amount=balance, key=f"tb|{r['account_code']}")
            )
    return lines


def shareholder_accounts(data, year):
    """Debit balances on shareholder accounts: possible disguised distributions."""
    return _balance_lines(
        data,
        year,
        ACCOUNTS["shareholder_accounts"],
        "debit",
        "Debit balance: advance to a shareholder (possible distribution)",
    )


def sundry_accounts(data, year):
    """Sundry debtors and creditors left open at year end."""
    return _balance_lines(
        data,
        year,
        ACCOUNTS["sundry_accounts"],
        "any",
        "Open balance: obtain the detail and supporting documents",
    )


FUNCTIONS = {
    "cash_payments": cash_payments,
    "small_equipment": small_equipment,
    "shareholder_interest": shareholder_interest,
    "donations": donations,
    "insurance": insurance,
    "personnel": personnel,
    "depreciation": depreciation,
    "provisions": provisions,
    "shareholder_accounts": shareholder_accounts,
    "sundry_accounts": sundry_accounts,
}


def analyse(data, kind, year):
    return FUNCTIONS[kind](data, year)


def total_add_back(lines):
    return sum(line["add_back"] for line in lines)


__all__ = ["KINDS", "analyse", "normalise_name", "total_add_back"]
