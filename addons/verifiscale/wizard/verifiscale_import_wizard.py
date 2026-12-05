import base64
import json

from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.verifiscale_dataset import DATASET_KINDS, LINE_KINDS, SYNC_ROW_LIMIT, _format_errors
from ..services import ai_reader, import_readers

TARGET_FIELDS = [
    ("account_code", "Account code"),
    ("account_name", "Account name"),
    ("opening_debit", "Opening debit"),
    ("opening_credit", "Opening credit"),
    ("opening_balance", "Opening balance (signed)"),
    ("period_debit", "Period debit"),
    ("period_credit", "Period credit"),
    ("closing_debit", "Closing debit"),
    ("closing_credit", "Closing credit"),
    ("closing_balance", "Closing balance (signed)"),
    ("date", "Date"),
    ("journal", "Journal"),
    ("entry_ref", "Entry reference"),
    ("label", "Label"),
    ("partner", "Partner"),
    ("debit", "Debit"),
    ("credit", "Credit"),
    ("amount", "Amount (signed)"),
    ("asset_code", "Asset code"),
    ("name", "Asset name"),
    ("acquisition_date", "Acquisition date"),
    ("gross_value", "Gross value"),
    ("depreciation_rate", "Depreciation rate"),
    ("depreciation_year", "Depreciation of the year"),
    ("accumulated_depreciation", "Accumulated depreciation"),
    ("net_value", "Net book value"),
    ("employee_id", "Employee ID"),
    ("employee_name", "Employee name"),
    ("month", "Month"),
    ("gross_salary", "Gross salary"),
    ("benefits_in_kind", "Benefits in kind"),
    ("taxable_salary", "Taxable salary"),
    ("irpp_withheld", "IRPP withheld"),
    ("cnps_employee", "CNPS employee"),
    ("cnps_employer", "CNPS employer"),
    ("cfc_employee", "CFC employee"),
    ("rav", "Audiovisual levy (RAV)"),
    ("expatriate", "Expatriate (yes/no or nationality)"),
    # FEC and journals, partner sub-ledgers, aged balances, bank statements, inventory
    ("direction", "Direction of the amount (D/C)"),
    ("journal_name", "Journal name"),
    ("partner_code", "Partner code"),
    ("partner_name", "Partner name"),
    ("due_date", "Due date"),
    ("matching", "Matching (lettrage)"),
    ("balance", "Balance"),
    ("document_ref", "Document reference"),
    ("document_date", "Document date"),
    ("not_due", "Not due"),
    ("due_1_30", "Overdue 1-30 days"),
    ("due_31_60", "Overdue 31-60 days"),
    ("due_61_90", "Overdue 61-90 days"),
    ("due_over_90", "Overdue over 90 days"),
    ("due_older", "Overdue, older (last bucket)"),
    ("value_date", "Value date"),
    ("item_code", "Item code"),
    ("item_name", "Item name"),
    ("category", "Category"),
    ("location", "Location"),
    ("unit", "Unit"),
    ("quantity", "Quantity"),
    ("unit_cost", "Unit cost"),
    ("value", "Value"),
]
PREVIEW_ROWS = 10


class VerifiscaleImportWizard(models.TransientModel):
    _inherit = ["verifiscale.ai.mixin"]
    _name = "verifiscale.import.wizard"
    _description = "Import an Accounting File"

    case_id = fields.Many2one("verifiscale.audit.case", required=True)
    kind = fields.Selection(DATASET_KINDS, required=True, default="tb")
    fiscal_year = fields.Integer(required=True)
    file = fields.Binary(required=True)
    filename = fields.Char()
    account_code = fields.Char(
        "Ledger Account",
        help="Bank statements: the bank account of the books (52x) the statement belongs to.",
    )
    step = fields.Selection(
        [("upload", "Upload"), ("mapping", "Mapping")], default="upload", required=True
    )
    needs_mapping = fields.Boolean(compute="_compute_needs_mapping")
    column_ids = fields.One2many("verifiscale.import.wizard.column", "wizard_id")
    row_count = fields.Integer(readonly=True)
    total_debit = fields.Float(readonly=True, digits=(16, 0))
    total_credit = fields.Float(readonly=True, digits=(16, 0))
    difference = fields.Float(readonly=True, digits=(16, 0))
    balanced = fields.Boolean(readonly=True)
    balance_ack = fields.Boolean(
        "I acknowledge the imbalance",
        help="An unbalanced file can only be imported with an explicit acknowledgement.",
    )
    preview = fields.Html(readonly=True, sanitize=False)
    problems = fields.Text(readonly=True)
    # For the mapping grid widget: the targets valid for the file kind and the
    # required ones still missing, recomputed as the auditor edits the mapping.
    mapping_spec = fields.Json(compute="_compute_mapping_spec")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        case = self.env["verifiscale.audit.case"].browse(
            res.get("case_id") or self.env.context.get("default_case_id")
        )
        if case and "fiscal_year" in fields_list and not res.get("fiscal_year"):
            res["fiscal_year"] = case.year_to
        return res

    @api.depends("kind")
    def _compute_needs_mapping(self):
        for wiz in self:
            wiz.needs_mapping = wiz.kind in LINE_KINDS

    @api.depends("kind", "column_ids.field")
    def _compute_mapping_spec(self):
        for wiz in self:
            targets = import_readers.FIELDS.get(wiz.kind) or []
            allowed = {key for key, _required, _type in targets}
            mapping = {c.column_index: c.field for c in wiz.column_ids if c.field in allowed}
            wiz.mapping_spec = {
                "targets": [{"key": key, "required": req} for key, req, _type in targets],
                "missing": import_readers.missing_required(mapping, wiz.kind) if targets else [],
            }

    @api.onchange("column_ids")
    def _onchange_column_ids(self):
        # The problems and the preview on screen belong to the previous mapping:
        # drop them until the check runs again (Check Again, or on import).
        self.problems = self.preview = False

    @api.onchange("case_id")
    def _onchange_case_id(self):
        if self.case_id:
            self.fiscal_year = self.case_id.year_to

    # ---------------------------------------------------------------- helpers
    def _read(self):
        try:
            return import_readers.read_table(base64.b64decode(self.file), self.filename)
        except import_readers.ReadError as exc:
            raise UserError(str(exc)) from exc

    def _mapping(self):
        return {c.column_index: c.field for c in self.column_ids if c.field}

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
            "name": self.env._("Import a File"),
        }

    def _check_case_access(self):
        self.case_id.check_access("write")
        if not self.fiscal_year or not (
            self.case_id.year_from <= self.fiscal_year <= self.case_id.year_to
        ):
            raise UserError(self.env._("The fiscal year must be one of the case's fiscal years."))

    # ---------------------------------------------------------------- actions
    def action_read_file(self):
        """Step 1 → 2: read headers and propose a column mapping."""
        self.ensure_one()
        self._check_case_access()
        if not self.needs_mapping:
            return self.action_confirm()
        headers, rows = self._read()
        guess = import_readers.guess_mapping(headers, self.kind)
        columns = [(5, 0, 0)]
        for index, header in enumerate(headers):
            samples = [
                str(r[index]) for r in rows[:3] if index < len(r) and r[index] not in (None, "")
            ]
            columns.append(
                (
                    0,
                    0,
                    {
                        "column_index": index,
                        "header": header or f"#{index + 1}",
                        "sample": " | ".join(samples)[:120],
                        "field": guess.get(index, False),
                    },
                )
            )
        self.write({"column_ids": columns, "step": "mapping"})
        self._check_mapping(rows)
        return self._reopen()

    def action_suggest_ai(self):
        """Ask the AI for a column mapping (optional); the auditor reviews it."""
        self.ensure_one()
        self._check_case_access()
        headers, rows = self._read()
        samples = [
            " | ".join(str(r[i]) for r in rows[:3] if i < len(r) and r[i] not in (None, ""))
            for i in range(len(headers))
        ]
        keys = {key for key, _req, _type in import_readers.FIELDS[self.kind]}
        targets = {k: v for k, v in TARGET_FIELDS if k in keys}
        mapping = self._ai_call(
            ai_reader.suggest_mapping,
            headers,
            samples,
            targets,
            description=f"Column mapping suggested: {self.filename}",
            log_records=self.case_id,
        )
        for column in self.column_ids:
            column.field = mapping.get(column.column_index, False)
        self._check_mapping(rows)
        return self._reopen()

    def action_check(self):
        """Recompute the preview and balance check after the mapping changed."""
        self.ensure_one()
        _headers, rows = self._read()
        self._check_mapping(rows)
        return self._reopen()

    def _check_mapping(self, rows):
        mapping = self._mapping()
        allowed = {k for k, _r, _t in import_readers.FIELDS[self.kind]}
        labels = dict(TARGET_FIELDS)
        problems = []
        wrong = sorted({labels[f] for f in mapping.values() if f not in allowed})
        if wrong:
            problems.append(
                self.env._("Not used for this file kind: %(fields)s", fields=", ".join(wrong))
            )
        duplicates = sorted(
            {labels[f] for f in mapping.values() if list(mapping.values()).count(f) > 1}
        )
        if duplicates:
            problems.append(
                self.env._("Mapped more than once: %(fields)s", fields=", ".join(duplicates))
            )
        mapping = {i: f for i, f in mapping.items() if f in allowed}
        missing = import_readers.missing_required(mapping, self.kind)
        if missing:
            problems.append(
                self.env._(
                    "Required columns not mapped: %(fields)s",
                    fields=", ".join(labels[m] for m in missing),
                )
            )
        records, errors = (
            import_readers.convert_rows(rows, mapping, self.kind) if not missing else ([], [])
        )
        if errors:
            problems.append(_format_errors(self.env, errors))
        totals = import_readers.compute_totals(records, self.kind)
        self.write(
            {
                "row_count": totals["count"],
                "total_debit": totals["debit"],
                "total_credit": totals["credit"],
                "difference": (
                    totals["debit"] - totals["credit"]
                    if self.kind in ("tb", *import_readers.ENTRY_KINDS)
                    else 0.0
                ),
                "balanced": totals["balanced"],
                "preview": self._render_preview(records[:PREVIEW_ROWS], mapping),
                "problems": "\n".join(problems) or False,
            }
        )
        return records, problems

    def _render_preview(self, records, mapping):
        if not records:
            return False
        keys = [k for k, _r, _t in import_readers.FIELDS[self.kind] if k in records[0]]
        labels = dict(TARGET_FIELDS)
        head = "".join(f"<th>{escape(labels[k])}</th>" for k in keys)
        body = ""
        for rec in records:
            cells = ""
            for k in keys:
                value = rec.get(k)
                if isinstance(value, float):
                    cells += f'<td class="text-end">{value:,.0f}</td>'.replace(",", " ")
                else:
                    cells += f"<td>{escape(value if value is not None else '')}</td>"
            body += f"<tr>{cells}</tr>"
        return Markup(
            '<table class="table table-sm table-striped o_verifiscale_preview">'
            f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
        )

    def action_back(self):
        self.ensure_one()
        self.step = "upload"
        return self._reopen()

    def action_confirm(self):
        """Create the dataset and load its lines (or queue a large file)."""
        self.ensure_one()
        self._check_case_access()
        Dataset = self.env["verifiscale.dataset"]
        vals = {
            "case_id": self.case_id.id,
            "kind": self.kind,
            "fiscal_year": self.fiscal_year,
            "file": self.file,
            "filename": self.filename,
            "account_code": self.kind == "bank_statement" and self.account_code,
        }
        if not self.needs_mapping:
            dataset = Dataset.create(vals)
            self.env["verifiscale.audit.log"]._record("import", dataset, self.filename or "")
            return self._open_dataset(dataset)

        _headers, rows = self._read()
        records, problems = self._check_mapping(rows)
        if problems:
            raise UserError("\n".join(problems))
        if not records:
            raise UserError(self.env._("No rows to import."))
        if not self.balanced and not self.balance_ack:
            raise UserError(
                self.env._(
                    "The file is not balanced (difference %(diff)s). Tick the acknowledgement "
                    "to import it anyway.",
                    diff=f"{self.difference:,.0f}",
                )
            )
        vals.update(
            {
                "mapping": json.dumps({str(k): v for k, v in self._mapping().items()}),
                "balance_ack": not self.balanced,
            }
        )
        if len(records) > SYNC_ROW_LIMIT:
            dataset = Dataset.create({**vals, "state": "queued", "line_count": len(records)})
            self.env.ref("verifiscale.ir_cron_verifiscale_process_imports")._trigger()
            return self._open_dataset(dataset)
        dataset = Dataset.create(vals)
        dataset._load_records(records)
        description = f"{self.filename or ''}: {dataset.line_count} rows"
        if dataset.balance_ack:
            description += f", imbalance {self.difference:,.0f} acknowledged"
        self.env["verifiscale.audit.log"]._record("import", dataset, description)
        return self._open_dataset(dataset)

    def _open_dataset(self, dataset):
        return {
            "type": "ir.actions.act_window",
            "res_model": "verifiscale.dataset",
            "res_id": dataset.id,
            "view_mode": "form",
            "target": "current",
        }


class VerifiscaleImportWizardColumn(models.TransientModel):
    _name = "verifiscale.import.wizard.column"
    _description = "Import Column Mapping"
    _order = "column_index"

    wizard_id = fields.Many2one("verifiscale.import.wizard", required=True, ondelete="cascade")
    column_index = fields.Integer(required=True)
    header = fields.Char("Column", readonly=True)
    sample = fields.Char("Sample Values", readonly=True)
    field = fields.Selection(TARGET_FIELDS, string="Import As")
