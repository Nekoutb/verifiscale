import base64
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..services import ai_reader
from .common import VeriFiscaleCase

PDF = base64.b64encode(b"%PDF-1.4 test")


@tagged("post_install", "-at_install", "verifiscale")
class TestAIReader(VeriFiscaleCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)])

    def _enable(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("verifiscale.ai_enabled", "True")
        icp.set_param("verifiscale.ai_api_key", "test-key")

    def _logs(self, record):
        return self.env["verifiscale.audit.log"].search(
            [("event", "=", "ai"), ("res_model", "=", record._name), ("res_id", "=", record.id)]
        )

    def test_off_by_default(self):
        """With AI off nothing is sent; the manual path stays available."""
        ret = (
            self.env["verifiscale.tax.return"]
            .with_user(self.auditor_a)
            .create({"case_id": self.case.id, "period": "2024-03-01", "file": PDF})
        )
        self.assertFalse(ret.ai_available)
        with patch.object(ai_reader, "_call") as call, self.assertRaises(UserError):
            ret.action_read_ai()
        call.assert_not_called()

    def test_read_return(self):
        self._enable()
        ret = (
            self.env["verifiscale.tax.return"]
            .with_user(self.auditor_a)
            .create(
                {
                    "case_id": self.case.id,
                    "period": "2024-01-01",
                    "file": PDF,
                    "filename": "dmm.pdf",
                }
            )
        )
        self.assertTrue(ret.ai_available)
        answer = {
            "tax_type": "tva",
            "document_kind": "dmm",
            "period": "2024-03-17",
            "base": 1_000_000,
            "tax_due": 192_500,
            "date_filed": "2024-04-10",
            "reference": "",
        }
        with patch.object(ai_reader, "_call", return_value=answer) as call:
            ret.action_read_ai()
        cfg, content, _schema = call.call_args.args
        self.assertEqual(cfg["model"], ai_reader.DEFAULT_MODEL)
        self.assertEqual(content[0]["type"], "document")
        self.assertEqual(str(ret.period), "2024-03-01")
        self.assertEqual(ret.document_kind, "dmm")
        self.assertEqual(ret.tax_due, 192_500)
        self.assertEqual(ret.source, "ai")
        self.assertFalse(ret.late)
        self.assertEqual(len(self._logs(ret)), 1)

    def test_read_invoice(self):
        self._enable()
        inv = (
            self.env["verifiscale.supplier.invoice"]
            .with_user(self.auditor_a)
            .create({"case_id": self.case.id, "file": PDF, "filename": "f.pdf"})
        )
        answer = {
            "supplier_name": "SOFAMAC SARL",
            "supplier_niu": "M041200012345A",
            "invoice_number": "F-1",
            "invoice_date": "2024-05-02",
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
        with patch.object(ai_reader, "_call", return_value=answer):
            inv.action_read_ai()
        self.assertEqual(inv.check_state, "ok")
        self.assertEqual(inv.source, "ai")

    def test_error_is_user_error(self):
        self._enable()
        inv = (
            self.env["verifiscale.supplier.invoice"]
            .with_user(self.auditor_a)
            .create({"case_id": self.case.id, "file": PDF, "filename": "f.pdf"})
        )
        with (
            patch.object(ai_reader, "_call", side_effect=ai_reader.AIError("busy")),
            self.assertRaisesRegex(UserError, "busy"),
        ):
            inv.action_read_ai()
        self.assertEqual(inv.source, "manual")

    def test_suggest_mapping(self):
        self._enable()
        text = "Cpt;Libellé;D;C;SD;SC\n601000;Achats;1000;0;1000;0\n521000;Banque;0;1000;0;1000\n"
        wizard = (
            self.env["verifiscale.import.wizard"]
            .with_user(self.auditor_a)
            .create(
                {
                    "case_id": self.case.id,
                    "kind": "tb",
                    "fiscal_year": 2024,
                    "file": base64.b64encode(text.encode()),
                    "filename": "tb.csv",
                }
            )
        )
        wizard.action_read_file()
        answer = {
            "columns": [
                {"index": 0, "field": "account_code"},
                {"index": 1, "field": "account_name"},
                {"index": 2, "field": "period_debit"},
                {"index": 3, "field": "period_credit"},
                {"index": 4, "field": "closing_debit"},
                {"index": 5, "field": "closing_debit"},  # duplicate: ignored
                {"index": 9, "field": "date"},  # unknown column: ignored
            ]
        }
        with patch.object(ai_reader, "_call", return_value=answer):
            wizard.action_suggest_ai()
        self.assertEqual(
            [c.field for c in wizard.column_ids],
            [
                "account_code",
                "account_name",
                "period_debit",
                "period_credit",
                "closing_debit",
                False,
            ],
        )
        self.assertEqual(len(self._logs(self.case)), 1)

    def test_document_block(self):
        self.assertEqual(ai_reader._document_block(b"%PDF-1.7", "x")["type"], "document")
        self.assertEqual(ai_reader._document_block(b"\x89PNG", "scan.PNG")["type"], "image")
        with self.assertRaises(ai_reader.AIError):
            ai_reader._document_block(b"hello", "notes.txt")
        self.assertEqual(ai_reader.clean_date("2024-03-01T00:00"), "2024-03-01")
        self.assertFalse(ai_reader.clean_date("March 2024"))
