from odoo import api, fields, models


class VerifiscalePayrollLine(models.Model):
    """One employee and month of the payroll register (livre de paie)."""

    _name = "verifiscale.payroll.line"
    _inherit = ["verifiscale.line.mixin"]
    _description = "Payroll Register Line"
    _order = "month, employee_name, id"
    _dataset_month_idx = models.Index("(dataset_id, month)")

    employee_id = fields.Char("Employee ID", readonly=True)
    employee_name = fields.Char("Employee", readonly=True)
    month = fields.Date(readonly=True, index=True, help="First day of the month paid.")
    gross_salary = fields.Float(readonly=True, digits=(16, 0), help="Cash gross salary.")
    benefits_in_kind = fields.Float(readonly=True, digits=(16, 0))
    taxable_salary = fields.Float(
        readonly=True,
        digits=(16, 0),
        help="IRPP taxable gross, benefits in kind included (empty: gross + benefits).",
    )
    irpp_withheld = fields.Float("IRPP Withheld", readonly=True, digits=(16, 0))
    cnps_employee = fields.Float("CNPS (Employee)", readonly=True, digits=(16, 0))
    cnps_employer = fields.Float("CNPS (Employer)", readonly=True, digits=(16, 0))
    cfc_employee = fields.Float("CFC (Employee)", readonly=True, digits=(16, 0))
    rav = fields.Float("RAV", readonly=True, digits=(16, 0))
    expatriate = fields.Boolean(
        readonly=True,
        help="Expatriate (non-national) employee, from the register's expatriate or "
        "nationality column. Base of the 15 % limit on foreign pension contributions.",
    )

    @api.model
    def _import_columns(self):
        return [
            "employee_id",
            "employee_name",
            "month",
            "gross_salary",
            "benefits_in_kind",
            "taxable_salary",
            "irpp_withheld",
            "cnps_employee",
            "cnps_employer",
            "cfc_employee",
            "rav",
            "expatriate",
        ]
