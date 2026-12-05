from odoo import api, fields, models

from ..models.verifiscale_dataset import LINE_KINDS

CATEGORIES = ("A", "B", "C", "D", "E", "F", "G", "H", "I")


class VerifiscaleControlRunWizard(models.TransientModel):
    _name = "verifiscale.control.run.wizard"
    _description = "Run Controls"

    case_id = fields.Many2one("verifiscale.audit.case", required=True)
    cat_a = fields.Boolean("A - SYSCOHADA integrity", default=True)
    cat_b = fields.Boolean("B - Valuation and SIG", default=True)
    cat_c = fields.Boolean("C - Corporate income tax (IS)", default=True)
    cat_d = fields.Boolean("D - VAT (TVA)", default=True)
    cat_e = fields.Boolean("E - Payroll tax, withholding and TSR", default=True)
    cat_f = fields.Boolean("F - Supplier invoices (content and form)", default=True)
    cat_g = fields.Boolean("G - Cross-checks and consistency", default=True)
    cat_h = fields.Boolean("H - LPF procedure", default=True)
    cat_i = fields.Boolean("I - Other annual taxes and contributions", default=True)
    lpf_procedure = fields.Boolean(related="case_id.lpf_procedure")
    dataset_summary = fields.Html(compute="_compute_dataset_summary", sanitize=False)

    @api.depends("case_id")
    def _compute_dataset_summary(self):
        for wiz in self:
            datasets = wiz.case_id.dataset_ids.filtered(
                lambda d: d.state == "done" and d.kind in LINE_KINDS
            )
            if not datasets:
                wiz.dataset_summary = (
                    self.env._(
                        "No trial balance, ledger or fixed-asset register imported yet: only "
                        "the LPF procedure controls (H) can run."
                    )
                    if wiz.lpf_procedure
                    else self.env._(
                        "No trial balance, ledger or fixed-asset register imported yet."
                    )
                )
                continue
            items = "".join(
                f"<li>{d.name}: {d.line_count} rows</li>" for d in datasets.sorted("fiscal_year")
            )
            wiz.dataset_summary = f"<ul class='mb-0'>{items}</ul>"

    def _categories(self):
        return [
            c for c in CATEGORIES if self[f"cat_{c.lower()}"] and (c != "H" or self.lpf_procedure)
        ]

    def action_run(self):
        self.ensure_one()
        run = self.env["verifiscale.control.run"]._execute(self.case_id, self._categories())
        return run.action_view_findings()
