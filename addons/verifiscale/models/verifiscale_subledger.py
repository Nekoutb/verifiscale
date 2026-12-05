from odoo import api, fields, models

from . import verifiscale_dataset  # noqa: F401  the line mixin is defined there

SIDES = [("ap", "Suppliers"), ("ar", "Customers")]


class VerifiscaleSubledgerLine(models.Model):
    """One line of a partner sub-ledger (grand livre auxiliaire): an entry, an
    opening balance carried forward, or the balance of a partner."""

    _name = "verifiscale.subledger.line"
    _inherit = ["verifiscale.line.mixin"]
    _description = "Partner Sub-ledger Line"
    _order = "partner_name, partner_code, date, id"
    _dataset_partner_idx = models.Index("(dataset_id, partner_code)")

    side = fields.Selection(SIDES, readonly=True)
    line_type = fields.Selection(
        [("entry", "Entry"), ("opening", "Opening balance")], string="Type", readonly=True
    )
    partner_code = fields.Char(readonly=True)
    partner_name = fields.Char("Partner", readonly=True)
    date = fields.Date(readonly=True)
    journal = fields.Char(readonly=True)
    entry_ref = fields.Char("Entry", readonly=True)
    label = fields.Char(readonly=True)
    due_date = fields.Date(readonly=True)
    matching = fields.Char("Matching", readonly=True, help="Reconciliation mark (lettrage).")
    debit = fields.Float(readonly=True, digits=(16, 0))
    credit = fields.Float(readonly=True, digits=(16, 0))

    @api.model
    def _import_columns(self):
        return [
            "side",
            "line_type",
            "partner_code",
            "partner_name",
            "account_code",
            "date",
            "journal",
            "entry_ref",
            "label",
            "due_date",
            "matching",
            "debit",
            "credit",
        ]
