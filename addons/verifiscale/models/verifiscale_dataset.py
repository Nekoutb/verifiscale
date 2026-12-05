import base64
import json
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import import_readers

_logger = logging.getLogger(__name__)

# The 26 file kinds of the current VerifiScale app (its DatasetKind). The
# tabular ones go through the mapping pipeline and get line tables: TB, GL, FEC
# and journals (ledger lines, as the GL), fixed-asset and payroll registers,
# partner sub-ledgers, aged balances, bank statements and inventory listings.
# The others are stored as documents.
LINE_KINDS = (
    "tb",
    "gl",
    "fa",
    "payroll",
    "fec",
    "journal",
    "sub_ledger_ap",
    "sub_ledger_ar",
    "ap_aging",
    "ar_aging",
    "bank_statement",
    "inventory_listing",
)
# Kinds supplied in several files for one year (a file per journal, a statement
# per month or per bank account): a re-import replaces the file of the same
# name only. For the other kinds the latest file of the year replaces the others.
MULTI_FILE_KINDS = ("journal", "bank_statement")
DATASET_KINDS = [
    ("tb", "Trial balance"),
    ("gl", "General ledger"),
    ("fa", "Fixed-asset register"),
    ("fec", "FEC (accounting entries file)"),
    ("journal", "Accounting journals"),
    ("sub_ledger_ap", "Supplier sub-ledger"),
    ("sub_ledger_ar", "Customer sub-ledger"),
    ("ap_aging", "Aged payables"),
    ("ar_aging", "Aged receivables"),
    ("bank_statement", "Bank statement"),
    ("inventory_listing", "Physical inventory listing"),
    ("financial_statements", "Financial statements"),
    ("annual_return", "DSF (annual statistical and tax return)"),
    ("monthly_return", "Monthly return"),
    ("payment_proof", "Payment proof"),
    ("invoice", "Supplier invoice"),
    ("contract", "Contract"),
    ("payroll", "Payroll"),
    ("dipe", "DIPE (payroll return)"),
    ("patente_avis", "Business licence (patente) notice"),
    ("foncier_avis", "Property tax notice"),
    ("avis_verification", "Audit notice (LPF)"),
    ("debut_intervention_pv", "Fieldwork start report"),
    ("fin_intervention_pv", "Fieldwork end report"),
    ("notification_redressement", "Reassessment notice"),
    ("reponse_contribuable", "Taxpayer reply"),
]
# Kinds of the provisional list used before 19.0.1.1.0 (see migrations/).
# Supporting documents without an equivalent become contracts.
LEGACY_KINDS = {
    "dsf": "annual_return",
    "fs": "financial_statements",
    "bank": "bank_statement",
    "cnps": "monthly_return",
    "sales": "journal",
    "purchases": "journal",
    "inventory": "inventory_listing",
    "donations": "invoice",
    "tax_notices": "patente_avis",
}
LINE_MODELS = {
    "tb": "verifiscale.tb.line",
    "gl": "verifiscale.gl.line",
    "fa": "verifiscale.fa.line",
    "payroll": "verifiscale.payroll.line",
    "fec": "verifiscale.gl.line",
    "journal": "verifiscale.gl.line",
    "sub_ledger_ap": "verifiscale.subledger.line",
    "sub_ledger_ar": "verifiscale.subledger.line",
    "ap_aging": "verifiscale.aging.line",
    "ar_aging": "verifiscale.aging.line",
    "bank_statement": "verifiscale.bank.line",
    "inventory_listing": "verifiscale.inventory.line",
}

# Files above this number of rows are imported in the background.
SYNC_ROW_LIMIT = 50000
INSERT_CHUNK = 2000


class VerifiscaleDataset(models.Model):
    _name = "verifiscale.dataset"
    _description = "Imported Dataset"
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="case_id.company_id", store=True, index=True)
    taxpayer_id = fields.Many2one(related="case_id.taxpayer_id", store=True)
    kind = fields.Selection(DATASET_KINDS, required=True, index=True)
    fiscal_year = fields.Integer(aggregator=False, required=True)
    source = fields.Selection(
        [("upload", "File upload"), ("odoo_gl", "Odoo General Ledger")],
        default="upload",
        required=True,
    )
    file = fields.Binary(attachment=True)
    filename = fields.Char()
    account_code = fields.Char(
        "Ledger Account",
        help="Bank statements: the bank account of the books (52x) the statement belongs to.",
    )
    mapping = fields.Text(help="Column index → field, as JSON.")
    state = fields.Selection(
        [
            ("queued", "Queued"),
            ("done", "Imported"),
            ("failed", "Failed"),
            ("replaced", "Replaced"),
        ],
        default="done",
        required=True,
        index=True,
    )
    line_count = fields.Integer("Rows", readonly=True)
    total_debit = fields.Float(readonly=True, digits=(16, 0))
    total_credit = fields.Float(readonly=True, digits=(16, 0))
    difference = fields.Float(compute="_compute_difference", digits=(16, 0))
    balanced = fields.Boolean(readonly=True)
    balance_ack = fields.Boolean("Imbalance Acknowledged", readonly=True)
    error_message = fields.Text(readonly=True)
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app
    has_lines = fields.Boolean(compute="_compute_has_lines")
    tb_line_ids = fields.One2many("verifiscale.tb.line", "dataset_id")
    gl_line_ids = fields.One2many("verifiscale.gl.line", "dataset_id")
    fa_line_ids = fields.One2many("verifiscale.fa.line", "dataset_id")
    payroll_line_ids = fields.One2many("verifiscale.payroll.line", "dataset_id")
    subledger_line_ids = fields.One2many("verifiscale.subledger.line", "dataset_id")
    aging_line_ids = fields.One2many("verifiscale.aging.line", "dataset_id")
    bank_line_ids = fields.One2many("verifiscale.bank.line", "dataset_id")
    inventory_line_ids = fields.One2many("verifiscale.inventory.line", "dataset_id")

    @api.depends("kind", "fiscal_year", "filename", "case_id.name")
    def _compute_name(self):
        labels = dict(DATASET_KINDS)
        for ds in self:
            ds.name = f"{labels.get(ds.kind, '')} {ds.fiscal_year or ''} - {ds.case_id.name or ''}"

    @api.depends("total_debit", "total_credit")
    def _compute_difference(self):
        for ds in self:
            ds.difference = ds.total_debit - ds.total_credit

    @api.depends("kind")
    def _compute_has_lines(self):
        for ds in self:
            ds.has_lines = ds.kind in LINE_KINDS

    # ------------------------------------------------------------------ import
    def _get_mapping(self):
        return {int(k): v for k, v in json.loads(self.mapping or "{}").items()}

    def _process(self):
        """Parse the stored file with the stored mapping and (re)load the lines."""
        self.ensure_one()
        content = base64.b64decode(self.file or b"")
        headers, rows = import_readers.read_table(content, self.filename)
        records, errors = import_readers.convert_rows(rows, self._get_mapping(), self.kind)
        if errors:
            raise UserError(_format_errors(self.env, errors))
        self._load_records(records)

    def _load_records(self, records):
        """Replace this dataset's lines with ``records`` and update totals."""
        self.ensure_one()
        totals = import_readers.compute_totals(records, self.kind)
        if self.kind == "bank_statement":
            for record in records:
                record["account_code"] = self.account_code or ""
        self._delete_lines()
        self._insert_lines(records)
        self.write(
            {
                "line_count": totals["count"],
                "total_debit": totals["debit"],
                "total_credit": totals["credit"],
                "balanced": totals["balanced"],
                "state": "done",
                "error_message": False,
            }
        )
        self._replace_previous()

    def _replace_previous(self):
        """A re-import of the same kind and year replaces the older datasets
        (the one of the same file name for kinds supplied in several files)."""
        domain = [
            ("case_id", "=", self.case_id.id),
            ("kind", "=", self.kind),
            ("fiscal_year", "=", self.fiscal_year),
            ("state", "=", "done"),
            ("id", "!=", self.id),
        ]
        if self.kind in MULTI_FILE_KINDS:
            domain.append(("filename", "=", self.filename))
        older = self.search(domain)
        if older:
            older._delete_lines()
            older.write({"state": "replaced", "line_count": 0})

    def _delete_lines(self):
        for kind, model in LINE_MODELS.items():
            ids = self.filtered(lambda d, k=kind: d.kind == k).ids
            if ids:
                table = self.env[model]._table
                self.env.cr.execute(f"DELETE FROM {table} WHERE dataset_id = ANY(%s)", [ids])  # noqa: S608
                self.env[model].invalidate_model()

    def _insert_lines(self, records):
        """Bulk SQL insert (a 500k-line ledger is too heavy for the ORM)."""
        if not records or self.kind not in LINE_MODELS:
            return
        Line = self.env[LINE_MODELS[self.kind]]
        columns = Line._import_columns()
        fixed = (self.id, self.case_id.id, self.company_id.id)
        sql_cols = ", ".join(["dataset_id", "case_id", "company_id", *columns])
        for start in range(0, len(records), INSERT_CHUNK):
            chunk = records[start : start + INSERT_CHUNK]
            values = [fixed + tuple(rec.get(c) for c in columns) for rec in chunk]
            placeholders = ", ".join(["%s"] * len(values))
            self.env.cr.execute(
                f"INSERT INTO {Line._table} ({sql_cols}) VALUES {placeholders}",  # noqa: S608
                values,
            )
        Line.invalidate_model()

    @api.model
    def _cron_process_queued(self):
        queued = self.search([("state", "=", "queued")], order="id")
        in_cron = bool(self.env.context.get("cron_id"))
        if in_cron:
            self.env["ir.cron"]._commit_progress(remaining=len(queued))
        for dataset in queued:
            try:
                dataset._process()
                self.env["verifiscale.audit.log"]._record(
                    "import", dataset, f"{dataset.line_count} rows (background)"
                )
            except Exception as exc:  # noqa: BLE001  keep processing the queue
                _logger.exception("VeriFiscale import of dataset %s failed", dataset.id)
                if in_cron:
                    self.env.cr.rollback()
                dataset.write({"state": "failed", "error_message": str(exc)})
            if in_cron and not self.env["ir.cron"]._commit_progress(1):
                break

    # ----------------------------------------------------------------- actions
    def action_view_lines(self):
        self.ensure_one()
        if self.kind not in LINE_MODELS:
            return False
        return {
            "type": "ir.actions.act_window",
            "name": self.name,
            "res_model": LINE_MODELS[self.kind],
            "view_mode": "list,pivot",
            "domain": [("dataset_id", "=", self.id)],
            "context": {"create": False},
        }

    def unlink(self):
        self.env["verifiscale.audit.log"]._record("delete", self)
        return super().unlink()


def _format_errors(env, errors):
    lines = [env._("Row %(row)s: %(error)s", row=row, error=msg) for row, msg in errors[:10]]
    return env._("The file has invalid rows:") + "\n" + "\n".join(lines)


class VerifiscaleLineMixin(models.AbstractModel):
    _name = "verifiscale.line.mixin"
    _description = "Imported line (lean, bulk-inserted)"
    _log_access = False

    dataset_id = fields.Many2one(
        "verifiscale.dataset", required=True, index=True, ondelete="cascade", readonly=True
    )
    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", readonly=True
    )
    company_id = fields.Many2one("res.company", required=True, index=True, readonly=True)
    account_code = fields.Char(readonly=True)

    @api.model
    def _import_columns(self):
        """Columns filled by the bulk insert, in the reader's key names."""
        raise NotImplementedError


class VerifiscaleTbLine(models.Model):
    _name = "verifiscale.tb.line"
    _inherit = ["verifiscale.line.mixin"]
    _description = "Trial Balance Line"
    _order = "account_code"
    _dataset_account_idx = models.Index("(dataset_id, account_code)")

    account_name = fields.Char(readonly=True)
    opening_debit = fields.Float(readonly=True, digits=(16, 0))
    opening_credit = fields.Float(readonly=True, digits=(16, 0))
    period_debit = fields.Float(readonly=True, digits=(16, 0))
    period_credit = fields.Float(readonly=True, digits=(16, 0))
    closing_debit = fields.Float(readonly=True, digits=(16, 0))
    closing_credit = fields.Float(readonly=True, digits=(16, 0))
    closing_balance = fields.Float(compute="_compute_balance", digits=(16, 0))

    @api.depends("closing_debit", "closing_credit")
    def _compute_balance(self):
        for line in self:
            line.closing_balance = line.closing_debit - line.closing_credit

    @api.model
    def _import_columns(self):
        return [
            "account_code",
            "account_name",
            "opening_debit",
            "opening_credit",
            "period_debit",
            "period_credit",
            "closing_debit",
            "closing_credit",
        ]


class VerifiscaleGlLine(models.Model):
    _name = "verifiscale.gl.line"
    _inherit = ["verifiscale.line.mixin"]
    _description = "General Ledger Line"
    _order = "date, id"
    _dataset_account_idx = models.Index("(dataset_id, account_code)")

    date = fields.Date(readonly=True, index=True)
    journal = fields.Char(readonly=True)
    entry_ref = fields.Char("Entry", readonly=True)
    account_name = fields.Char(readonly=True)
    label = fields.Char(readonly=True)
    partner = fields.Char(readonly=True)
    debit = fields.Float(readonly=True, digits=(16, 0))
    credit = fields.Float(readonly=True, digits=(16, 0))

    @api.model
    def _import_columns(self):
        return [
            "date",
            "journal",
            "entry_ref",
            "account_code",
            "account_name",
            "label",
            "partner",
            "debit",
            "credit",
        ]


class VerifiscaleFaLine(models.Model):
    _name = "verifiscale.fa.line"
    _inherit = ["verifiscale.line.mixin"]
    _description = "Fixed-Asset Register Line"
    _order = "account_code, id"

    asset_code = fields.Char(readonly=True)
    name = fields.Char(readonly=True)
    acquisition_date = fields.Date(readonly=True)
    gross_value = fields.Float(readonly=True, digits=(16, 0))
    depreciation_rate = fields.Float("Rate (%)", readonly=True)
    depreciation_year = fields.Float("Depreciation of the Year", readonly=True, digits=(16, 0))
    accumulated_depreciation = fields.Float(readonly=True, digits=(16, 0))
    net_value = fields.Float(readonly=True, digits=(16, 0))

    @api.model
    def _import_columns(self):
        return [
            "asset_code",
            "name",
            "account_code",
            "acquisition_date",
            "gross_value",
            "depreciation_rate",
            "depreciation_year",
            "accumulated_depreciation",
            "net_value",
        ]
