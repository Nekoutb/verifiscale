from odoo import api, fields, models

from ..engine.controls import cat_e

# Status of a landlord for the rent withholding. The rate of each status is
# in the engine (cat_e, rate key "rent_withholding_rates").
LANDLORD_STATUS = [
    ("individual", "Individual landlord"),
    ("other", "Other landlord"),
    ("exempt", "Exempt from the withholding"),
]


class VerifiscaleTaxpayerLandlord(models.Model):
    """A landlord of a taxpayer and its status for the rent withholding
    (control E16). Ledger partners of the rent accounts are matched to ``name``."""

    _name = "verifiscale.taxpayer.landlord"
    _description = "Taxpayer Landlord"
    _order = "taxpayer_id, name"
    _check_company_auto = True

    taxpayer_id = fields.Many2one(
        "verifiscale.taxpayer", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="taxpayer_id.company_id", store=True, index=True)
    name = fields.Char(
        required=True, help="As written in the ledger (partner of the rent accounts)."
    )
    status = fields.Selection(
        LANDLORD_STATUS,
        required=True,
        default="individual",
        help="Sets the withholding rate expected on the rents paid to this landlord. "
        "Exempt: no withholding is expected; the auditor decides who is exempt.",
    )
    withholding_rate = fields.Float(
        "Withholding Rate", compute="_compute_withholding_rate", digits=(6, 4)
    )
    niu = fields.Char("NIU")

    _name_taxpayer_uniq = models.Constraint(
        "UNIQUE(taxpayer_id, name)", "This landlord is already recorded for this taxpayer."
    )

    @api.depends("status")
    def _compute_withholding_rate(self):
        rates = cat_e.DEFAULTS["rent_withholding_rates"]
        for landlord in self:
            landlord.withholding_rate = rates.get(landlord.status, 0.0)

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
