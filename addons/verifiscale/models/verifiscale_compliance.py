from odoo import api, fields, models
from odoo.exceptions import UserError

from ..engine import core, invoice_checks, rates, reconciliations
from ..services import ai_reader, controls_runner

TAX_TYPES = [
    ("tva", "VAT (TVA)"),
    ("is", "Corporate income tax (IS, annual)"),
    ("is_instalment", "IS instalment"),
    ("irpp", "IRPP (payroll withholding)"),
    ("withholding", "Withholding on purchases (précompte)"),
    ("tsr", "Special income tax (TSR)"),
    ("excise", "Excise duties"),
    ("cnps", "CNPS social contributions"),
    ("cfc", "CFC housing levy"),
    ("fne", "FNE employment fund levy"),
    ("rav", "Audiovisual levy (RAV)"),
    ("rent_withholding", "Rent withholding"),
    ("ircm", "Investment income tax (IRCM)"),
    ("patente", "Business licence (patente)"),
    ("foncier", "Property tax (taxe foncière)"),
    ("stamp", "Stamp duty"),
    ("other", "Other"),
]

INVOICE_CONTEXT_FIELDS = (
    "supplier_address",
    "supplier_rccm",
    "supplier_regime",
    "supplier_fca_active",
    "customer_name",
    "customer_niu",
    "dgi_reference",
    "vat_exempt",
    "exempt_mention",
    "payment_method",
    "payment_date",
    "vat_deduction_date",
    "account_code",
    "entry_ref",
    "is_import",
    "customs_ref",
    "customs_value",
    "forwarder",
)


class VerifiscaleTaxReturn(models.Model):
    """A return filed by the taxpayer (monthly return, DMM or annual return)."""

    _inherit = ["verifiscale.ai.mixin"]
    _name = "verifiscale.tax.return"
    _description = "Tax Return"
    _order = "period desc, tax_type"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="case_id.company_id", store=True, index=True)
    document_kind = fields.Selection(
        [
            ("monthly", "Monthly return"),
            ("dmm", "DMM"),
            ("annual", "Annual return"),
            ("notice", "Tax notice (avis)"),
        ],
        string="Document",
        default="monthly",
        required=True,
    )
    tax_type = fields.Selection(TAX_TYPES, required=True, default="tva")
    period = fields.Date(required=True, help="First day of the month declared.")
    fiscal_year = fields.Integer(aggregator=False, compute="_compute_fiscal_year", store=True)
    base = fields.Float("Declared Base", digits=(16, 0))
    tax_due = fields.Float("Declared Tax", digits=(16, 0))
    # VAT split as printed on the return (CGI art. 149): optional, makes the
    # VAT controls D22–D24 and D26 exact instead of estimated.
    vat_collected = fields.Float("VAT Collected", digits=(16, 0))
    vat_deductible = fields.Float(
        "Deductible VAT (Goods and Services)",
        digits=(16, 0),
        help="VAT recoverable on purchases and services.",
    )
    vat_deductible_assets = fields.Float(
        "Deductible VAT (Fixed Assets)", digits=(16, 0), help="VAT recoverable on fixed assets."
    )
    vat_credit_forward = fields.Float(
        "VAT Credit Brought Forward",
        digits=(16, 0),
        help="VAT credit carried over from the previous month.",
    )
    tax_paid = fields.Float(
        "Paid",
        compute="_compute_tax_paid",
        store=True,
        digits=(16, 0),
        help="Sum of the payment proofs linked to this return.",
    )
    balance_due = fields.Float("Unpaid", compute="_compute_tax_paid", store=True, digits=(16, 0))
    date_filed = fields.Date("Filed On")
    reference = fields.Char()
    file = fields.Binary(attachment=True)
    filename = fields.Char()
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app
    source = fields.Selection(
        [("manual", "Entered by hand"), ("ai", "Read by AI")], default="manual", required=True
    )
    proof_ids = fields.One2many("verifiscale.payment.proof", "return_id", string="Payment Proofs")
    late = fields.Boolean(compute="_compute_late", store=True)

    @api.depends("tax_type", "period", "document_kind")
    def _compute_name(self):
        labels = dict(TAX_TYPES)
        for rec in self:
            period = rec.period.strftime("%m/%Y") if rec.period else ""
            rec.name = f"{labels.get(rec.tax_type, '')} {period}".strip()

    @api.depends("period")
    def _compute_fiscal_year(self):
        for rec in self:
            rec.fiscal_year = rec.period.year if rec.period else 0

    @api.depends("proof_ids.amount", "tax_due")
    def _compute_tax_paid(self):
        for rec in self:
            rec.tax_paid = sum(rec.proof_ids.mapped("amount"))
            rec.balance_due = rec.tax_due - rec.tax_paid

    @api.depends("period", "date_filed")
    def _compute_late(self):
        """Monthly returns are due by the 15th of the following month."""
        for rec in self:
            if rec.period and rec.date_filed and rec.document_kind != "annual":
                month = rec.period.month % 12 + 1
                year = rec.period.year + (rec.period.month // 12)
                rec.late = rec.date_filed > fields.Date.to_date(f"{year}-{month:02d}-15")
            else:
                rec.late = False

    @api.onchange("vat_collected", "vat_deductible", "vat_deductible_assets", "vat_credit_forward")
    def _onchange_vat_split(self):
        if self.tax_type == "tva" and any(self[f] for f in core.VAT_SPLIT_FIELDS):
            self.tax_due = (
                self.vat_collected
                - self.vat_deductible
                - self.vat_deductible_assets
                - self.vat_credit_forward
            )

    @api.onchange("period")
    def _onchange_period(self):
        if self.period and self.period.day != 1:
            self.period = self.period.replace(day=1)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("period"):
                vals["period"] = fields.Date.to_date(vals["period"]).replace(day=1)
        return super().create(vals_list)

    def action_read_ai(self):
        """Pre-fill the return from the attached PDF (optional AI)."""
        self.ensure_one()
        self.check_access("write")
        content, filename = self._ai_file()
        answer = self._ai_call(
            ai_reader.read_return, content, filename, description=f"Return read: {filename}"
        )
        vals = self._ai_values(
            answer,
            {
                "tax_type": "selection",
                "document_kind": "selection",
                "period": "date",
                "base": "number",
                "tax_due": "number",
                "vat_collected": "number",
                "vat_deductible": "number",
                "vat_deductible_assets": "number",
                "vat_credit_forward": "number",
                "date_filed": "date",
                "reference": "text",
            },
        )
        if vals.get("period"):
            vals["period"] = fields.Date.to_date(vals["period"]).replace(day=1)
        self.write({**vals, "source": "ai"})
        return True


class VerifiscalePaymentProof(models.Model):
    _name = "verifiscale.payment.proof"
    _description = "Payment Proof"
    _order = "date desc"
    _check_company_auto = True

    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="case_id.company_id", store=True, index=True)
    return_id = fields.Many2one(
        "verifiscale.tax.return",
        string="Return",
        ondelete="set null",
        check_company=True,
        domain="[('case_id', '=', case_id)]",
    )
    tax_type = fields.Selection(TAX_TYPES, required=True, default="tva")
    date = fields.Date(required=True)
    amount = fields.Float(required=True, digits=(16, 0))
    reference = fields.Char(help="Receipt or bank transfer reference.")
    file = fields.Binary(attachment=True)
    filename = fields.Char()
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app

    @api.onchange("return_id")
    def _onchange_return_id(self):
        if self.return_id:
            self.tax_type = self.return_id.tax_type


class VerifiscaleReconciliation(models.Model):
    _name = "verifiscale.reconciliation"
    _description = "Reconciliation"
    _order = "fiscal_year desc, kind"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="case_id.company_id", store=True, index=True)
    kind = fields.Selection(reconciliations.KINDS, required=True)
    fiscal_year = fields.Integer(aggregator=False, required=True)
    label_a = fields.Char("Source A", readonly=True)
    label_b = fields.Char("Source B", readonly=True)
    line_ids = fields.One2many("verifiscale.reconciliation.line", "reconciliation_id")
    difference_count = fields.Integer("Differences", readonly=True)
    total_difference = fields.Float("Net Difference", readonly=True, digits=(16, 0))
    state = fields.Selection(
        [("ok", "Reconciled"), ("differences", "Differences")], readonly=True, default="ok"
    )
    refreshed_on = fields.Datetime(readonly=True)

    _case_kind_year_uniq = models.Constraint(
        "UNIQUE(case_id, kind, fiscal_year)", "This reconciliation already exists."
    )

    @api.depends("kind", "fiscal_year")
    def _compute_name(self):
        labels = dict(reconciliations.KINDS)
        for rec in self:
            rec.name = f"{labels.get(rec.kind, '')} {rec.fiscal_year or ''}"

    @api.model
    def _run_for_case(self, case, kinds=None):
        case.check_access("write")
        data = controls_runner.build_case_data(case, add_backs={})
        tolerance = rates.get_rates(case.year_to)["tolerance"]
        results = self.browse()
        for year in data.years:
            for kind, _label in reconciliations.KINDS:
                if kinds and kind not in kinds:
                    continue
                outcome = reconciliations.reconcile(data, kind, year)
                if outcome is None:
                    continue
                label_a, label_b, lines = outcome
                count, total, _text = reconciliations.summary(lines, tolerance)
                rec = self.search(
                    [("case_id", "=", case.id), ("kind", "=", kind), ("fiscal_year", "=", year)]
                )
                vals = {
                    "label_a": label_a,
                    "label_b": label_b,
                    "difference_count": count,
                    "total_difference": total,
                    "state": "differences" if count else "ok",
                    "refreshed_on": fields.Datetime.now(),
                    "line_ids": [(5, 0, 0)]
                    + [
                        (
                            0,
                            0,
                            {
                                "label": ln["label"],
                                "value_a": ln["value_a"],
                                "value_b": ln["value_b"],
                            },
                        )
                        for ln in lines
                    ],
                }
                if rec:
                    rec.write(vals)
                else:
                    rec = self.create(
                        {"case_id": case.id, "kind": kind, "fiscal_year": year, **vals}
                    )
                results |= rec
        return results

    def action_refresh(self):
        for rec in self:
            self._run_for_case(rec.case_id, kinds=[rec.kind])
        return True


class VerifiscaleReconciliationLine(models.Model):
    _name = "verifiscale.reconciliation.line"
    _description = "Reconciliation Line"
    _order = "id"

    reconciliation_id = fields.Many2one(
        "verifiscale.reconciliation", required=True, index=True, ondelete="cascade"
    )
    case_id = fields.Many2one(related="reconciliation_id.case_id", store=True, index=True)
    company_id = fields.Many2one(related="reconciliation_id.company_id", store=True, index=True)
    label = fields.Char()
    value_a = fields.Float("Source A", digits=(16, 0))
    value_b = fields.Float("Source B", digits=(16, 0))
    difference = fields.Float(compute="_compute_difference", store=True, digits=(16, 0))
    has_difference = fields.Boolean(compute="_compute_difference", store=True)

    @api.depends("value_a", "value_b")
    def _compute_difference(self):
        for line in self:
            line.difference = line.value_a - line.value_b
            line.has_difference = abs(line.difference) > 1.0


class VerifiscaleSupplierInvoice(models.Model):
    _inherit = ["verifiscale.ai.mixin"]
    _name = "verifiscale.supplier.invoice"
    _description = "Supplier Invoice"
    _order = "invoice_date desc, id desc"
    _check_company_auto = True

    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="case_id.company_id", store=True, index=True)
    supplier_name = fields.Char("Supplier")
    supplier_niu = fields.Char("Supplier NIU")
    invoice_number = fields.Char("Number")
    invoice_date = fields.Date("Date")
    description = fields.Char()
    amount_untaxed = fields.Float("Untaxed", digits=(16, 0))
    amount_vat = fields.Float("VAT", digits=(16, 0))
    amount_total = fields.Float("Total", digits=(16, 0))
    # Mentions and context used by the F controls (CGI art. 143, 150; LPF L 8 bis)
    supplier_address = fields.Char("Supplier Address")
    supplier_rccm = fields.Char("Supplier RCCM")
    supplier_regime = fields.Selection(
        [("reel", "Actual regime"), ("simplified", "Simplified regime"), ("other", "Other")],
        string="Supplier Regime",
    )
    supplier_fca_active = fields.Selection(
        [("yes", "Active"), ("no", "Not active"), ("unknown", "Unknown")],
        string="Supplier in FCA",
        default="unknown",
        help="Supplier active in the file of active taxpayers (FCA) at the invoice date.",
    )
    customer_name = fields.Char("Customer")
    customer_niu = fields.Char("Customer NIU")
    dgi_reference = fields.Char(
        "DGI E-Invoice Ref.", help="Reference given by the DGI electronic invoicing system."
    )
    vat_exempt = fields.Boolean("VAT Exempt", help="The operation is exempt or paid by the State.")
    exempt_mention = fields.Boolean(
        "Exemption Mention Printed",
        help="The invoice shows 'Exonéré' or 'Prise en charge État'.",
    )
    payment_method = fields.Selection(
        [
            ("bank", "Bank transfer"),
            ("cheque", "Cheque"),
            ("mobile", "Mobile money"),
            ("cash", "Cash"),
            ("other", "Other"),
        ],
        string="Paid By",
    )
    payment_date = fields.Date("Paid On")
    vat_deduction_date = fields.Date(
        "VAT Deducted On", help="Month in which the VAT of this invoice was deducted."
    )
    account_code = fields.Char("Booked To", help="Expense or asset account where it is booked.")
    entry_ref = fields.Char("Entry Ref.", help="Journal entry reference in the general ledger.")
    is_import = fields.Boolean("Import")
    customs_ref = fields.Char("Customs Declaration (DAU)")
    customs_value = fields.Float("Customs Value", digits=(16, 0))
    forwarder = fields.Char("Forwarding Agent")
    file = fields.Binary(attachment=True)
    filename = fields.Char()
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app
    source = fields.Selection(
        [("manual", "Entered by hand"), ("ai", "Read by AI")], default="manual", required=True
    )
    check_state = fields.Selection(
        [("ok", "Compliant"), ("issues", "Issues")],
        string="Check",
        compute="_compute_check",
        store=True,
    )
    issues = fields.Text(compute="_compute_check", store=True)

    @api.depends(
        "supplier_name",
        "supplier_niu",
        "invoice_number",
        "invoice_date",
        "description",
        "amount_untaxed",
        "amount_vat",
        "amount_total",
        *INVOICE_CONTEXT_FIELDS,
        "case_id.taxpayer_id.niu",
        "case_id.supplier_invoice_ids.invoice_number",
        "case_id.supplier_invoice_ids.supplier_niu",
    )
    def _compute_check(self):
        for inv in self:
            others = [o._engine_vals() for o in inv.case_id.supplier_invoice_ids]
            issues = invoice_checks.check_invoice(
                inv._engine_vals(),
                rates.get_rates(inv.case_id.year_to or None),
                others,
                taxpayer={"niu": inv.case_id.taxpayer_id.niu or ""},
            )
            inv.check_state = "issues" if issues else "ok"
            inv.issues = "\n".join(issues) or False

    def _engine_vals(self):
        self.ensure_one()
        return {
            "id": self.id,
            "supplier_name": self.supplier_name or "",
            "supplier_niu": (self.supplier_niu or "").replace(" ", "").upper(),
            "invoice_number": self.invoice_number or "",
            "invoice_date": self.invoice_date or None,
            "description": self.description or "",
            "amount_untaxed": self.amount_untaxed,
            "amount_vat": self.amount_vat,
            "amount_total": self.amount_total,
            **{f: self._engine_value(f) for f in INVOICE_CONTEXT_FIELDS},
        }

    def _engine_value(self, fname):
        """Engine format: False becomes "" (text), None (date, selection) or 0.0."""
        value = self[fname]
        ftype = self._fields[fname].type
        if ftype == "boolean":
            return bool(value)
        if ftype == "float":
            return value or 0.0
        if ftype == "char":
            return (value or "").strip()
        return value or None

    @api.onchange("amount_untaxed")
    def _onchange_amount_untaxed(self):
        if self.amount_untaxed and not self.amount_vat:
            self.amount_vat = round(self.amount_untaxed * rates.get_rates()["vat_rate"])
        if self.amount_untaxed and not self.amount_total:
            self.amount_total = self.amount_untaxed + self.amount_vat

    @api.depends("supplier_name", "invoice_number")
    def _compute_display_name(self):
        for inv in self:
            inv.display_name = f"{inv.supplier_name or '?'} {inv.invoice_number or ''}".strip()

    def unlink(self):
        if any(inv.case_id.state == "closed" for inv in self):
            raise UserError(self.env._("The case is closed."))
        return super().unlink()

    def action_read_ai(self):
        """Pre-fill the invoice from the attached PDF or image (optional AI)."""
        self.ensure_one()
        self.check_access("write")
        content, filename = self._ai_file()
        answer = self._ai_call(
            ai_reader.read_invoice, content, filename, description=f"Invoice read: {filename}"
        )
        vals = self._ai_values(
            answer,
            {
                "supplier_name": "text",
                "supplier_niu": "text",
                "supplier_address": "text",
                "supplier_rccm": "text",
                "customer_name": "text",
                "customer_niu": "text",
                "dgi_reference": "text",
                "invoice_number": "text",
                "invoice_date": "date",
                "description": "text",
                "amount_untaxed": "number",
                "amount_vat": "number",
                "amount_total": "number",
            },
        )
        self.write({**vals, "source": "ai"})
        return True
