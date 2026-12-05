from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    verifiscale_gl_access = fields.Boolean(
        "Allow VeriFiscale to Read the General Ledger",
        help="VeriFiscale may read this company's posted journal items (read-only). "
        "Only useful when Accounting is installed on this database.",
    )
    verifiscale_lpf_procedure = fields.Boolean(
        "Track the LPF Procedure",
        default=True,
        help="Show the LPF procedure dates on cases and run the procedure controls "
        "(category H). Turn it off when the company audits on behalf of clients "
        "rather than as the tax administration.",
    )
