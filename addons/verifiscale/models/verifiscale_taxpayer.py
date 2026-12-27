import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

# Cameroon NIU: 14 characters, a letter, 12 digits and a letter (e.g. M041200012345A).
# Format confirmed by the user on 2026-12-04.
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
            ("igs", "General synthetic tax (IGS)"),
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
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app
    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company
    )
    shareholder_ids = fields.One2many(
        "verifiscale.taxpayer.shareholder",
        "taxpayer_id",
        string="Shareholders",
        help="Holdings read by the controls on shareholder interest (25 % or more) and on "
        "rent paid to shareholders (10 % or more).",
    )
    landlord_ids = fields.One2many(
        "verifiscale.taxpayer.landlord",
        "taxpayer_id",
        string="Landlords",
        help="Status of each landlord, which sets the rent withholding rate expected.",
    )
    patente_class = fields.Char(
        "Patente Class", tracking=True, help="Activity class printed on the patente notice."
    )
    patente_rate = fields.Float(
        "Patente Rate (%)",
        digits=(6, 4),
        tracking=True,
        help="Rate of the business licence for this taxpayer's activity class, in percent "
        "of turnover. When set, the patente notice is recomputed as base × rate.",
    )
    case_ids = fields.One2many("verifiscale.audit.case", "taxpayer_id", string="Cases")
    case_count = fields.Integer(compute="_compute_case_count")

    _niu_company_uniq = models.Constraint(
        "UNIQUE(company_id, niu)", "This NIU already exists in this company."
    )
    _patente_rate_range = models.Constraint(
        "CHECK(patente_rate IS NULL OR (patente_rate >= 0 AND patente_rate <= 100))",
        "The patente rate is a percentage between 0 and 100.",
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

    def _engine_vals(self):
        """Facts captured on the taxpayer that the controls read, added to
        ``CaseData.taxpayer``: shareholders (C14, C18, G12), landlords (E16) and
        the patente rate as a fraction (I2)."""
        self.ensure_one()
        return {
            "shareholders": [
                {
                    "name": s.name,
                    "percentage": s.percentage,
                    "kind": s.kind,
                    "niu": s.niu or "",
                    "tax_haven": s.tax_haven,
                }
                for s in self.shareholder_ids
            ],
            "landlords": [
                {"name": ll.name, "status": ll.status, "niu": ll.niu or ""}
                for ll in self.landlord_ids
            ],
            "patente_rate": self.patente_rate / 100,
            "patente_class": self.patente_class or "",
        }

    def action_view_cases(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "verifiscale.action_verifiscale_audit_case"
        )
        action["domain"] = [("taxpayer_id", "=", self.id)]
        action["context"] = {"default_taxpayer_id": self.id}
        return action
