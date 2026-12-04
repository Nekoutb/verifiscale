import base64
import io
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import BaseCase, tagged

from ..services import import_readers as R
from .common import VeriFiscaleCase

TB_CSV = """Balance générale au 31/12/2024;;;;;;
N° compte;Intitulé du compte;Solde initial débit;Solde initial crédit;\
Mouvement débit;Mouvement crédit;Solde débit;Solde crédit
101000;Capital social;0;10 000 000;0;0;0;10 000 000
521000;Banque SGC;2 500 000;0;12 000 000;9 000 000;5 500 000;0
571000;Caisse;500 000;0;3 000 000;2 800 000;700 000;0
401100;Fournisseurs;0;1 000 000;4 000 000;5 200 000;0;2 200 000
601000;Achats de marchandises;0;0;5 000 000;0;5 000 000;0
701000;Ventes de marchandises;0;0;0;9 000 000;0;9 000 000
411100;Clients;8 000 000;0;9 000 000;7 000 000;10 000 000;0
;Total classe 1;;;;;;
"""

FA_CSV = """Code;Désignation;Compte;Date acquisition;Valeur brute;Taux;Dotation;\
Amortissements cumulés
IMM01;Camion Renault;245100;15/03/2022;30 000 000;25;7 500 000;20 000 000
IMM02;Terrain Bonaberi;221000;01/01/2020;50 000 000;0;0;0
"""


def _b64(text):
    return base64.b64encode(text.encode("utf-8"))


def _gl_xlsx(rows):
    import openpyxl  # noqa: PLC0415

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["Date", "Journal", "N° pièce", "Compte", "Libellé", "Tiers", "Débit", "Crédit"])
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return base64.b64encode(buffer.getvalue())


GL_ROWS = [
    ("2024-01-05", "ACH", "P001", "601000", "Achat marchandises", "SOFAMAC", 1_000_000, 0),
    ("2024-01-05", "ACH", "P001", "401100", "Achat marchandises", "SOFAMAC", 0, 1_000_000),
    ("2024-02-10", "CAI", "P002", "605000", "Carburant", "", 150_000, 0),
    ("2024-02-10", "CAI", "P002", "571000", "Carburant", "", 0, 150_000),
]


@tagged("post_install", "-at_install", "verifiscale")
class TestReaders(BaseCase):
    """Reader functions on sample data, no database."""

    def test_parse_number(self):
        self.assertEqual(R.parse_number("1 234 567,89"), 1234567.89)
        self.assertEqual(R.parse_number("1 234 567"), 1234567)
        self.assertEqual(R.parse_number("1,234,567.50"), 1234567.5)
        self.assertEqual(R.parse_number("(1 000)"), -1000)
        self.assertEqual(R.parse_number("1000-"), -1000)
        self.assertIsNone(R.parse_number(""))
        self.assertIsNone(R.parse_number(" - "))
        with self.assertRaises(ValueError):
            R.parse_number("abc")

    def test_parse_date(self):
        import datetime  # noqa: PLC0415

        self.assertEqual(R.parse_date("31/12/2024"), datetime.date(2024, 12, 31))
        self.assertEqual(R.parse_date("2024-12-31"), datetime.date(2024, 12, 31))
        self.assertEqual(R.parse_date(45657), datetime.date(2024, 12, 31))

    def test_read_csv_finds_header_and_mapping(self):
        headers, rows = R.read_table(TB_CSV.encode("cp1252"), "balance.csv")
        self.assertEqual(headers[0], "N° compte")
        mapping = R.guess_mapping(headers, "tb")
        self.assertEqual(
            mapping,
            {
                0: "account_code",
                1: "account_name",
                2: "opening_debit",
                3: "opening_credit",
                4: "period_debit",
                5: "period_credit",
                6: "closing_debit",
                7: "closing_credit",
            },
        )
        records, errors = R.convert_rows(rows, mapping, "tb")
        self.assertFalse(errors)
        self.assertEqual(len(records), 7, "the total row is skipped")
        totals = R.compute_totals(records, "tb")
        self.assertEqual(totals["debit"], 21_200_000)
        self.assertEqual(totals["credit"], 21_200_000)
        self.assertTrue(totals["balanced"])

    def test_signed_balance_column(self):
        headers = ["Compte", "Intitulé", "Solde"]
        rows = [["401", "Fournisseurs", "-1 500"], ["521", "Banque", "1 500"]]
        mapping = R.guess_mapping(headers, "tb")
        self.assertEqual(mapping[2], "closing_balance")
        records, _errors = R.convert_rows(rows, mapping, "tb")
        self.assertEqual(records[0]["closing_credit"], 1500)
        self.assertEqual(records[1]["closing_debit"], 1500)

    def test_missing_required(self):
        self.assertIn("account_code", R.missing_required({1: "account_name"}, "tb"))
        self.assertEqual(R.missing_required({0: "date", 1: "account_code", 2: "amount"}, "gl"), [])

    def test_xlsx(self):
        content = base64.b64decode(_gl_xlsx(GL_ROWS))
        headers, rows = R.read_table(content, "gl.xlsx")
        mapping = R.guess_mapping(headers, "gl")
        self.assertEqual(
            sorted(mapping.values()),
            sorted(
                [
                    "date",
                    "journal",
                    "entry_ref",
                    "account_code",
                    "label",
                    "partner",
                    "debit",
                    "credit",
                ]
            ),
        )
        records, errors = R.convert_rows(rows, mapping, "gl")
        self.assertFalse(errors)
        self.assertEqual(R.compute_totals(records, "gl")["debit"], 1_150_000)


@tagged("post_install", "-at_install", "verifiscale")
class TestImportWizard(VeriFiscaleCase):
    """Spec story 7, run as a restricted auditor."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)])

    def _wizard(self, kind, content, filename, user=None):
        return (
            self.env["verifiscale.import.wizard"]
            .with_user(user or self.auditor_a)
            .with_company(self.company_a)
            .create(
                {
                    "case_id": self.case.id,
                    "kind": kind,
                    "fiscal_year": 2024,
                    "file": content,
                    "filename": filename,
                }
            )
        )

    def _import(self, kind, content, filename, ack=False):
        wizard = self._wizard(kind, content, filename)
        wizard.action_read_file()
        if ack:
            wizard.balance_ack = True
        action = wizard.action_confirm()
        return self.env["verifiscale.dataset"].with_user(self.auditor_a).browse(action["res_id"])

    def test_trial_balance(self):
        wizard = self._wizard("tb", _b64(TB_CSV), "balance.csv")
        wizard.action_read_file()
        self.assertEqual(wizard.step, "mapping")
        self.assertEqual(len(wizard.column_ids), 8)
        self.assertEqual(wizard.row_count, 7)
        self.assertTrue(wizard.balanced)
        self.assertIn("Banque SGC", wizard.preview)
        dataset = (
            self.env["verifiscale.dataset"]
            .with_user(self.auditor_a)
            .browse(wizard.action_confirm()["res_id"])
        )
        self.assertEqual(dataset.state, "done")
        self.assertEqual(dataset.line_count, 7)
        self.assertEqual(dataset.total_debit, 21_200_000)
        lines = dataset.tb_line_ids
        self.assertEqual(len(lines), 7)
        bank = lines.filtered(lambda line: line.account_code == "521000")
        self.assertEqual(bank.closing_debit, 5_500_000)
        self.assertEqual(bank.company_id, self.company_a)
        log = self.env["verifiscale.audit.log"].search(
            [("res_model", "=", "verifiscale.dataset"), ("res_id", "=", dataset.id)]
        )
        self.assertEqual(log.event, "import")

    def test_unbalanced_needs_acknowledgement(self):
        unbalanced = TB_CSV.replace("5 500 000;0", "5 600 000;0")
        wizard = self._wizard("tb", _b64(unbalanced), "balance.csv")
        wizard.action_read_file()
        self.assertFalse(wizard.balanced)
        self.assertEqual(wizard.difference, 100_000)
        with self.assertRaisesRegex(UserError, "not balanced"):
            wizard.action_confirm()
        wizard.balance_ack = True
        dataset = self.env["verifiscale.dataset"].browse(wizard.action_confirm()["res_id"])
        self.assertTrue(dataset.balance_ack)
        self.assertFalse(dataset.balanced)

    def test_mapping_can_be_adjusted(self):
        wizard = self._wizard("tb", _b64(TB_CSV), "balance.csv")
        wizard.action_read_file()
        wizard.column_ids.filtered(lambda c: c.field == "account_code").field = False
        wizard.action_check()
        self.assertIn("Required columns not mapped", wizard.problems)
        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_reimport_replaces(self):
        first = self._import("tb", _b64(TB_CSV), "balance.csv")
        second = self._import("tb", _b64(TB_CSV), "balance_v2.csv")
        self.assertEqual(first.state, "replaced")
        self.assertEqual(len(first.tb_line_ids), 0)
        self.assertEqual(second.state, "done")
        self.assertEqual(self.case.dataset_count, 1)
        self.assertEqual(
            self.env["verifiscale.tb.line"].search_count([("case_id", "=", self.case.id)]), 7
        )

    def test_general_ledger_xlsx(self):
        dataset = self._import("gl", _gl_xlsx(GL_ROWS), "grand_livre.xlsx")
        self.assertEqual(dataset.line_count, 4)
        self.assertTrue(dataset.balanced)
        fuel = dataset.gl_line_ids.filtered(lambda line: line.account_code == "605000")
        self.assertEqual(fuel.debit, 150_000)
        self.assertEqual(str(fuel.date), "2024-02-10")
        self.assertEqual(fuel.journal, "CAI")

    def test_fixed_assets(self):
        dataset = self._import("fa", _b64(FA_CSV), "immobilisations.csv")
        self.assertEqual(dataset.line_count, 2)
        truck = dataset.fa_line_ids.filtered(lambda line: line.asset_code == "IMM01")
        self.assertEqual(truck.net_value, 10_000_000)
        self.assertEqual(dataset.total_debit, 80_000_000)

    def test_document_kind(self):
        wizard = self._wizard("contract", _b64("pdf"), "statuts.pdf")
        dataset = self.env["verifiscale.dataset"].browse(wizard.action_read_file()["res_id"])
        self.assertEqual(dataset.kind, "contract")
        self.assertFalse(dataset.has_lines)

    def test_fiscal_year_must_belong_to_case(self):
        wizard = self._wizard("tb", _b64(TB_CSV), "balance.csv")
        wizard.fiscal_year = 2020
        with self.assertRaisesRegex(UserError, "fiscal year"):
            wizard.action_read_file()

    def test_background_import(self):
        with patch("odoo.addons.verifiscale.wizard.verifiscale_import_wizard.SYNC_ROW_LIMIT", 3):
            dataset = self._import("tb", _b64(TB_CSV), "balance.csv")
        self.assertEqual(dataset.state, "queued")
        self.assertFalse(dataset.tb_line_ids)
        self.env["verifiscale.dataset"]._cron_process_queued()
        self.assertEqual(dataset.state, "done")
        self.assertEqual(len(dataset.tb_line_ids), 7)

    def test_isolation(self):
        dataset = self._import("tb", _b64(TB_CSV), "balance.csv")
        Dataset = self.env["verifiscale.dataset"].with_user(self.auditor_b)
        self.assertFalse(Dataset.search([("id", "=", dataset.id)]))
        with self.assertRaises(AccessError):
            Dataset.browse(dataset.id).read(["name"])
        Lines = self.env["verifiscale.tb.line"].with_user(self.auditor_b)
        self.assertFalse(Lines.search([("dataset_id", "=", dataset.id)]))
        # An auditor of the same company outside the case and brigade is refused too.
        self.assertFalse(
            self.env["verifiscale.tb.line"]
            .with_user(self.auditor_a2)
            .search([("dataset_id", "=", dataset.id)])
        )
        with self.assertRaises(AccessError):
            self._wizard("tb", _b64(TB_CSV), "balance.csv", user=self.auditor_b).action_read_file()
