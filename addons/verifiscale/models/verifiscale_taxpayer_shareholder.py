from odoo import api, fields, models
from odoo.exceptions import ValidationError


class VerifiscaleTaxpayerShareholder(models.Model):
    """A shareholder of a taxpayer and its holding.

    Read by the controls on shareholder interest (CGI art. 7-B: holders of
    25 % or more), on rent paid to shareholders (CGI art. 7-A-2: holders of
    10 % or more) and on IRCM on dividends (CGI art. 70: tax-haven
    shareholders). Ledger partners are matched to ``name``.
    """

    _name = "verifiscale.taxpayer.shareholder"
    _description = "Taxpayer Shareholder"
    _order = "taxpayer_id, percentage desc, name"
    _check_company_auto = True

    taxpayer_id = fields.Many2one(
        "verifiscale.taxpayer", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="taxpayer_id.company_id", store=True, index=True)
    name = fields.Char(
        required=True, help="As written in the ledger (partner of the shareholder accounts)."
    )
    kind = fields.Selection(
        [("individual", "Individual"), ("company", "Company")],
        string="Type",
        required=True,
        default="individual",
    )
    percentage = fields.Float(
        "Holding (%)",
        digits=(6, 2),
        required=True,
        help="Share of the capital held, directly or indirectly.",
    )
    niu = fields.Char("NIU")
    tax_haven = fields.Boolean(
        "Tax Haven",
        help="Domiciled or established in a tax haven (CGI art. 8 ter): dividends paid to "
        "this shareholder bear IRCM at 30 % + CAC (CGI art. 70).",
    )

    _percentage_range = models.Constraint(
        "CHECK(percentage > 0 AND percentage <= 100)",
        "A holding is above 0 % and at most 100 %.",
    )
    _name_taxpayer_uniq = models.Constraint(
        "UNIQUE(taxpayer_id, name)", "This shareholder is already recorded for this taxpayer."
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("niu"):
                vals["niu"] = self.env["verifiscale.taxpayer"]._normalize_niu(vals["niu"])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("niu"):
            vals["niu"] = self.env["verifiscale.taxpayer"]._normalize_niu(vals["niu"])
        return super().write(vals)

    @api.constrains("percentage", "taxpayer_id")
    def _check_total(self):
        for taxpayer in self.taxpayer_id:
            total = sum(taxpayer.shareholder_ids.mapped("percentage"))
            if total > 100.005:
                raise ValidationError(
                    self.env._(
                        "The holdings of %(taxpayer)s add up to %(total)s %%: more than 100 %%.",
                        taxpayer=taxpayer.name,
                        total=f"{total:.2f}",
                    )
                )
