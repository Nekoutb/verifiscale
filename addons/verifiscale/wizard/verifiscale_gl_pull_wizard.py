import datetime

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import gl_reader


class VerifiscaleGlPullWizard(models.TransientModel):
    """Copy this database's posted ledger into a case dataset (read-only)."""

    _name = "verifiscale.gl.pull.wizard"
    _description = "Read the Odoo General Ledger"

    case_id = fields.Many2one("verifiscale.audit.case", required=True)
    fiscal_year = fields.Integer(required=True)
    date_from = fields.Date(
        required=True, compute="_compute_dates", store=True, readonly=False, precompute=True
    )
    date_to = fields.Date(
        required=True, compute="_compute_dates", store=True, readonly=False, precompute=True
    )
    journal_codes = fields.Char(
        "Journals", help="Comma-separated journal codes. Leave empty for all journals."
    )
    build_tb = fields.Boolean(
        "Also Build the Trial Balance",
        default=True,
        help="Compute the trial balance of the period from the same journal items.",
    )
    available = fields.Boolean(compute="_compute_available")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        case = self.env["verifiscale.audit.case"].browse(
            res.get("case_id") or self.env.context.get("default_case_id")
        )
        if "fiscal_year" in fields_list and not res.get("fiscal_year"):
            res["fiscal_year"] = case.year_to if case else fields.Date.today().year - 1
        return res

    @api.depends("fiscal_year")
    def _compute_dates(self):
        for wiz in self:
            year = wiz.fiscal_year if 1990 <= (wiz.fiscal_year or 0) <= 2100 else None
            wiz.date_from = datetime.date(year, 1, 1) if year else False
            wiz.date_to = datetime.date(year, 12, 31) if year else False

    @api.depends("case_id")
    def _compute_available(self):
        for wiz in self:
            company = wiz.case_id.company_id or self.env.company
            wiz.available = gl_reader.gl_allowed(self.env, company)

    @api.model
    def _sync_menu(self):
        """Show *Read Odoo ledger* only when Accounting is installed and allowed."""
        menu = self.env.ref("verifiscale.menu_verifiscale_gl_pull", raise_if_not_found=False)
        if menu:
            allowed = gl_reader.accounting_installed(self.env) and bool(
                self.env["res.company"].sudo().search_count([("verifiscale_gl_access", "=", True)])
            )
            menu.sudo().active = allowed

    def action_pull(self):
        self.ensure_one()
        case = self.case_id
        case.check_access("write")
        if not gl_reader.gl_allowed(self.env, case.company_id):
            raise UserError(
                self.env._(
                    "Reading the Odoo General Ledger is not allowed: Accounting must be "
                    "installed and the option enabled in VeriFiscale settings."
                )
            )
        if not case.year_from <= self.fiscal_year <= case.year_to:
            raise UserError(self.env._("The fiscal year must be one of the case's fiscal years."))
        if self.date_from > self.date_to:
            raise UserError(self.env._("The start date must be before the end date."))
        codes = [c.strip() for c in (self.journal_codes or "").split(",") if c.strip()]
        records = gl_reader.read_lines(
            self.env, case.company_id, self.date_from, self.date_to, codes
        )
        if not records:
            raise UserError(self.env._("No posted journal items in this period."))
        Dataset = self.env["verifiscale.dataset"]
        base = {
            "case_id": case.id,
            "fiscal_year": self.fiscal_year,
            "source": "odoo_gl",
            "filename": f"Odoo {self.date_from} - {self.date_to}",
        }
        gl = Dataset.create({**base, "kind": "gl"})
        gl._load_records(records)
        datasets = gl
        if self.build_tb:
            opening = gl_reader.read_opening(self.env, case.company_id, self.date_from, codes)
            tb = Dataset.create({**base, "kind": "tb"})
            tb._load_records(gl_reader.build_trial_balance(opening, records))
            datasets |= tb
        scope = self.env._(
            "%(start)s to %(end)s, journals: %(journals)s, posted entries only, %(rows)s lines",
            start=self.date_from,
            end=self.date_to,
            journals=", ".join(codes) or self.env._("all"),
            rows=len(records),
        )
        self.env["verifiscale.audit.log"]._record("gl_pull", case, scope)
        return {
            "type": "ir.actions.act_window",
            "res_model": "verifiscale.dataset",
            "view_mode": "list,form",
            "domain": [("id", "in", datasets.ids)],
            "name": self.env._("Datasets Read from Odoo"),
        }
