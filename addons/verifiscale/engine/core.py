"""Control registry, case data container and accounting helpers.

Pure Python: no Odoo import. ``services/controls_runner.py`` builds a
:class:`CaseData` from Odoo records and calls :func:`run`.
"""

import calendar
import dataclasses
import datetime
import re

SEVERITIES = ("info", "low", "medium", "high", "critical")
CATEGORIES = {
    "A": "SYSCOHADA integrity",
    "B": "Valuation and SIG",
    "C": "Corporate income tax (IS)",
    "D": "VAT (TVA)",
    "E": "Payroll tax, withholding and TSR",
    "F": "Supplier invoices (content and form)",
    "G": "Cross-checks and consistency",
    "H": "LPF procedure",
    "I": "Other annual taxes and contributions",
}

# Optional VAT split of a return, as printed on it (see verifiscale.tax.return).
VAT_SPLIT_FIELDS = (
    "vat_collected",
    "vat_deductible",
    "vat_deductible_assets",
    "vat_credit_forward",
)


@dataclasses.dataclass
class Control:
    code: str
    category: str
    title: str
    legal_ref: str
    severity: str
    needs: tuple
    func: object
    description: str = ""


@dataclasses.dataclass
class CaseData:
    """Everything a control may read. Lists hold reader-format dicts."""

    years: list
    tb: dict = dataclasses.field(default_factory=dict)  # year -> [tb records]
    gl: dict = dataclasses.field(default_factory=dict)  # year -> [gl records]
    fa: dict = dataclasses.field(default_factory=dict)  # year -> [fa records]
    case: dict = dataclasses.field(default_factory=dict)
    regime: str = "reel"
    rates: dict = dataclasses.field(default_factory=dict)
    add_backs: dict = dataclasses.field(default_factory=dict)  # year -> amount (IS analyses)
    analysed: dict = dataclasses.field(default_factory=dict)  # year -> {IS analysis kinds}
    beac_rates: dict = dataclasses.field(default_factory=dict)  # year -> rate (0.035)
    insurers: set = dataclasses.field(default_factory=set)  # normalised approved names
    donees: dict = dataclasses.field(default_factory=dict)  # normalised name -> approved
    sports_donees: set = dataclasses.field(default_factory=set)  # elite sports (art. 7-A-5)
    invoices: dict = dataclasses.field(default_factory=dict)  # year -> [supplier invoices]
    returns: list = dataclasses.field(default_factory=list)  # declared returns and notices
    proofs: list = dataclasses.field(default_factory=list)  # payment proofs
    taxpayer: dict = dataclasses.field(default_factory=dict)  # name, niu, regime, sector...
    payroll: dict = dataclasses.field(default_factory=dict)  # year -> [payroll lines]
    # ``gl`` holds the ledger lines of ONE source per year: the general ledger,
    # else the FEC, else the journals. ``entries_other`` keeps the movement per
    # account of the sources not used: {kind: {account: debit − credit}}.
    entries_source: dict = dataclasses.field(default_factory=dict)  # year -> gl | fec | journal
    entries_other: dict = dataclasses.field(default_factory=dict)
    subledgers: dict = dataclasses.field(default_factory=dict)  # year -> [sub-ledger lines]
    aging: dict = dataclasses.field(default_factory=dict)  # year -> [aged-balance lines]
    bank: dict = dataclasses.field(default_factory=dict)  # year -> [bank statement lines]
    inventory: dict = dataclasses.field(default_factory=dict)  # year -> [inventory lines]


# Engine codes are the catalogue codes (controls_catalog.json). Several checks
# implementing one catalogue control get a suffix ("A13-1", "A13-2"); checks
# with no catalogue equivalent are "<category>-X<n>" ("A-X1").
_SUFFIX = re.compile(r"-\d+$")


def base_code(code):
    """Catalogue code an engine control implements: "A13-2" -> "A13"."""
    return _SUFFIX.sub("", code)


REGISTRY = {}


def control(code, category, title, legal_ref, severity, needs=("tb",), description=""):
    """Register a control function ``f(data, year) -> list of finding dicts``.

    Controls with ``needs=("case",)`` run once per case with ``year=None``.
    """

    def wrap(func):
        REGISTRY[code] = Control(
            code, category, title, legal_ref, severity, tuple(needs), func, description
        )
        return func

    return wrap


def finding(evidence, impact=0.0, account_code="", severity=None, base=0.0):
    return {
        "evidence": evidence,
        "impact": round(impact or 0.0),
        "base": round(base or 0.0),
        "account_code": account_code,
        "severity": severity,
    }


def run(data, categories=None, codes=None):
    """Run the selected controls. Returns a list of finding dicts, each with
    ``code`` and ``fiscal_year`` added. Controls whose data is missing are
    reported in ``skipped``."""
    findings, skipped = [], []
    for ctl in sorted(REGISTRY.values(), key=lambda c: c.code):
        if categories and ctl.category not in categories:
            continue
        if codes and ctl.code not in codes:
            continue
        if ctl.needs == ("case",):
            for res in ctl.func(data, None) or []:
                findings.append({**res, "code": ctl.code, "fiscal_year": None})
            continue
        ran = False
        for year in data.years:
            if any(not getattr(data, need).get(year) for need in ctl.needs):
                continue
            ran = True
            for res in ctl.func(data, year) or []:
                findings.append({**res, "code": ctl.code, "fiscal_year": year})
        if not ran:
            skipped.append(ctl.code)
    for res in findings:
        res["severity"] = res.get("severity") or REGISTRY[res["code"]].severity
    return findings, skipped


# --------------------------------------------------------------------- helpers
def fmt(amount):
    """1 234 567 (narrow no-break spaces), for evidence texts."""
    return f"{amount:,.0f}".replace(",", " ")


def starts(code, prefixes):
    return any(code.startswith(p) for p in prefixes)


def closing(tb, prefixes, exclude=()):
    """Net closing balance (debit − credit) of accounts starting with ``prefixes``."""
    return sum(
        r["closing_debit"] - r["closing_credit"]
        for r in tb
        if starts(r["account_code"], prefixes) and not starts(r["account_code"], exclude)
    )


def movement(tb, prefixes, exclude=()):
    """Net movement of the period (debit − credit)."""
    return sum(
        r["period_debit"] - r["period_credit"]
        for r in tb
        if starts(r["account_code"], prefixes) and not starts(r["account_code"], exclude)
    )


def turnover(tb):
    """Chiffre d'affaires: net credit of accounts 70x (sales of goods, products, services)."""
    return -closing(tb, ("70",))


def result_before_tax(tb):
    """Accounting result before income tax: income − expenses, classes 6, 7 and 81-88."""
    return -closing(tb, ("6", "7", "81", "82", "83", "84", "85", "86", "87", "88"))


def gl_by_account(gl):
    totals = {}
    for r in gl:
        debit, credit = totals.get(r["account_code"], (0.0, 0.0))
        totals[r["account_code"]] = (debit + r["debit"], credit + r["credit"])
    return totals


def add_months(date, months):
    month = date.month - 1 + months
    year = date.year + month // 12
    month = month % 12 + 1
    day = min(date.day, calendar.monthrange(year, month)[1])
    return datetime.date(year, month, day)


def top(items, n=10):
    """Evidence helper: first n items and a count of the rest."""
    items = list(items)
    text = "; ".join(items[:n])
    if len(items) > n:
        text += f"; … (+{len(items) - n})"
    return text
