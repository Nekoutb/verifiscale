from odoo import api, fields, models

from ..services import gl_reader


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    verifiscale_gl_access = fields.Boolean(
        related="company_id.verifiscale_gl_access", readonly=False
    )
    verifiscale_accounting_installed = fields.Boolean(
        compute="_compute_verifiscale_accounting_installed"
    )

    @api.depends("company_id")
    def _compute_verifiscale_accounting_installed(self):
        installed = gl_reader.accounting_installed(self.env)
        for settings in self:
            settings.verifiscale_accounting_installed = installed

    def set_values(self):
        super().set_values()
        self.env["verifiscale.gl.pull.wizard"]._sync_menu()
