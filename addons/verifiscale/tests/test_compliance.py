import base64
import datetime

from odoo.exceptions import AccessError
from odoo.tests import tagged

from ..engine import invoice_checks, rates, reconciliations
from .common import VeriFiscaleCase
from .test_engine import EngineCase, balanced_tb, gl_line, tb_line

GOOD_INVOICE = {
    "id": 1,
    "supplier_name": "SOFAMAC SARL",
    "supplier_niu": "M041200012345A",
    "invoice_number": "F-2024-001",
    "invoice_date": datetime.date(2024, 5, 2),
    "description": "Ciment",
    "amount_untaxed": 1_000_000,
    "amount_vat": 192_500,
    "amount_total": 1_192_500,
    "supplier_address": "BP 123 Douala",
    "supplier_rccm": "RC/DLA/2010/B/1234",
    "customer_name": "SOCIETE ALPHA SARL",
    "customer_niu": "M041200012345A",
    "dgi_reference": "DGI-2024-000001",
}


@tagged("post_install", "-at_install", "verifiscale")
class TestComplianceEngine(EngineCase):
    def test_invoice_checks(self):
        r = rates.get_rates(2024)
        self.assertEqual(invoice_checks.check_invoice(GOOD_INVOICE, r), [])
        bad = {**GOOD_INVOICE, "id": 2, "supplier_niu": "", "amount_vat": 180_000}
        issues = invoice_checks.check_invoice(bad, r)
        self.assertIn("Supplier NIU missing", issues)
        self.assertTrue(any(i.startswith("Total") for i in issues))
        self.assertTrue(any(i.startswith("VAT") for i in issues))
        dup = {**GOOD_INVOICE, "id": 3}
        self.assertIn(
            "Duplicate invoice number for this supplier",
            invoice_checks.check_invoice(dup, r, [GOOD_INVOICE, dup]),
        )

    def test_invoice_controls_by_mention(self):
        """Each mention is reported under its catalogue code (F1, F2, F4, F5);
        the VAT impact is counted once, under the first control failed."""
        bad = {**GOOD_INVOICE, "supplier_niu": "", "description": "", "amount_total": 1}
        data = self.data()
        data.invoices = {2024: [bad]}
        found = self.codes(data, categories=["F"])
        self.assertEqual(set(found), {"F1", "F4", "F5"})
        self.assertEqual(found["F1"]["severity"], "critical")
        self.assertEqual(found["F1"]["impact"], 192_500)
        self.assertEqual(found["F4"]["impact"], 0)
        self.assertIn("VAT counted under F1", found["F5"]["evidence"])

    def test_tb_gl_reconciliation(self):
        tb = [tb_line("601000", cd=1000), tb_line("521000", cc=1000)]
        gl = [
            gl_line("2024-01-01", "601000", debit=900),
            gl_line("2024-01-01", "521000", credit=900),
        ]
        data = self.data(tb=tb, gl=gl)
        _a, _b, lines = reconciliations.reconcile(data, "tb_gl", 2024)
        count, total, _text = reconciliations.summary(lines)
        self.assertEqual(count, 2)
        self.assertEqual(
            {ln["label"][:6]: ln["value_a"] - ln["value_b"] for ln in lines},
            {"601000": 100, "521000": -100},
        )
        self.assertEqual(total, 0)

    def test_inventory(self):
        tb = balanced_tb() + [tb_line("311000", cd=700, od=1000), tb_line("603100", cd=300)]
        _a, _b, lines = reconciliations.reconcile(self.data(tb=tb), "inventory", 2024)
        self.assertEqual(
            lines, [{"key": "goods", "label": "Goods (31 / 6031)", "value_a": 700, "value_b": 700}]
        )

    def test_vat_monthly(self):
        gl = [
            gl_line("2024-03-15", "701000", credit=1_000_000),
            gl_line("2024-03-15", "443100", credit=192_500),
            gl_line("2024-03-15", "411000", debit=1_192_500),
        ]
        data = self.data(tb=balanced_tb(), gl=gl)
        data.returns = [
            {
                "tax_type": "tva",
                "period": datetime.date(2024, 3, 1),
                "base": 800_000,
                "tax_due": 154_000,
            }
        ]
        _a, _b, lines = reconciliations.reconcile(data, "vat", 2024)
        diffs = {ln["key"]: ln["value_a"] - ln["value_b"] for ln in lines}
        self.assertEqual(diffs, {"2024-03-base": -200_000, "2024-03-vat": -38_500})
        # Entered with its split: collected and deductible are compared apart.
        data.gl[2024] += [
            gl_line("2024-03-20", "445200", debit=50_000),
            gl_line("2024-03-20", "401000", credit=50_000),
        ]
        data.returns[0].update(
            tax_due=112_500, vat_collected=162_500, vat_deductible=50_000, vat_credit_forward=0
        )
        _a, _b, lines = reconciliations.reconcile(data, "vat", 2024)
        diffs = {ln["key"]: ln["value_a"] - ln["value_b"] for ln in lines}
        self.assertEqual(
            diffs,
            {"2024-03-base": -200_000, "2024-03-collected": -30_000, "2024-03-deductible": 0},
        )


@tagged("post_install", "-at_install", "verifiscale")
class TestCompliance(VeriFiscaleCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)])

    def _import(self, kind, text):
        wizard = (
            self.env["verifiscale.import.wizard"]
            .with_user(self.auditor_a)
            .create(
                {
                    "case_id": self.case.id,
                    "kind": kind,
                    "fiscal_year": 2024,
                    "file": base64.b64encode(text.encode()),
                    "filename": f"{kind}.csv",
                }
            )
        )
        wizard.action_read_file()
        wizard.balance_ack = True
        wizard.action_confirm()

    def test_returns_manual_path(self):
        """Story 10 without AI: attach the PDF and enter the return by hand."""
        Return = self.env["verifiscale.tax.return"].with_user(self.auditor_a)
        ret = Return.create(
            {
                "case_id": self.case.id,
                "tax_type": "tva",
                "document_kind": "dmm",
                "period": "2024-03-17",
                "base": 1_000_000,
                "tax_due": 192_500,
                "date_filed": "2024-04-20",
                "file": base64.b64encode(b"%PDF-1.4"),
                "filename": "dmm_mars.pdf",
            }
        )
        self.assertEqual(ret.period, datetime.date(2024, 3, 1))
        self.assertTrue(ret.late, "filed after the 15th of the next month")
        self.env["verifiscale.payment.proof"].with_user(self.auditor_a).create(
            {
                "case_id": self.case.id,
                "return_id": ret.id,
                "tax_type": "tva",
                "date": "2024-04-20",
                "amount": 150_000,
            }
        )
        self.assertEqual(ret.tax_paid, 150_000)
        self.assertEqual(ret.balance_due, 42_500)
        self.assertEqual(ret.source, "manual")

    def test_reconciliations_refresh(self):
        """Story 11: run, then refresh after a new upload."""
        self._import(
            "tb",
            "Compte;Intitulé;Mouvement débit;Mouvement crédit;Solde débit;"
            "Solde crédit\n601000;Achats;1000;0;1000;0\n521000;Banque;0;1000;0;1000\n",
        )
        self._import(
            "gl", "Date;Compte;Débit;Crédit\n05/01/2024;601000;900;0\n05/01/2024;521000;0;900\n"
        )
        self.case.with_user(self.auditor_a).action_run_reconciliations()
        rec = self.case.reconciliation_ids.filtered(lambda r: r.kind == "tb_gl")
        self.assertEqual(rec.state, "differences")
        self.assertEqual(rec.difference_count, 2)
        self._import(
            "gl", "Date;Compte;Débit;Crédit\n05/01/2024;601000;1000;0\n05/01/2024;521000;0;1000\n"
        )
        rec.with_user(self.auditor_a).action_refresh()
        self.assertEqual(rec.state, "ok")
        self.assertEqual(rec.difference_count, 0)

    def test_invoice_checks_and_finding(self):
        Invoice = self.env["verifiscale.supplier.invoice"].with_user(self.auditor_a)
        good = Invoice.create(
            {**{k: v for k, v in GOOD_INVOICE.items() if k != "id"}, "case_id": self.case.id}
        )
        self.assertEqual(good.check_state, "ok")
        bad = Invoice.create(
            {
                **{k: v for k, v in GOOD_INVOICE.items() if k != "id"},
                "case_id": self.case.id,
                "invoice_number": "F-2024-002",
                "supplier_niu": False,
            }
        )
        self.assertEqual(bad.check_state, "issues")
        self.assertIn("NIU missing", bad.issues)
        run = (
            self.env["verifiscale.control.run"].with_user(self.auditor_a)._execute(self.case, ["F"])
        )
        f1 = run.finding_ids.filtered(lambda f: f.code == "F1")
        self.assertEqual(len(f1), 1)
        self.assertEqual(f1.impact, 192_500)
        self.assertEqual(f1.control_id.code, "F1", "linked to the catalogue entry")
        self.assertEqual(f1.legal_ref, "CGI art. 150 (5)")

    def test_isolation(self):
        self.env["verifiscale.supplier.invoice"].with_user(self.auditor_a).create(
            {"case_id": self.case.id, "supplier_name": "X"}
        )
        Invoice = self.env["verifiscale.supplier.invoice"]
        self.assertFalse(Invoice.with_user(self.auditor_b).search([]))
        self.assertFalse(Invoice.with_user(self.auditor_a2).search([]))
        with self.assertRaises(AccessError):
            Invoice.with_user(self.auditor_a2).create({"case_id": self.case.id})
