from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    verifiscale_gl_access = fields.Boolean(
        "Allow VeriFiscale to Read the General Ledger",
        help="VeriFiscale may read this company's posted journal items (read-only). "
        "Only useful when Accounting is installed on this database.",
    )
