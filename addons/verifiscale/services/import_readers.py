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
        # Expatriate status: a yes/no column, or the employee's nationality.
        ("expatriate", False, "expat"),
    ],
    # Partner sub-ledgers (grand livre auxiliaire): one row per entry, or one
    # row per partner with its balance. A signed "balance" is debit − credit.
    "sub_ledger_ap": [
        ("partner_code", False, "str"),
        ("partner_name", False, "str"),
        ("account_code", False, "str"),
        ("date", False, "date"),
        ("journal", False, "str"),
        ("entry_ref", False, "str"),
        ("label", False, "str"),
        ("due_date", False, "date"),
        ("matching", False, "str"),
        ("debit", False, "num"),
        ("credit", False, "num"),
        ("balance", False, "num"),
    ],
    # Aged balances (balance âgée): one row per partner or per open item. The
    # balance is the amount outstanding as printed (owed to suppliers / by customers).
    "ap_aging": [
        ("partner_code", False, "str"),
        ("partner_name", False, "str"),
        ("account_code", False, "str"),
        ("document_ref", False, "str"),
        ("document_date", False, "date"),
        ("due_date", False, "date"),
        ("balance", False, "num"),
        ("not_due", False, "num"),
        ("due_1_30", False, "num"),
        ("due_31_60", False, "num"),
        ("due_61_90", False, "num"),
        ("due_over_90", False, "num"),
        ("due_older", False, "num"),
    ],
    # Bank statement, as printed by the bank: a credit is money received. A
    # signed "amount" is positive for money received; the running "balance" is
    # positive when funds are available.
    "bank_statement": [
        ("date", True, "date"),
        ("value_date", False, "date"),
        ("entry_ref", False, "str"),
        ("label", False, "str"),
        ("debit", False, "num"),
        ("credit", False, "num"),
        ("amount", False, "num"),
        ("balance", False, "num"),
    ],
    # Physical inventory listing: value as given, else quantity × unit cost.
    "inventory_listing": [
        ("item_code", False, "str"),
        ("item_name", False, "str"),
        ("account_code", False, "str"),
        ("category", False, "str"),
        ("location", False, "str"),
        ("unit", False, "str"),
        ("quantity", False, "num"),
        ("unit_cost", False, "num"),
        ("value", False, "num"),
    ],
}
# FEC and accounting journals are accounting entries: same targets and line
# table as the general ledger, plus the direction (Sens: D/C) of a single
# amount column and the journal name (used to leave out the opening entries).
ENTRY_KINDS = ("gl", "fec", "journal")
FIELDS["fec"] = FIELDS["journal"] = [
    *FIELDS["gl"],
    ("direction", False, "str"),
    ("journal_name", False, "str"),
]
FIELDS["sub_ledger_ar"] = FIELDS["sub_ledger_ap"]
FIELDS["ar_aging"] = FIELDS["ap_aging"]
SUBLEDGER_KINDS = {"sub_ledger_ap": "ap", "sub_ledger_ar": "ar"}
AGING_KINDS = {"ap_aging": "ap", "ar_aging": "ar"}
AGING_BUCKETS = ("not_due", "due_1_30", "due_31_60", "due_61_90", "due_over_90", "due_older")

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
        "comptenum",
        "compte collectif",
        "compte comptable",
    ],
    "account_name": [
        "intitule",
        "libelle compte",
        "intitule du compte",
        "account name",
        "nom du compte",
        "designation compte",
        "intitule compte",
        "comptelib",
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
    "date": [
        "date",
        "date ecriture",
        "date piece",
        "date operation",
        "entry date",
        "ecrituredate",
        "date comptable",
        "accounting date",
        "date d operation",
        "date de l operation",
        "transaction date",
        "posting date",
    ],
    "journal": ["journal", "code journal", "jnl", "jrn", "journalcode", "journal code"],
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
        "ecriturenum",
        "pieceref",
        "n operation",
        "numero operation",
        "reference operation",
        "n cheque",
    ],
    "label": [
        "libelle",
        "libelle ecriture",
        "description",
        "label",
        "designation",
        "ecriturelib",
        "libelle operation",
        "libelle de l operation",
        "nature de l operation",
        "details",
        "narration",
        "memo",
        "communication",
    ],
    "partner": [
        "tiers",
        "partenaire",
        "partner",
        "compte tiers",
        "fournisseur client",
        "compauxlib",
        "compauxnum",
    ],
    "debit": [
        "debit",
        "montant debit",
        "debit amount",
        "debits",
        "retrait",
        "retraits",
        "sortie",
        "sorties",
        "withdrawal",
        "withdrawals",
        "paid out",
        "money out",
    ],
    "credit": [
        "credit",
        "montant credit",
        "credit amount",
        "credits",
        "versement",
        "versements",
        "depot",
        "depots",
        "entree",
        "entrees",
        "deposit",
        "deposits",
        "paid in",
        "money in",
    ],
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
    "expatriate": [
        "expatrie",
        "expatriee",
        "expatries",
        "expat",
        "statut expatrie",
        "personnel expatrie",
        "non national",
        "nationalite",
        "expatriate",
        "expatriate status",
        "nationality",
    ],
    # FEC / journals
    "direction": ["sens", "sens ecriture", "d c", "dc", "debit credit", "direction"],
    "journal_name": [
        "journallib",
        "libelle journal",
        "libelle du journal",
        "intitule journal",
        "intitule du journal",
        "nom journal",
        "nom du journal",
        "journal name",
    ],
    # Partner sub-ledgers and aged balances
    "partner_code": [
        "code tiers",
        "compte tiers",
        "n tiers",
        "no tiers",
        "numero tiers",
        "compte auxiliaire",
        "code auxiliaire",
        "n compte auxiliaire",
        "auxiliaire",
        "code fournisseur",
        "code client",
        "n fournisseur",
        "n client",
        "compauxnum",
        "partner code",
        "partner id",
        "supplier code",
        "customer code",
        "vendor code",
        "code",
    ],
    "partner_name": [
        "tiers",
        "nom",
        "nom tiers",
        "nom du tiers",
        "intitule",
        "intitule tiers",
        "intitule du tiers",
        "libelle tiers",
        "raison sociale",
        "denomination",
        "fournisseur",
        "fournisseurs",
        "nom fournisseur",
        "nom du fournisseur",
        "client",
        "clients",
        "nom client",
        "nom du client",
        "compauxlib",
        "partner",
        "partner name",
        "supplier",
        "supplier name",
        "customer",
        "customer name",
        "vendor",
        "vendor name",
        "name",
    ],
    "due_date": [
        "echeance",
        "date echeance",
        "date d echeance",
        "date de l echeance",
        "date limite",
        "due date",
        "due",
    ],
    "matching": [
        "lettrage",
        "lettre",
        "let",
        "code lettrage",
        "ecriturelet",
        "matching",
        "matching number",
        "reconcile",
    ],
    "balance": [
        "solde",
        "solde net",
        "solde du",
        "solde final",
        "solde fin",
        "solde cloture",
        "solde client",
        "solde fournisseur",
        "solde progressif",
        "solde cumule",
        "balance",
        "net balance",
        "running balance",
        "ending balance",
        "closing balance",
        "total",
        "total du",
        "total general",
        "encours",
        "outstanding",
        "montant du",
        "amount due",
        "reste du",
        "restant du",
        "reste a payer",
        "montant",
        "amount",
    ],
    "document_ref": [
        "facture",
        "n facture",
        "no facture",
        "numero facture",
        "numero de facture",
        "reference facture",
        "piece",
        "n piece",
        "reference",
        "ref",
        "document",
        "n document",
        "invoice",
        "invoice number",
        "invoice no",
    ],
    "document_date": [
        "date",
        "date facture",
        "date de facture",
        "date piece",
        "date document",
        "date comptable",
        "invoice date",
        "document date",
    ],
    # Aged-balance buckets ("> 90" and "+90" are read as "plus 90", see guess_mapping).
    "not_due": [
        "non echu",
        "non echus",
        "non echue",
        "non echues",
        "a echoir",
        "non exigible",
        "not due",
        "current",
        "courant",
        "at date",
    ],
    "due_1_30": [
        "0 30",
        "1 30",
        "0 30 jours",
        "1 30 jours",
        "0 30 j",
        "1 30 j",
        "0 a 30 jours",
        "1 a 30 jours",
        "0 30 days",
        "1 30 days",
        "moins de 30 jours",
        "30 jours",
        "30 days",
    ],
    "due_31_60": [
        "31 60",
        "30 60",
        "31 60 jours",
        "30 60 jours",
        "31 60 j",
        "31 a 60 jours",
        "30 a 60 jours",
        "31 60 days",
        "60 jours",
        "60 days",
    ],
    "due_61_90": [
        "61 90",
        "60 90",
        "61 90 jours",
        "60 90 jours",
        "61 90 j",
        "61 a 90 jours",
        "60 a 90 jours",
        "61 90 days",
    ],
    "due_over_90": [
        "plus 90",
        "plus 90 jours",
        "plus 90 j",
        "plus 90 days",
        "plus de 90",
        "plus de 90 jours",
        "90 plus",
        "90 jours et plus",
        "over 90",
        "over 90 days",
        "more than 90 days",
        "superieur a 90 jours",
        "au dela de 90 jours",
        "90 jours",
        "90 days",
        "91 120",
        "91 120 jours",
        "91 a 120 jours",
        "91 180",
        "91 180 jours",
        "91 a 180 jours",
        "91 et plus",
    ],
    "due_older": [
        "older",
        "plus ancien",
        "plus anciens",
        "anterieur",
        "plus 120",
        "plus 120 jours",
        "plus de 120 jours",
        "120 plus",
        "over 120",
        "over 120 days",
        "121 180",
        "121 a 180 jours",
        "plus 180",
        "plus 180 jours",
        "plus de 180 jours",
        "over 180",
        "over 180 days",
        "181 360",
        "181 365",
        "plus 360",
        "plus 365",
        "plus de 360 jours",
        "plus de 365 jours",
        "plus d un an",
        "plus 1 an",
        "plus de 1 an",
        "over 360",
        "over 365",
        "over 1 year",
        "more than 1 year",
    ],
    # Bank statements
    "value_date": ["date valeur", "date de valeur", "date val", "valeur", "value date"],
    # Inventory listings
    "item_code": [
        "code",
        "reference",
        "ref",
        "code article",
        "reference article",
        "ref article",
        "n article",
        "code produit",
        "reference produit",
        "sku",
        "item code",
        "product code",
        "internal reference",
    ],
    "item_name": [
        "designation",
        "designation article",
        "libelle",
        "libelle article",
        "article",
        "produit",
        "nom",
        "nom article",
        "nom du produit",
        "intitule",
        "description",
        "name",
        "product",
        "item",
    ],
    "category": ["categorie", "famille", "famille article", "nature", "groupe", "category"],
    "location": ["emplacement", "magasin", "depot", "entrepot", "site", "location", "warehouse"],
    "unit": ["unite", "unite de mesure", "udm", "unit", "uom"],
    "quantity": [
        "quantite",
        "qte",
        "qty",
        "quantity",
        "quantity on hand",
        "qty on hand",
        "stock on hand",
        "on hand",
        "qte en stock",
        "quantite en stock",
        "quantite stock",
        "qte inventaire",
        "quantite inventaire",
        "quantite inventoriee",
        "qte actuelle",
        "quantite physique",
        "stock physique",
        "stock",
    ],
    "unit_cost": [
        "cout unitaire",
        "prix unitaire",
        "pu",
        "pu ht",
        "pump",
        "cump",
        "cmup",
        "prix de revient",
        "prix revient",
        "prix d achat",
        "prix achat",
        "valeur unitaire",
        "cout",
        "prix",
        "cost",
        "unit cost",
        "unit price",
        "unit value",
    ],
    "value": [
        "valeur",
        "valeur stock",
        "valeur du stock",
        "valeur totale",
        "valeur total",
        "valeur inventaire",
        "montant",
        "montant stock",
        "total",
        "value",
        "stock value",
        "inventory value",
        "total value",
        "stock amount",
        "amount",
    ],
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
_COMPACT_DATE = re.compile(r"(19|20)\d{6}")  # FEC dates: YYYYMMDD


def parse_date(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, int | float):
        if 19000101 <= value <= 20991231:  # FEC date (YYYYMMDD) read as a number
            return parse_date(str(int(value)))
        # Excel serial date
        return datetime.date(1899, 12, 30) + datetime.timedelta(days=int(value))
    text = str(value).strip().split(" ")[0]
    if _COMPACT_DATE.fullmatch(text):
        return datetime.datetime.strptime(text, "%Y%m%d").date()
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


# Values of the payroll "expatriate" column that mean a national employee: a
# plain no, or the Cameroonian nationality when the column holds nationalities.
_NOT_EXPATRIATE = frozenset(
    (
        *("", "non", "no", "n", "0", "false", "faux", "f", "na", "n a", "nc", "neant", "none"),
        *("national", "nationale", "nationaux", "local", "locale"),
        *("camerounais", "camerounaise", "cameroun", "cameroon", "cameroonian", "cmr", "cm"),
    )
)


def parse_expatriate(value):
    """True for an expatriate employee: a yes/no flag (oui, yes, x, 1,
    expatrié) or a nationality other than Cameroonian. Empty is False."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return bool(value)
    if normalise(value) in _NOT_EXPATRIATE:
        return False
    number = parse_safe(str(value))
    return bool(number) if number is not None else True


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
    if kind in AGING_KINDS:
        # Bucket headers: "> 90", "+90" and "90+" would all lose their sign.
        headers = [_PLUS_BEFORE.sub("plus ", _PLUS_AFTER.sub(" plus", str(h))) for h in headers]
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
    if "compauxlib" in normalised and "partner" in keys:
        # FEC: the partner name (CompAuxLib) rather than its code (CompAuxNum).
        mapping = {i: k for i, k in mapping.items() if k != "partner"}
        mapping[normalised.index("compauxlib")] = "partner"
    return mapping


_PLUS_BEFORE = re.compile(r"(?:>=?|≥|\+)\s*(?=\d)")
_PLUS_AFTER = re.compile(r"(?<=\d)\s*\+")


def missing_required(mapping, kind):
    mapped = set(mapping.values())
    missing = [k for k, req, _t in FIELDS[kind] if req and k not in mapped]
    if kind == "tb" and not mapped & {"closing_debit", "closing_credit", "closing_balance"}:
        missing.append("closing_debit")
    if kind in (*ENTRY_KINDS, "bank_statement") and not mapped & {"debit", "credit", "amount"}:
        missing.append("debit")
    if kind in SUBLEDGER_KINDS or kind in AGING_KINDS:
        if not mapped & {"partner_code", "partner_name", "account_code"}:
            missing.append("partner_name")
        amounts = {"balance", *AGING_BUCKETS} if kind in AGING_KINDS else {"debit", "credit"}
        if not mapped & {"balance", *amounts}:
            missing.append("balance")
    if kind == "inventory_listing":
        if not mapped & {"item_code", "item_name"}:
            missing.append("item_name")
        if "value" not in mapped and not {"quantity", "unit_cost"} <= mapped:
            missing.append("value")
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
    state = {}
    row_function = _ROW_FUNCTIONS.get(kind)
    for number, row in enumerate(rows, start=1):
        if kind == "bank_statement":
            balance_row = _bank_balance_row(row, mapping, state)
            if balance_row is not None:
                if balance_row:
                    records.append(balance_row)
                continue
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
                elif kind_of == "expat":
                    rec[key] = parse_expatriate(value)
                elif key == "account_code":
                    rec[key] = clean_code(value)
                elif key in ("partner_code", "item_code", "document_ref"):
                    rec[key] = _code(value)
                else:
                    rec[key] = str(value).strip() if value is not None else ""
        except ValueError as exc:
            if len(errors) < max_errors:
                errors.append((number, f"invalid value {exc}"))
            continue
        if kind in ("tb", *ENTRY_KINDS) and not rec.get("account_code"):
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
        if row_function:
            verdict = row_function(rec, row, mapping, state, kind)
            if verdict is not True:
                if verdict and len(errors) < max_errors:
                    errors.append((number, verdict))
                continue
        _split_signed(rec, kind)
        if kind in ENTRY_KINDS and rec.get("date") is None:
            if len(errors) < max_errors:
                errors.append((number, "missing date"))
            continue
        records.append(rec)
    if kind in _FINISH_FUNCTIONS:
        records = _FINISH_FUNCTIONS[kind](records, state)
    return records, errors


# ------------------------------------------------- rows of the other file kinds
# FEC, journals, sub-ledgers, aged balances, bank statements and inventory
# listings. A row function returns True to keep the row, None to leave it out
# (totals, blank and header rows) or an error message.
# "Total", "Total général", "Total 401100", "Sous-total"… but not a partner or
# a label such as "TOTAL ENERGIES" (the oil company).
_TOTAL_ROW = re.compile(
    r"(total|totaux)( \d+)*$"
    r"|totaux\b"
    r"|(sous|sub|grand) ?total\b"
    r"|total (general|generaux|des|du|de|d|a|au|en|fournisseurs?|clients?|tiers|comptes?"
    r"|classe|periode|mois|mouvements?|journal|balance|stocks?|page|folio|report)\b"
    r"|cumul\b"
    r"|(summary|aged payables?|aged receivables?|balance agee)$"
)
# Opening entries (à-nouveaux) of a FEC or of journals are left out: ledger lines
# are the movements of the year, opening balances come from the trial balance.
_OPENING_JOURNALS = {"an", "ano", "anv", "anx", "ran", "rano", "anouv", "anouveau", "anouveaux"}
_OPENING_LABELS = (
    "a nouveau",
    "a nouveaux",
    "solde initial",
    "solde d ouverture",
    "solde ouverture",
    "opening balance",
    "initial balance",
)
_CLOSING_LABELS = ("solde final", "solde cloture", "solde de cloture", "ending balance")
_BANK_OPENING = (
    "solde initial",
    "ancien solde",
    "solde precedent",
    "solde anterieur",
    "solde d ouverture",
    "solde ouverture",
    "solde de depart",
    "solde debut",
    "solde de debut",
    "solde reporte",
    "report solde",
    "report a nouveau",
    "report du",
    "opening balance",
    "previous balance",
    "balance brought forward",
    "brought forward",
)
_BANK_CLOSING = (
    "solde de cloture",
    "solde cloture",
    "solde final",
    "nouveau solde",
    "solde fin",
    "solde de fin",
    "solde en fin",
    "new balance",
    "closing balance",
    "ending balance",
    "balance carried forward",
    "carried forward",
)
# Opening when printed before the movements, closing after them.
_BANK_BALANCE = ("solde au", "solde crediteur", "solde debiteur", "balance at", "balance as")
_TEXT_DATE = re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b")


def _is_total(*texts):
    return any(_TOTAL_ROW.match(normalise(text)) for text in texts)


def _code(value):
    """Partner, item and document codes: no decimals added by Excel (4011.0)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _lead_cells(row):
    """The first two cells of a row, where exports print "Total"."""
    return [c for c in row[:2] if isinstance(c, str)]


def _cell(row, mapping, key):
    """Raw cell mapped to ``key`` (None when not mapped or empty)."""
    for index, mapped in mapping.items():
        if mapped == key and index < len(row) and row[index] not in (None, ""):
            return row[index]
    return None


def _split(value):
    return (value, 0.0) if value >= 0 else (0.0, -value)


def _entry_row(rec, row, _mapping, _state, _kind):
    """FEC and journals: opening entries and total rows are left out; a single
    amount column with a direction (Sens) becomes a signed amount."""
    label = normalise(rec.get("label"))
    journal = normalise(rec.get("journal")).replace(" ", "")
    journal_name = normalise(rec.pop("journal_name", ""))
    direction = str(rec.pop("direction", "") or "").strip().lower()
    if (
        journal in _OPENING_JOURNALS
        or "nouveau" in journal_name
        or "ouverture" in journal_name
        or label.startswith(_OPENING_LABELS)
    ):
        return None
    if label.startswith(_CLOSING_LABELS) or _is_total(*(c for c in row if isinstance(c, str))):
        return None
    if direction and "amount" in rec and direction.startswith(("c", "-")):
        rec["amount"] = -rec["amount"]
    return True


def _fill_partner(rec, state, detail):
    """Grouped exports print the partner once, on a row above its lines: the
    lines inherit it, and that row is dropped when it only carries totals."""
    if _has_partner(rec):
        state["head"] = rec
        return
    head = state.get("head")
    if head is None or not detail:
        return
    for key in ("partner_code", "partner_name", "account_code"):
        rec[key] = head.get(key) or ""
    if not head.get("_detail"):
        head["_drop"] = True


def _subledger_row(rec, row, _mapping, state, kind):
    if _is_total(rec.get("partner_code"), rec.get("partner_name"), rec.get("label")) or _is_total(
        *_lead_cells(row)
    ):
        return None
    label = normalise(rec.get("label"))
    if label.startswith(_CLOSING_LABELS):
        return None
    rec["_detail"] = bool(rec.get("date") or rec.get("entry_ref"))
    amounts = any(rec.get(k) for k in ("debit", "credit", "balance"))
    _fill_partner(rec, state, rec["_detail"] and amounts)
    if not amounts or not _has_partner(rec):
        return None
    if "balance" in rec:
        balance = rec.pop("balance")
        if not (rec.get("debit") or rec.get("credit")):
            rec["debit"], rec["credit"] = _split(balance)
            rec["_signed"] = True
    rec.setdefault("debit", 0.0)
    rec.setdefault("credit", 0.0)
    journal = normalise(rec.get("journal")).replace(" ", "")
    opening = journal in _OPENING_JOURNALS or label.startswith((*_OPENING_LABELS, "report"))
    rec["line_type"] = "opening" if opening else "entry"
    rec["side"] = SUBLEDGER_KINDS[kind]
    return True


def _aging_row(rec, row, _mapping, state, kind):
    if _is_total(rec.get("partner_code"), rec.get("partner_name")) or _is_total(*_lead_cells(row)):
        return None
    rec["_detail"] = bool(
        rec.get("document_ref") or rec.get("document_date") or rec.get("due_date")
    )
    if not rec.get("balance"):
        rec["balance"] = sum(rec.get(k) or 0.0 for k in AGING_BUCKETS)
    amounts = bool(rec["balance"])
    _fill_partner(rec, state, rec["_detail"] and amounts)
    if not amounts or not _has_partner(rec):
        return None
    for key in AGING_BUCKETS:
        rec.setdefault(key, 0.0)
    rec["side"] = AGING_KINDS[kind]
    return True


def _has_partner(rec):
    """Rows with amounts but no partner are unlabelled totals."""
    return bool(rec.get("partner_code") or rec.get("partner_name") or rec.get("account_code"))


def _partner_finish(records, _state):
    """Drop the total rows of grouped exports and settle the sign convention:
    amounts owed to suppliers or by customers are positive in an aged balance,
    and a sub-ledger read from one signed balance column (debit − credit by
    default) is turned over when that makes the whole ledger the wrong way."""
    kept = [r for r in records if not r.get("_drop")]
    signed = []
    for rec in kept:
        rec.pop("_detail", None)
        rec.pop("_drop", None)
        signed.append(rec.pop("_signed", False))
    if not kept:
        return kept
    if "balance" in kept[0]:
        if sum(r["balance"] for r in kept) < 0:
            for rec in kept:
                for key in ("balance", *AGING_BUCKETS):
                    rec[key] = 0.0 - rec[key]
    elif all(signed):
        normal = -1 if kept[0]["side"] == "ap" else 1
        if normal * sum(r["debit"] - r["credit"] for r in kept) < 0:
            for rec in kept:
                rec["debit"], rec["credit"] = rec["credit"], rec["debit"]
    return kept


def _inventory_row(rec, row, _mapping, _state, _kind):
    """Value as given, else quantity × unit cost."""
    if _is_total(rec.get("item_code"), rec.get("item_name")) or _is_total(*_lead_cells(row)):
        return None
    if not (rec.get("item_code") or rec.get("item_name")):
        return None  # blank rows, family headers and sub-totals
    rec.setdefault("quantity", 0.0)
    rec.setdefault("unit_cost", 0.0)
    if not rec.get("value"):
        rec["value"] = rec["quantity"] * rec["unit_cost"]
    return True


def _bank_balance_row(row, mapping, state):
    """Opening and closing balance rows of a bank statement, and total rows.

    Returns None for an ordinary row, False for a row to leave out, else the
    record of the balance row. The amount is the balance column, else the
    credit less the debit column, else the last number of the row."""
    texts = [normalise(c) for c in row if isinstance(c, str) and c.strip()]
    if _is_total(*texts):
        return False
    date, bad_date = None, False
    try:
        date = parse_date(_cell(row, mapping, "date"))
    except ValueError:
        bad_date = True
    line_type = None
    for text in texts:
        if text.startswith(_BANK_OPENING) or text == "report":
            line_type = "opening"
        elif text.startswith(_BANK_CLOSING):
            line_type = "closing"
        elif text.startswith(_BANK_BALANCE) or (date is None and text.startswith("solde")):
            before = not state.get("moves") and not state.get("opening")
            line_type = "opening" if before else "closing"
        if line_type:
            break
    if line_type is None:
        if bad_date and not any(
            parse_safe(_cell(row, mapping, k)) for k in ("debit", "credit", "amount")
        ):
            return False  # page headers and other text rows
        return None
    balance = parse_safe(_cell(row, mapping, "balance"))
    if balance is None:
        debit = parse_safe(_cell(row, mapping, "debit"))
        credit = parse_safe(_cell(row, mapping, "credit"))
        amount = parse_safe(_cell(row, mapping, "amount"))
        if debit is not None or credit is not None:
            balance = (credit or 0.0) - (debit or 0.0)
        elif amount is not None:
            balance = amount
        else:
            numbers = [
                parse_safe(c)
                for i, c in enumerate(row)
                if i not in mapping and not isinstance(c, bool) and c not in (None, "")
            ]
            numbers = [n for n in numbers if n]
            if not numbers:
                return False
            balance = numbers[-1]
    if date is None:
        for cell in row:
            found = _TEXT_DATE.search(cell) if isinstance(cell, str) else None
            if found:
                try:
                    date = parse_date(found.group(0))
                except ValueError:
                    continue
                break
    label = next((str(c).strip() for c in row if isinstance(c, str) and c.strip()), "")
    state[line_type] = True
    return _bank_balance(line_type, date, label, balance)


def _bank_balance(line_type, date, label, balance):
    return {
        "date": date,
        "value_date": None,
        "entry_ref": "",
        "label": label,
        "debit": 0.0,
        "credit": 0.0,
        "balance": balance,
        "line_type": line_type,
    }


def _bank_row(rec, row, mapping, state, _kind):
    if "amount" in rec:
        amount = rec.pop("amount")
        if not (rec.get("debit") or rec.get("credit")):
            rec["credit"], rec["debit"] = _split(amount)
    rec.setdefault("debit", 0.0)
    rec.setdefault("credit", 0.0)
    if rec.get("date") is None:
        return "missing date" if rec["debit"] or rec["credit"] else None
    if not (rec["debit"] or rec["credit"]):
        return None
    rec["balance"] = parse_safe(_cell(row, mapping, "balance"))
    rec["line_type"] = "movement"
    state["moves"] = True
    return True


def _bank_finish(records, _state):
    """Date the balance rows printed without a date and, when the statement
    has a running balance but no balance rows, derive them from it."""
    moves = [r for r in records if r["line_type"] == "movement"]
    if moves and moves[0]["date"] > moves[-1]["date"]:
        moves.reverse()  # statement printed latest first
    for rec in records:
        if rec["date"] is None and moves and rec["line_type"] != "movement":
            rec["date"] = moves[0]["date"] if rec["line_type"] == "opening" else moves[-1]["date"]
    types = {r["line_type"] for r in records}
    if moves and "opening" not in types and moves[0]["balance"] is not None:
        first = moves[0]
        opening = first["balance"] - first["credit"] + first["debit"]
        records.insert(
            0, _bank_balance("opening", first["date"], "Opening balance (computed)", opening)
        )
    if moves and "closing" not in types and moves[-1]["balance"] is not None:
        last = moves[-1]
        records.append(
            _bank_balance("closing", last["date"], "Closing balance (computed)", last["balance"])
        )
    return records


_ROW_FUNCTIONS = {
    "fec": _entry_row,
    "journal": _entry_row,
    "sub_ledger_ap": _subledger_row,
    "sub_ledger_ar": _subledger_row,
    "ap_aging": _aging_row,
    "ar_aging": _aging_row,
    "bank_statement": _bank_row,
    "inventory_listing": _inventory_row,
}
_FINISH_FUNCTIONS = {
    "sub_ledger_ap": _partner_finish,
    "sub_ledger_ar": _partner_finish,
    "ap_aging": _partner_finish,
    "ar_aging": _partner_finish,
    "bank_statement": _bank_finish,
}
# Totals shown on the dataset for the kinds without a debit = credit check.
_TOTALS = {
    "sub_ledger_ap": ("debit", "credit"),
    "sub_ledger_ar": ("debit", "credit"),
    "ap_aging": ("balance", "due_over_90", "due_older"),
    "ar_aging": ("balance", "due_over_90", "due_older"),
    "bank_statement": ("debit", "credit"),
    "inventory_listing": ("value",),
}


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
    elif kind in ENTRY_KINDS:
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
    elif kind in ENTRY_KINDS:
        debit = sum(r["debit"] for r in records)
        credit = sum(r["credit"] for r in records)
    elif kind in _TOTALS:
        first, *others = _TOTALS[kind]
        debit = sum(r.get(first) or 0.0 for r in records)
        credit = sum((r.get(key) or 0.0 for r in records for key in others), 0.0)
        return {"count": len(records), "debit": debit, "credit": credit, "balanced": True}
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
