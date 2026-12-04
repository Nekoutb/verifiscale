"""Category H: LPF procedure (dates of the audit). Runs once per case."""

import datetime

from ..core import add_months, control, finding, fmt, top

LPF = "LPF (Livre des procédures fiscales)"


@control(
    "H2",
    "H",
    "Audit notice sent early enough before fieldwork",
    "LPF art. L 13",
    "critical",
    needs=("case",),
)
def h2_notice_period(data, _year):
    notice, start = data.case.get("date_notice"), data.case.get("date_fieldwork_start")
    days = data.rates["lpf_notice_min_days"]
    if notice and start and (start - notice).days < days:
        return [
            finding(
                f"Fieldwork started {(start - notice).days} day(s) after the notice "
                f"({notice} → {start}); at least {days} days are required. The procedure may be "
                "void."
            )
        ]
    return []


@control(
    "H3",
    "H",
    "On-site fieldwork within the maximum duration",
    "LPF art. L 40",
    "high",
    needs=("case",),
)
def h3_fieldwork_duration(data, _year):
    start, end = data.case.get("date_fieldwork_start"), data.case.get("date_fieldwork_end")
    months = data.rates["lpf_fieldwork_max_months"]
    if data.case.get("case_type") != "vgc" or not (start and end):
        return []
    if end > add_months(start, months):
        return [
            finding(
                f"Fieldwork from {start} to {end} exceeds {months} months "
                f"({(end - start).days} days)."
            )
        ]
    return []


@control(
    "H4",
    "H",
    "Taxpayer reply period respected before the final notice",
    "LPF art. L 24",
    "high",
    needs=("case",),
)
def h4_reply_period(data, _year):
    reassessment, final = data.case.get("date_reassessment"), data.case.get("date_final_notice")
    days = data.rates["lpf_reply_days"]
    if reassessment and final and (final - reassessment).days < days:
        return [
            finding(
                f"Final notice {(final - reassessment).days} day(s) after the reassessment notice; "
                f"the taxpayer has {days} days to reply."
            )
        ]
    return []


@control(
    "H1",
    "H",
    "Audited years are not time-barred",
    "LPF art. L 34, L 35",
    "high",
    needs=("case",),
)
def h1_prescription(data, _year):
    notice = data.case.get("date_notice")
    if not notice:
        return []
    limit_years = data.rates["lpf_prescription_years"]
    oldest_allowed = notice.year - limit_years
    barred = [y for y in data.years if y < oldest_allowed]
    if barred:
        return [
            finding(
                f"Fiscal year(s) {', '.join(map(str, barred))} are older than {limit_years} years "
                f"at the notice date {notice}: reassessments on them are time-barred."
            )
        ]
    return []


@control(
    "H-X1", "H", "Procedure dates are recorded", f"{LPF}: procedure", "medium", needs=("case",)
)
def h_x1_missing_dates(data, _year):
    """Not in the 143-control catalogue (engine-only check)."""
    required = {
        "fieldwork": ["date_notice"],
        "contradictory": [
            "date_notice",
            "date_fieldwork_start",
            "date_fieldwork_end",
            "date_reassessment",
        ],
        "report": [
            "date_notice",
            "date_fieldwork_start",
            "date_fieldwork_end",
            "date_reassessment",
        ],
        "notified": [
            "date_notice",
            "date_fieldwork_start",
            "date_fieldwork_end",
            "date_reassessment",
        ],
        "closed": [
            "date_notice",
            "date_fieldwork_start",
            "date_fieldwork_end",
            "date_reassessment",
            "date_final_notice",
        ],
    }.get(data.case.get("state"), [])
    missing = [f for f in required if not data.case.get(f)]
    if missing:
        labels = data.case.get("date_labels", {})
        return [
            finding(
                "Missing for this status: " + ", ".join(labels.get(f, f) for f in missing) + "."
            )
        ]
    return []


# LPF art. L 26: the administration answers the taxpayer's reply within 60 days.
ADMIN_REPLY_DAYS = 60
# LPF art. L 24: reassessment notified within 60 days of the end of fieldwork.
REASSESSMENT_DAYS = 60
# LPF art. L 95: late interest 1.5 % per month of delay, capped at 50 % of the tax.
LATE_INTEREST_MONTHLY = 0.015
LATE_INTEREST_CAP = 0.50
# LPF art. L 4 + SYSCOHADA art. 24: books and vouchers are kept 10 years.
RETENTION_YEARS = 10
# Monthly returns are due by the 15th of the following month (CGI).
RETURN_DUE_DAY = 15


@control(
    "H5",
    "H",
    "Administration answered the taxpayer's reply in time",
    "LPF art. L 26",
    "critical",
    needs=("case",),
)
def h5_admin_reply(data, _year):
    """The final notice answers the taxpayer's reply; past the period the
    reassessment is void. Without a final notice, the period is checked
    against today's date."""
    reply, final = data.case.get("date_taxpayer_reply"), data.case.get("date_final_notice")
    days = data.rates.get("lpf_admin_reply_days", ADMIN_REPLY_DAYS)
    if not reply:
        return []
    if final:
        if (final - reply).days > days:
            return [
                finding(
                    f"Final notice {(final - reply).days} day(s) after the taxpayer's reply "
                    f"({reply} → {final}); the administration has {days} days. The reassessment "
                    "may be void."
                )
            ]
        return []
    if (datetime.date.today() - reply).days > days:
        return [
            finding(
                f"Taxpayer replied on {reply}; no final notice recorded after {days} days. "
                "The reassessment may be void."
            )
        ]
    return []


@control(
    "H6",
    "H",
    "Reassessment notified in time after the end of fieldwork",
    "LPF art. L 24",
    "critical",
    needs=("case",),
)
def h6_reassessment_delay(data, _year):
    """Checked when both dates are recorded: a case may close without any
    reassessment, so a missing notice is not flagged here (H-X1 lists the
    dates missing for the case status)."""
    end, notice = data.case.get("date_fieldwork_end"), data.case.get("date_reassessment")
    days = data.rates.get("lpf_reassessment_days", REASSESSMENT_DAYS)
    if end and notice and (notice - end).days > days:
        return [
            finding(
                f"Reassessment notified {(notice - end).days} day(s) after the end of fieldwork "
                f"({end} → {notice}); at most {days} days. The procedure may be void."
            )
        ]
    return []


def _months_late(due, paid):
    """Months of delay, each started month counting in full."""
    months = 0
    while add_months(due, months) < paid:
        months += 1
    return months


@control(
    "H7",
    "H",
    "Late interest on declared tax paid late or unpaid",
    "LPF art. L 95",
    "high",
    needs=("case",),
)
def h7_late_interest(data, _year):
    """Late interest at 1.5 % per started month, capped at 50 % of the tax, on
    monthly returns (due the 15th of the next month): on each payment made
    after the due date, and on the balance still unpaid at the reassessment
    notice (or the audit notice).

    The interest on reassessed tax is computed once the reassessments are
    settled, not here: the engine does not see the other controls' amounts."""
    monthly = data.rates.get("late_interest_monthly", LATE_INTEREST_MONTHLY)
    cap = data.rates.get("late_interest_cap", LATE_INTEREST_CAP)
    reference = data.case.get("date_reassessment") or data.case.get("date_notice")
    tol = data.rates["tolerance"]
    proofs = {}
    for p in data.proofs:
        if p.get("return_id"):
            proofs.setdefault(p["return_id"], []).append(p)
    items, total, base = [], 0.0, 0.0
    for ret in sorted(data.returns, key=lambda r: (r["period"], r["tax_type"])):
        if ret["document_kind"] not in ("monthly", "dmm") or ret["tax_due"] <= tol:
            continue
        due = add_months(ret["period"].replace(day=RETURN_DUE_DAY), 1)
        delays = []  # (amount, months)
        paid = 0.0
        for p in proofs.get(ret["id"], []):
            paid += p["amount"]
            if p.get("date") and p["date"] > due:
                delays.append((p["amount"], _months_late(due, p["date"])))
        unpaid = ret["tax_due"] - paid
        if unpaid > tol and reference and reference > due:
            delays.append((unpaid, _months_late(due, reference)))
        interest = sum(amount * min(monthly * months, cap) for amount, months in delays)
        if interest > tol:
            label = f"{ret['tax_type']} {ret['period']:%m/%Y}"
            items.append(
                f"{label}: {fmt(sum(a for a, _m in delays))} late "
                f"{max(m for _a, m in delays)} month(s) → {fmt(interest)}"
            )
            total += interest
            base += sum(a for a, _m in delays)
    if items:
        return [
            finding(
                f"Late interest of {fmt(total)} ({monthly:.1%} per month, capped at {cap:.0%}) "
                f"on declared tax paid late or unpaid: {top(items)}",
                impact=total,
                base=base,
            )
        ]
    return []


@control(
    "H9",
    "H",
    "Audited years are within the 10-year retention period",
    "LPF art. L 4 + SYSCOHADA art. 24",
    "medium",
    needs=("case",),
)
def h9_retention(data, _year):
    """Books and vouchers must be kept 10 years from the year end. For a year
    closed more than 10 years before the audit notice (possible for the
    imprescriptible withheld taxes, LPF art. L 35), the taxpayer is no longer
    required to produce them: findings on it cannot rest on the books."""
    notice = data.case.get("date_notice")
    if not notice:
        return []
    years = data.rates.get("lpf_retention_years", RETENTION_YEARS)
    old = [y for y in data.years if datetime.date(y + years, 12, 31) < notice]
    if old:
        return [
            finding(
                f"Fiscal year(s) {', '.join(map(str, old))} closed more than {years} years "
                f"before the notice of {notice}: the books need no longer be kept."
            )
        ]
    return []
