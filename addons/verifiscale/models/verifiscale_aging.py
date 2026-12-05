from odoo import api, fields, models

from . import verifiscale_dataset  # noqa: F401  the line mixin is defined there
from .verifiscale_subledger import SIDES


class VerifiscaleAgingLine(models.Model):
    """One line of an aged balance (balance âgée): a partner, or one open item
    of a partner. Amounts are outstanding amounts as printed on the file."""

    _name = "verifiscale.aging.line"
    _inherit = ["verifiscale.line.mixin"]
    _description = "Aged Balance Line"
    _order = "partner_name, partner_code, id"
    _dataset_partner_idx = models.Index("(dataset_id, partner_code)")

    side = fields.Selection(SIDES, readonly=True)
    partner_code = fields.Char(readonly=True)
    partner_name = fields.Char("Partner", readonly=True)
    document_ref = fields.Char("Document", readonly=True)
    document_date = fields.Date(readonly=True)
    due_date = fields.Date(readonly=True)
    balance = fields.Float("Outstanding", readonly=True, digits=(16, 0))
    not_due = fields.Float(readonly=True, digits=(16, 0))
    due_1_30 = fields.Float("1-30 Days", readonly=True, digits=(16, 0))
    due_31_60 = fields.Float("31-60 Days", readonly=True, digits=(16, 0))
    due_61_90 = fields.Float("61-90 Days", readonly=True, digits=(16, 0))
    due_over_90 = fields.Float("Over 90 Days", readonly=True, digits=(16, 0))
    due_older = fields.Float(
        "Older", readonly=True, digits=(16, 0), help="Last bucket of the file, beyond the others."
    )

    @api.model
    def _import_columns(self):
        return [
            "side",
            "partner_code",
            "partner_name",
            "account_code",
            "document_ref",
            "document_date",
            "due_date",
            "balance",
            "not_due",
            "due_1_30",
            "due_31_60",
            "due_61_90",
            "due_over_90",
            "due_older",
        ]
