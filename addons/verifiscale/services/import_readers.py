"""Read CSV/XLSX accounting files and turn them into line dictionaries.

Pure Python (no Odoo import) so it can be unit-tested and reused by the
background import. ``openpyxl`` ships with Odoo.

Pipeline: :func:`read_table` → :func:`guess_mapping` → :func:`convert_rows`
→ :func:`compute_totals`.
"""

import csv
import datetime
import io
import re
import unicodedata

# --------------------------------------------------------------------- targets
# Target fields per file kind: (key, required, type). Types: str, num, date.
# Signed "balance"/"amount" columns are split into debit/credit by convert_rows.
FIELDS = {
    "tb": [
        ("account_code", True, "str"),
        ("account_name", False, "str"),
        ("opening_debit", False, "num"),
        ("opening_credit", False, "num"),
        ("opening_balance", False, "num"),
        ("period_debit", False, "num"),
        ("period_credit", False, "num"),
        ("closing_debit", False, "num"),
        ("closing_credit", False, "num"),
        ("closing_balance", False, "num"),
    ],
    "gl": [
        ("date", True, "date"),
        ("journal", False, "str"),
        ("entry_ref", False, "str"),
        ("account_code", True, "str"),
        ("account_name", False, "str"),
        ("label", False, "str"),
        ("partner", False, "str"),
        ("debit", False, "num"),
        ("credit", False, "num"),
        ("amount", False, "num"),
    ],
    "fa": [
        ("asset_code", False, "str"),
        ("name", True, "str"),
        ("account_code", True, "str"),
        ("acquisition_date", False, "date"),
        ("gross_value", True, "num"),
        ("depreciation_rate", False, "num"),
        ("depreciation_year", False, "num"),
        ("accumulated_depreciation", False, "num"),
        ("net_value", False, "num"),
    ],
    # Payroll register (livre de paie): one row per employee and month. Gross
    # salary is the cash gross; taxable salary is the IRPP taxable gross
    # (benefits in kind included); IRPP withheld includes the 10 % CAC.
    "payroll": [
        ("employee_id", False, "str"),
        ("employee_name", False, "str"),
        ("month", True, "month"),
        ("gross_salary", True, "num"),
        ("benefits_in_kind", False, "num"),
        ("taxable_salary", False, "num"),
        ("irpp_withheld", False, "num"),
        ("cnps_employee", False, "num"),
        ("cnps_employer", False, "num"),
        ("cfc_employee", False, "num"),
        ("rav", False, "num"),
    ],
}

# Header synonyms (normalised: lower case, no accents, single spaces).
SYNONYMS = {
    "account_code": [
        "compte",
        "n compte",
        "no compte",
        "numero de compte",
        "num compte",
        "account",
        "account code",
        "code compte",
        "compte general",
        "n de compte",
        "code",
    ],
    "account_name": [
        "intitule",
        "libelle compte",
        "intitule du compte",
        "account name",
        "nom du compte",
        "designation compte",
        "intitule compte",
    ],
    "opening_debit": [
        "solde debut debit",
        "debit ouverture",
        "si debit",
        "solde initial debit",
        "report debit",
        "an debit",
        "opening debit",
        "debit a nouveau",
    ],
    "opening_credit": [
        "solde debut credit",
        "credit ouverture",
        "si credit",
        "solde initial credit",
        "report credit",
        "an credit",
        "opening credit",
        "credit a nouveau",
    ],
    "opening_balance": ["solde initial", "solde ouverture", "opening balance", "a nouveau"],
    "period_debit": [
        "mouvement debit",
        "mouvements debit",
        "debit periode",
        "debit exercice",
        "period debit",
        "total debit",
        "mvt debit",
    ],
    "period_credit": [
        "mouvement credit",
        "mouvements credit",
        "credit periode",
        "credit exercice",
        "period credit",
        "total credit",
        "mvt credit",
    ],
    "closing_debit": [
        "solde debit",
        "solde final debit",
        "solde fin debit",
        "closing debit",
        "sf debit",
        "solde debiteur",
    ],
    "closing_credit": [
        "solde credit",
        "solde final credit",
        "solde fin credit",
        "closing credit",
        "sf credit",
        "solde crediteur",
    ],
    "closing_balance": ["solde", "solde final", "closing balance", "balance", "solde cloture"],
    "date": ["date", "date ecriture", "date piece", "date operation", "entry date"],
    "journal": ["journal", "code journal", "jnl", "jrn"],
    "entry_ref": [
        "piece",
        "n piece",
        "no piece",
        "numero piece",
        "reference",
        "ref",
        "ecriture",
        "n ecriture",
        "entry",
        "move",
    ],
    "label": ["libelle", "libelle ecriture", "description", "label", "designation"],
    "partner": ["tiers", "partenaire", "partner", "compte tiers", "fournisseur client"],
    "debit": ["debit", "montant debit", "debit amount"],
    "credit": ["credit", "montant credit", "credit amount"],
    "amount": ["montant", "amount", "solde ligne"],
    "asset_code": ["code", "code immobilisation", "code immo", "asset code", "n immo", "numero"],
    "name": ["designation", "libelle", "nom", "immobilisation", "asset", "description"],
    "acquisition_date": [
        "date acquisition",
        "date d acquisition",
        "date mise en service",
        "acquisition date",
        "date",
    ],
    "gross_value": [
        "valeur brute",
        "valeur d origine",
        "cout d acquisition",
        "gross value",
        "valeur acquisition",
        "brut",
    ],
    "depreciation_rate": ["taux", "taux amortissement", "taux d amortissement", "rate"],
    "depreciation_year": [
        "dotation",
        "dotation exercice",
        "dotation de l exercice",
        "amortissement exercice",
        "depreciation",
    ],
    "accumulated_depreciation": [
        "amortissements cumules",
        "cumul amortissements",
        "amortissement cumule",
        "accumulated depreciation",
        "amort cumules",
    ],
    "net_value": ["valeur nette", "vnc", "valeur nette comptable", "net value", "net"],
    "employee_id": [
        "matricule",
        "n matricule",
        "no matricule",
        "employee id",
        "id salarie",
        "code salarie",
        "code employe",
    ],
    "employee_name": [
        "nom",
        "nom et prenom",
        "nom et prenoms",
        "nom prenom",
        "nom prenoms",
        "salarie",
        "employe",
        "employee",
        "employee name",
        "agent",
    ],
    "month": ["mois", "periode", "mois de paie", "periode de paie", "month", "period", "date paie"],
    "gross_salary": [
        "salaire brut",
        "brut",
        "brut mensuel",
        "salaire brut mensuel",
        "gross salary",
        "gross",
        "total brut",
    ],
    "benefits_in_kind": ["avantages en nature", "avantage en nature", "aen", "benefits in kind"],
    "taxable_salary": [
        "salaire taxable",
        "salaire brut taxable",
        "brut taxable",
        "salaire imposable",
        "brut imposable",
        "base irpp",
        "taxable salary",
    ],
    "irpp_withheld": ["irpp", "irpp retenu", "irpp cac", "impot sur salaire", "irpp withheld"],
    "cnps_employee": [
        "cnps salarie",
        "cnps salariale",
        "cotisation salariale",
        "cotisation cnps salarie",
        "pvid salarie",
        "cnps employee",
    ],
    "cnps_employer": [
        "cnps patronale",
        "cnps employeur",
        "cotisation patronale",
        "charges patronales cnps",
        "cnps employer",
    ],
    "cfc_employee": ["cfc", "cfc salarie", "credit foncier", "credit foncier salarie"],
    "rav": ["rav", "redevance audiovisuelle", "crtv"],
}


class ReadError(Exception):
    """The file cannot be read as a table."""


# ---------------------------------------------------------------------- utils
def normalise(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return " ".join(text.split())


_NUM_CLEAN = re.compile(r"[\s  ']")


def parse_number(value):
    """Parse 1 234 567,89 / 1,234,567.89 / (1 000) / 1000- into a float; None if empty."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(value)
    if isinstance(value, int | float):
        return float(value)
    text = _NUM_CLEAN.sub("", str(value)).strip()
    if not text or text in {"-", "--"}:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    if text.endswith("-"):
        negative, text = True, text[:-1]
    if text.startswith("-"):
        negative, text = not negative, text[1:]
    if "," in text and "." in text:
        # The last separator is the decimal one.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        head, _, tail = text.rpartition(",")
        text = (
            text.replace(",", "")
            if len(tail) == 3 and head.count(",") >= 1
            else (text.replace(",", "."))
        )
    number = float(text)
    return -number if negative else number


_DATE_FORMATS = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%Y/%m/%d")


def parse_date(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, int | float):
        # Excel serial date
        return datetime.date(1899, 12, 30) + datetime.timedelta(days=int(value))
    text = str(value).strip().split(" ")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(value)


_MONTH_FORMATS = ("%m/%Y", "%Y-%m", "%m-%Y", "%m.%Y", "%Y/%m")


def parse_month(value):
    """First day of the month of a date, or of "01/2024" / "2024-01"."""
    try:
        date = parse_date(value)
    except ValueError:
        text = str(value).strip()
        for fmt in _MONTH_FORMATS:
            try:
                date = datetime.datetime.strptime(text, fmt).date()
                break
            except ValueError:
                continue
        else:
            raise
    return date.replace(day=1) if date else None


def clean_code(value):
    """Account codes: keep digits/letters, drop decimals that Excel adds (401100.0)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return re.sub(r"\s+", "", str(value)).strip()


# --------------------------------------------------------------------- reading
def read_table(content, filename, max_header_scan=20):
    """Return ``(headers, rows)`` from CSV or XLSX bytes. Rows are lists of cells."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        raw_rows = _read_xlsx(content)
    elif name.endswith((".csv", ".txt")):
        raw_rows = _read_csv(content)
    else:
        raise ReadError("Unsupported file type: use CSV or XLSX.")
    raw_rows = [r for r in raw_rows if any(c not in (None, "") for c in r)]
    if not raw_rows:
        raise ReadError("The file is empty.")
    header_index = 0
    for i, row in enumerate(raw_rows[:max_header_scan]):
        texts = [c for c in row if isinstance(c, str) and c.strip() and parse_safe(c) is None]
        if len(texts) >= 2:
            header_index = i
            break
    headers = [str(c).strip() if c is not None else "" for c in raw_rows[header_index]]
    width = len(headers)
    rows = []
    for row in raw_rows[header_index + 1 :]:
        row = list(row[:width]) + [None] * (width - len(row))
        rows.append(row)
    return headers, rows


def parse_safe(text):
    try:
        return parse_number(text)
    except ValueError:
        return None


def _read_csv(content):
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:4096]
    counts = {d: sample.count(d) for d in (";", ",", "\t", "|")}
    delimiter = max(counts, key=counts.get)
    return [list(r) for r in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _read_xlsx(content):
    import openpyxl  # noqa: PLC0415  (only needed for XLSX)

    try:
        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001  openpyxl raises many types
        raise ReadError(f"Cannot open the workbook: {exc}") from exc
    sheet = workbook.worksheets[0]
    rows = [list(r) for r in sheet.iter_rows(values_only=True)]
    workbook.close()
    return rows


# --------------------------------------------------------------------- mapping
def guess_mapping(headers, kind):
    """Return ``{column_index: field_key}`` by matching headers to synonyms."""
    keys = [k for k, _req, _t in FIELDS[kind]]
    normalised = [normalise(h) for h in headers]
    mapping, used = {}, set()
    # Pass 1: exact synonym match; pass 2: header contains a synonym (longest first).
    for exact in (True, False):
        for index, header in enumerate(normalised):
            if index in mapping or not header:
                continue
            candidates = []
            for key in keys:
                if key in used:
                    continue
                for syn in SYNONYMS.get(key, []):
                    if (exact and header == syn) or (
                        not exact and re.search(rf"\b{re.escape(syn)}\b", header)
                    ):
                        candidates.append((len(syn), -keys.index(key), key))
            if candidates:
                key = max(candidates)[2]
                mapping[index] = key
                used.add(key)
    return mapping


def missing_required(mapping, kind):
    mapped = set(mapping.values())
    missing = [k for k, req, _t in FIELDS[kind] if req and k not in mapped]
    if kind == "tb" and not mapped & {"closing_debit", "closing_credit", "closing_balance"}:
        missing.append("closing_debit")
    if kind == "gl" and not mapped & {"debit", "credit", "amount"}:
        missing.append("debit")
    if kind == "payroll" and not mapped & {"employee_id", "employee_name"}:
        missing.append("employee_name")
    return missing


# ----------------------------------------------------------------- conversion
def convert_rows(rows, mapping, kind, max_errors=50):
    """Convert raw rows to dicts. Returns ``(records, errors)``.

    Errors are ``(row_number, message)`` with 1-based row numbers after the header.
    Rows without an account code (sub-totals, blank lines) are skipped silently
    for TB and GL.
    """
    types = {k: t for k, _req, t in FIELDS[kind]}
    records, errors = [], []
    for number, row in enumerate(rows, start=1):
        rec = {}
        try:
            for index, key in mapping.items():
                value = row[index] if index < len(row) else None
                kind_of = types[key]
                if kind_of == "num":
                    rec[key] = parse_number(value) or 0.0
                elif kind_of == "date":
                    rec[key] = parse_date(value)
                elif kind_of == "month":
                    rec[key] = parse_month(value)
                elif key == "account_code":
                    rec[key] = clean_code(value)
                else:
                    rec[key] = str(value).strip() if value is not None else ""
        except ValueError as exc:
            if len(errors) < max_errors:
                errors.append((number, f"invalid value {exc}"))
            continue
        if kind in ("tb", "gl") and not rec.get("account_code"):
            continue
        if kind == "tb" and not rec["account_code"][0].isdigit():
            continue  # "Total classe 1" and similar rows
        if kind == "fa" and not rec.get("name"):
            continue
        if kind == "payroll":
            who = rec.get("employee_name") or rec.get("employee_id") or ""
            if not who or normalise(who).startswith("total"):
                continue  # blank and total rows
            if rec.get("month") is None:
                if len(errors) < max_errors:
                    errors.append((number, "missing month"))
                continue
        _split_signed(rec, kind)
        if kind == "gl" and rec.get("date") is None:
            if len(errors) < max_errors:
                errors.append((number, "missing date"))
            continue
        records.append(rec)
    return records, errors


def _split_signed(rec, kind):
    def split(value):
        return (value, 0.0) if value >= 0 else (0.0, -value)

    if kind == "tb":
        if "opening_balance" in rec:
            rec["opening_debit"], rec["opening_credit"] = split(rec.pop("opening_balance"))
        if "closing_balance" in rec:
            rec["closing_debit"], rec["closing_credit"] = split(rec.pop("closing_balance"))
        for key in (
            "opening_debit",
            "opening_credit",
            "period_debit",
            "period_credit",
            "closing_debit",
            "closing_credit",
        ):
            rec.setdefault(key, 0.0)
    elif kind == "gl":
        if "amount" in rec:
            rec["debit"], rec["credit"] = split(rec.pop("amount"))
        rec.setdefault("debit", 0.0)
        rec.setdefault("credit", 0.0)
    elif kind == "fa":
        for key in ("depreciation_rate", "depreciation_year", "accumulated_depreciation"):
            rec.setdefault(key, 0.0)
        if "net_value" not in rec:
            rec["net_value"] = rec["gross_value"] - rec["accumulated_depreciation"]


def compute_totals(records, kind, tolerance=1.0):
    """Totals and balance check. Tolerance is in XAF (rounding of exports)."""
    if kind == "tb":
        debit = sum(r["closing_debit"] for r in records)
        credit = sum(r["closing_credit"] for r in records)
    elif kind == "gl":
        debit = sum(r["debit"] for r in records)
        credit = sum(r["credit"] for r in records)
    elif kind == "payroll":
        debit = sum(r["gross_salary"] for r in records)
        credit = sum(r.get("irpp_withheld") or 0.0 for r in records)
        return {"count": len(records), "debit": debit, "credit": credit, "balanced": True}
    else:
        debit = sum(r["gross_value"] for r in records)
        credit = sum(r["accumulated_depreciation"] for r in records)
        return {"count": len(records), "debit": debit, "credit": credit, "balanced": True}
    return {
        "count": len(records),
        "debit": debit,
        "credit": credit,
        "balanced": abs(debit - credit) <= tolerance,
    }
