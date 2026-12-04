"""Category H: LPF procedure (dates of the audit). Runs once per case."""

from ..core import add_months, control, finding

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
