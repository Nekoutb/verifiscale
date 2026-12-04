import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

# Cameroon NIU: 14 characters, a letter, 12 digits and a letter (e.g. M041200012345A).
# Provisional rule, to confirm against the DGI specification.
NIU_PATTERN = re.compile(r"^[A-Z]\d{12}[A-Z]$")


class VerifiscaleTaxpayer(models.Model):
    _name = "verifiscale.taxpayer"
    _description = "Taxpayer"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name"
    _check_company_auto = True

    name = fields.Char("Company Name", required=True, tracking=True, help="Raison sociale")
    niu = fields.Char(
        "NIU",
        required=True,
        tracking=True,
        index=True,
        help="Numéro d'Identifiant Unique (14 characters).",
    )
    regime = fields.Selection(
        [
            ("reel", "Actual regime (Réel)"),
            ("simplifie", "Simplified regime"),
            ("liberatoire", "Discharge tax (Impôt libératoire)"),
            ("other", "Other"),
        ],
        string="Tax Regime",
        tracking=True,
    )
    sector = fields.Char(tracking=True)
    rccm = fields.Char("RCCM", help="Trade and personal property credit register number.")
    capital = fields.Monetary(currency_field="currency_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one(
        "res.partner",
        string="Contact",
        check_company=True,
        help="Optional link to a contact holding addresses and people.",
    )
    phone = fields.Char()
    email = fields.Char()
    street = fields.Char()
    city = fields.Char()
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company
    )
    case_ids = fields.One2many("verifiscale.audit.case", "taxpayer_id", string="Cases")
    case_count = fields.Integer(compute="_compute_case_count")

    _niu_company_uniq = models.Constraint(
        "UNIQUE(company_id, niu)", "This NIU already exists in this company."
    )

    @api.model
    def _normalize_niu(self, niu):
        return re.sub(r"\s+", "", niu or "").upper()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "niu" in vals:
                vals["niu"] = self._normalize_niu(vals["niu"])
        return super().create(vals_list)

    def write(self, vals):
        if "niu" in vals:
            vals["niu"] = self._normalize_niu(vals["niu"])
        return super().write(vals)

    @api.constrains("niu")
    def _check_niu(self):
        for taxpayer in self:
            if not NIU_PATTERN.match(taxpayer.niu or ""):
                raise ValidationError(
                    self.env._(
                        "Invalid NIU %(niu)s: expected 14 characters, a letter, 12 digits "
                        "and a letter (e.g. M041200012345A).",
                        niu=taxpayer.niu,
                    )
                )

    @api.depends("niu")
    def _compute_display_name(self):
        for taxpayer in self:
            taxpayer.display_name = (
                f"{taxpayer.name} ({taxpayer.niu})" if taxpayer.niu else taxpayer.name
            )

    @api.depends("case_ids")
    def _compute_case_count(self):
        counts = dict(
            self.env["verifiscale.audit.case"]._read_group(
                [("taxpayer_id", "in", self.ids)], ["taxpayer_id"], ["__count"]
            )
        )
        for taxpayer in self:
            taxpayer.case_count = counts.get(taxpayer, 0)

    def action_view_cases(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "verifiscale.action_verifiscale_audit_case"
        )
        action["domain"] = [("taxpayer_id", "=", self.id)]
        action["context"] = {"default_taxpayer_id": self.id}
        return action
