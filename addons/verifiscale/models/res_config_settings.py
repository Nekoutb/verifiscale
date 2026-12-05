from odoo import api, fields, models

from ..services import ai_reader, gl_reader


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    verifiscale_gl_access = fields.Boolean(
        related="company_id.verifiscale_gl_access", readonly=False
    )
    verifiscale_lpf_procedure = fields.Boolean(
        related="company_id.verifiscale_lpf_procedure", readonly=False
    )
    verifiscale_accounting_installed = fields.Boolean(
        compute="_compute_verifiscale_accounting_installed"
    )
    verifiscale_ai_enabled = fields.Boolean("AI Reading", config_parameter="verifiscale.ai_enabled")
    verifiscale_ai_api_key = fields.Char(
        "AI API Key", config_parameter="verifiscale.ai_api_key", groups="base.group_system"
    )
    verifiscale_ai_model = fields.Char(
        "AI Model", config_parameter="verifiscale.ai_model", default=ai_reader.DEFAULT_MODEL
    )

    @api.depends("company_id")
    def _compute_verifiscale_accounting_installed(self):
        installed = gl_reader.accounting_installed(self.env)
        for settings in self:
            settings.verifiscale_accounting_installed = installed

    def set_values(self):
        super().set_values()
        self.env["verifiscale.gl.pull.wizard"]._sync_menu()
