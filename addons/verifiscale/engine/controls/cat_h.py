"""Category H: LPF procedure (dates of the audit). Runs once per case."""

from ..core import add_months, control, finding

LPF = "LPF (Livre des procédures fiscales)"


@control(
    "H01",
    "H",
    "Audit notice sent early enough before fieldwork",
    f"{LPF}: audit notice period",
    "high",
    needs=("case",),
)
def h01_notice_period(data, _year):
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
    "H02",
    "H",
    "On-site fieldwork within the maximum duration",
    f"{LPF}: duration of on-site audit",
    "high",
    needs=("case",),
)
def h02_fieldwork_duration(data, _year):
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
    "H03",
    "H",
    "Taxpayer reply period respected before the final notice",
    f"{LPF}: reply to the reassessment notice",
    "high",
    needs=("case",),
)
def h03_reply_period(data, _year):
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
    "H04",
    "H",
    "Audited years are not time-barred",
    f"{LPF}: limitation period (droit de reprise)",
    "critical",
    needs=("case",),
)
def h04_prescription(data, _year):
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


@control("H05", "H", "Procedure dates are recorded", f"{LPF}: procedure", "medium", needs=("case",))
def h05_missing_dates(data, _year):
    required = {
        "fieldwork": ["date_notice"],
        "report": ["date_notice", "date_fieldwork_start", "date_fieldwork_end"],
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
