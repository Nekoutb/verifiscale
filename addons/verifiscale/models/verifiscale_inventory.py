from odoo import api, fields, models


class VerifiscaleInventoryLine(models.Model):
    """One item of the physical inventory listing, valued at closing."""

    _name = "verifiscale.inventory.line"
    _inherit = ["verifiscale.line.mixin"]
    _description = "Inventory Listing Line"
    _order = "account_code, item_code, id"

    account_code = fields.Char("Stock Account", readonly=True)
    item_code = fields.Char(readonly=True)
    item_name = fields.Char("Item", readonly=True)
    category = fields.Char(readonly=True)
    location = fields.Char(readonly=True)
    unit = fields.Char(readonly=True)
    quantity = fields.Float(readonly=True, digits=(16, 3))
    unit_cost = fields.Float(readonly=True, digits=(16, 2))
    value = fields.Float(readonly=True, digits=(16, 0), help="As given, else quantity × unit cost.")

    @api.model
    def _import_columns(self):
        return [
            "item_code",
            "item_name",
            "account_code",
            "category",
            "location",
            "unit",
            "quantity",
            "unit_cost",
            "value",
        ]
