from odoo import api, fields, models

from . import verifiscale_dataset  # noqa: F401  the line mixin is defined there


class VerifiscaleBankLine(models.Model):
    """One line of a bank statement, as printed by the bank: a credit is money
    received. Opening and closing balance rows are kept with their balance."""

    _name = "verifiscale.bank.line"
    _inherit = ["verifiscale.line.mixin"]
    _description = "Bank Statement Line"
    _order = "date, id"
    _dataset_date_idx = models.Index("(dataset_id, date)")

    account_code = fields.Char(
        "Ledger Account", readonly=True, help="Bank account of the books (52x) of the statement."
    )
    line_type = fields.Selection(
        [("movement", "Movement"), ("opening", "Opening balance"), ("closing", "Closing balance")],
        string="Type",
        readonly=True,
    )
    date = fields.Date(readonly=True)
    value_date = fields.Date(readonly=True)
    entry_ref = fields.Char("Reference", readonly=True)
    label = fields.Char(readonly=True)
    debit = fields.Float(readonly=True, digits=(16, 0), help="Money paid out.")
    credit = fields.Float(readonly=True, digits=(16, 0), help="Money received.")
    balance = fields.Float(
        readonly=True, digits=(16, 0), help="Balance after the line; positive: funds available."
    )

    @api.model
    def _import_columns(self):
        return [
            "account_code",
            "line_type",
            "date",
            "value_date",
            "entry_ref",
            "label",
            "debit",
            "credit",
            "balance",
        ]
