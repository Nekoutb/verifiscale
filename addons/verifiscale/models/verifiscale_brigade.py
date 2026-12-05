from odoo import api, fields, models


class VerifiscaleBrigade(models.Model):
    _name = "verifiscale.brigade"
    _description = "Audit Team"
    _order = "name"
    _check_company_auto = True

    name = fields.Char(required=True)
    code = fields.Char()
    active = fields.Boolean(default=True)
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app
    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company
    )
    chief_id = fields.Many2one(
        "res.users",
        string="Team Lead",
        check_company=True,
        domain="[('share', '=', False)]",
    )
    member_ids = fields.Many2many(
        "res.users",
        "verifiscale_brigade_user_rel",
        "brigade_id",
        "user_id",
        string="Members",
        check_company=True,
        domain="[('share', '=', False)]",
    )
    case_ids = fields.One2many("verifiscale.audit.case", "brigade_id", string="Cases")
    case_count = fields.Integer(compute="_compute_case_count")

    _name_company_uniq = models.Constraint(
        "UNIQUE(company_id, name)", "A team with this name already exists in this company."
    )

    @api.depends("case_ids")
    def _compute_case_count(self):
        counts = dict(
            self.env["verifiscale.audit.case"]._read_group(
                [("brigade_id", "in", self.ids)], ["brigade_id"], ["__count"]
            )
        )
        for brigade in self:
            brigade.case_count = counts.get(brigade, 0)
