"""Read this database's General Ledger (``account.move.line``), read-only.

VeriFiscale does not depend on ``account``: the model is looked up at run time
and the reader is refused unless Accounting is installed **and** the company
allows it. Reads run as the current user, so Odoo's own accounting access
rights apply; nothing under ``account.*`` is ever written.
"""

from collections import defaultdict

BATCH = 10000
RETAINED_EARNINGS = "1210"
RETAINED_EARNINGS_NAME = "Report à nouveau (results of earlier years, computed)"


def accounting_installed(env):
    return "account.move.line" in env


def gl_allowed(env, company):
    return accounting_installed(env) and bool(company.sudo().verifiscale_gl_access)


def _domain(company, date_from=None, date_to=None, journal_codes=None, before=None):
    domain = [("company_id", "=", company.id), ("parent_state", "=", "posted")]
    if before:
        domain.append(("date", "<", before))
    if date_from:
        domain.append(("date", ">=", date_from))
    if date_to:
        domain.append(("date", "<=", date_to))
    if journal_codes:
        domain.append(("journal_id.code", "in", journal_codes))
    return domain


def read_lines(env, company, date_from, date_to, journal_codes=None):
    """Posted journal items of the period, as reader records (see import_readers)."""
    Line = env["account.move.line"].with_company(company)
    domain = _domain(company, date_from, date_to, journal_codes)
    fields = [
        "date",
        "journal_id",
        "move_name",
        "account_id",
        "name",
        "partner_id",
        "debit",
        "credit",
    ]
    accounts = {}
    journals = {}
    records = []
    offset = 0
    while True:
        batch = Line.search_read(domain, fields, offset=offset, limit=BATCH, order="date, id")
        if not batch:
            break
        offset += len(batch)
        account_ids = {r["account_id"][0] for r in batch if r["account_id"]} - accounts.keys()
        if account_ids:
            for acc in env["account.account"].with_company(company).browse(account_ids):
                accounts[acc.id] = (acc.code or "", acc.name or "")
        journal_ids = {r["journal_id"][0] for r in batch if r["journal_id"]} - journals.keys()
        if journal_ids:
            for journal in env["account.journal"].browse(journal_ids):
                journals[journal.id] = journal.code or ""
        for r in batch:
            code, name = accounts.get(r["account_id"] and r["account_id"][0], ("", ""))
            records.append(
                {
                    "date": r["date"],
                    "journal": journals.get(r["journal_id"] and r["journal_id"][0], ""),
                    "entry_ref": r["move_name"] or "",
                    "account_code": code,
                    "account_name": name,
                    "label": r["name"] or "",
                    "partner": r["partner_id"][1] if r["partner_id"] else "",
                    "debit": r["debit"],
                    "credit": r["credit"],
                }
            )
        if len(batch) < BATCH:
            break
    return records


def read_opening(env, company, date_from, journal_codes=None):
    """``{account_code: (name, debit, credit)}`` of posted items before ``date_from``."""
    Line = env["account.move.line"].with_company(company)
    groups = Line._read_group(
        _domain(company, journal_codes=journal_codes, before=date_from),
        ["account_id"],
        ["debit:sum", "credit:sum"],
    )
    return {
        account.code: (account.name, debit or 0.0, credit or 0.0)
        for account, debit, credit in groups
        if account
    }


def build_trial_balance(opening, period_records):
    """Trial balance records from opening balances and period GL records."""
    names = {}
    open_net = defaultdict(float)
    for code, (name, debit, credit) in opening.items():
        if code[:1] in ("6", "7", "8"):
            # Income and expenses of earlier years are closed into retained
            # earnings: SYSCOHADA opens class 6-8 at zero each year.
            code, name = RETAINED_EARNINGS, RETAINED_EARNINGS_NAME
        names[code] = name
        open_net[code] += debit - credit
    period = defaultdict(lambda: [0.0, 0.0])
    for rec in period_records:
        period[rec["account_code"]][0] += rec["debit"]
        period[rec["account_code"]][1] += rec["credit"]
        names.setdefault(rec["account_code"], rec.get("account_name", ""))
    records = []
    for code in sorted(set(open_net) | set(period)):
        o = open_net.get(code, 0.0)
        pd, pc = period.get(code, (0.0, 0.0))
        closing = o + pd - pc
        records.append(
            {
                "account_code": code,
                "account_name": names.get(code, ""),
                "opening_debit": max(o, 0.0),
                "opening_credit": max(-o, 0.0),
                "period_debit": pd,
                "period_credit": pc,
                "closing_debit": max(closing, 0.0),
                "closing_credit": max(-closing, 0.0),
            }
        )
    return records
