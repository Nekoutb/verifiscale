"""Facts captured by hand for the controls: shareholders, landlords, patente
rate, expatriate status of the payroll register and sector benchmarks."""

import base64

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from ..engine import core
from ..services import controls_runner
from ..services import import_readers as R
from .common import VeriFiscaleCase
from .test_engine import tb_line

PAYROLL_CSV = """Matricule;Nom et prénom;Mois;Salaire brut;IRPP;Expatrié
M01;NGO Paul;01/2024;500 000;42 350;Non
M02;DUPONT Jean;01/2024;2 000 000;400 000;Oui
M03;ABA Marie;01/2024;300 000;14 000;
"""


@tagged("post_install", "-at_install", "verifiscale")
class TestCapture(VeriFiscaleCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case_a = cls._case(cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)])
        cls.case_b = cls._case(cls.taxpayer_b, auditor_ids=[(6, 0, cls.auditor_b.ids)])

    def data(self, case, user):
        return controls_runner.build_case_data(case.with_user(user))

    # ------------------------------------------------- shareholders, landlords
    def test_auditor_records_shareholders_and_landlords(self):
        taxpayer = self.taxpayer_a.with_user(self.auditor_a)
        taxpayer.write(
            {
                "shareholder_ids": [
                    (0, 0, {"name": "KAMGA Paul", "percentage": 60, "niu": " p012345678901q "}),
                    (0, 0, {"name": "FOTSO SARL", "percentage": 15.5, "kind": "company"}),
                ],
                "patente_class": "Classe 3",
                "patente_rate": 0.283,
            }
        )
        landlord = (
            self.env["verifiscale.taxpayer.landlord"]
            .with_user(self.auditor_a)
            .create({"taxpayer_id": taxpayer.id, "name": "SCI Bonanjo", "status": "other"})
        )
        self.assertEqual(landlord.company_id, self.company_a)
        self.assertEqual(landlord.withholding_rate, 0.10)
        self.assertEqual(taxpayer.shareholder_ids[0].niu, "P012345678901Q", "NIU normalised")
        self.assertEqual(taxpayer.shareholder_ids.mapped("company_id"), self.company_a)

        captured = self.data(self.case_a, self.auditor_a).taxpayer
        self.assertEqual(
            captured["shareholders"],
            [
                {
                    "name": "KAMGA Paul",
                    "percentage": 60,
                    "kind": "individual",
                    "niu": "P012345678901Q",
                    "tax_haven": False,
                },
                {
                    "name": "FOTSO SARL",
                    "percentage": 15.5,
                    "kind": "company",
                    "niu": "",
                    "tax_haven": False,
                },
            ],
        )
        self.assertEqual(
            captured["landlords"], [{"name": "SCI Bonanjo", "status": "other", "niu": ""}]
        )
        self.assertAlmostEqual(captured["patente_rate"], 0.00283)
        self.assertEqual(captured["patente_class"], "Classe 3")
        self.assertEqual(captured["name"], "SOCIETE ALPHA SARL", "the other keys are kept")

        # An auditor corrects and removes lines of the taxpayer form.
        taxpayer.shareholder_ids[1].percentage = 40
        taxpayer.shareholder_ids[1].unlink()
        landlord.unlink()
        captured = self.data(self.case_a, self.auditor_a).taxpayer
        self.assertEqual(len(captured["shareholders"]), 1)
        self.assertEqual(captured["landlords"], [])

    def test_taxpayer_form(self):
        """The tabs of the taxpayer form, filled in by an auditor."""
        with Form(self.taxpayer_a.with_user(self.auditor_a)) as form:
            with form.shareholder_ids.new() as line:
                line.name = "KAMGA Paul"
                line.percentage = 60
            with form.landlord_ids.new() as line:
                line.name = "SCI Bonanjo"
                line.status = "exempt"
                self.assertEqual(line.withholding_rate, 0.0)
            form.patente_class = "Classe 3"
            form.patente_rate = 0.283
        self.assertEqual(self.taxpayer_a.shareholder_ids.kind, "individual")
        self.assertEqual(self.taxpayer_a.shareholder_ids.percentage, 60)
        self.assertEqual(self.taxpayer_a.landlord_ids.status, "exempt")
        self.assertEqual(self.taxpayer_a.patente_rate, 0.283)

    def test_nothing_captured(self):
        """An empty taxpayer gives empty values: the controls keep their fallback."""
        data = self.data(self.case_a, self.auditor_a)
        self.assertEqual(data.taxpayer["shareholders"], [])
        self.assertEqual(data.taxpayer["landlords"], [])
        self.assertFalse(data.taxpayer["patente_rate"])
        self.assertNotIn("sector_margin_benchmarks", data.rates)
        self.assertNotIn("sector_tax_effort_benchmarks", data.rates)

    def test_holdings_are_checked(self):
        Shareholder = self.env["verifiscale.taxpayer.shareholder"].with_user(self.auditor_a)
        Shareholder.create({"taxpayer_id": self.taxpayer_a.id, "name": "A", "percentage": 70})
        with self.assertRaises(ValidationError):
            Shareholder.create({"taxpayer_id": self.taxpayer_a.id, "name": "B", "percentage": 40})
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            Shareholder.create({"taxpayer_id": self.taxpayer_a.id, "name": "C", "percentage": 0})

    def test_isolation_between_companies(self):
        shareholder = self.env["verifiscale.taxpayer.shareholder"].create(
            {"taxpayer_id": self.taxpayer_a.id, "name": "KAMGA Paul", "percentage": 60}
        )
        landlord = self.env["verifiscale.taxpayer.landlord"].create(
            {"taxpayer_id": self.taxpayer_a.id, "name": "SCI Bonanjo", "status": "other"}
        )
        for record, vals in ((shareholder, {"percentage": 5}), (landlord, {"status": "other"})):
            as_b = record.with_user(self.auditor_b)
            self.assertFalse(as_b.search([("id", "=", record.id)]), record._name)
            with self.assertRaises(AccessError):
                as_b.read(["name"])
            with self.assertRaises(AccessError):
                as_b.write({"name": "hijacked"})
            with self.assertRaises(AccessError):
                as_b.unlink()
            with self.assertRaises(AccessError):
                as_b.create({"taxpayer_id": self.taxpayer_a.id, "name": "Intruder", **vals})
        captured = self.data(self.case_b, self.auditor_b).taxpayer
        self.assertEqual(captured["shareholders"], [])
        self.assertEqual(captured["landlords"], [])

    # ------------------------------------------------------ sector benchmarks
    def test_sector_benchmarks(self):
        Benchmark = self.env["verifiscale.sector.benchmark"]
        with self.assertRaises(AccessError):
            Benchmark.with_user(self.auditor_a).create({"sector": "Commerce"})
        as_admin = Benchmark.with_user(self.admin_a)
        commerce = as_admin.create(
            {"sector": "Commerce", "margin_min": 10, "margin_max": 35, "tax_effort_min": 5}
        )
        self.assertEqual(commerce.company_id, self.company_a)
        as_admin.create({"sector": "Bâtiment", "margin_min": 15, "margin_max": 40})
        Benchmark.create({"sector": "Commerce", "margin_max": 90, "company_id": self.company_b.id})
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            as_admin.create({"sector": "Industrie", "margin_min": 50, "margin_max": 20})

        self.taxpayer_a.sector = "Commerce général"
        rates = self.data(self.case_a, self.auditor_a).rates
        self.assertEqual(rates["sector_margin_benchmarks"], {"Commerce": (0.10, 0.35)})
        self.assertEqual(rates["sector_tax_effort_benchmarks"], {"Commerce": 0.05})

        # Accents and case are ignored; a figure left empty gives no rate key.
        self.taxpayer_a.sector = "BATIMENT ET TRAVAUX PUBLICS"
        data = self.data(self.case_a, self.auditor_a)
        self.assertEqual(
            data.rates["sector_margin_benchmarks"], {"BATIMENT ET TRAVAUX PUBLICS": (0.15, 0.40)}
        )
        self.assertNotIn("sector_tax_effort_benchmarks", data.rates)
        # G3 reads it: a 50 % margin on goods is outside 15 %-40 %.
        data.tb[2024] = [tb_line("701000", cc=10_000_000), tb_line("601000", cd=5_000_000)]
        findings, _skipped = core.run(data, codes=["G3"])
        self.assertEqual(len(findings), 1)
        self.assertIn("15%-40%", findings[0]["evidence"])

        # No benchmark for the sector, and none taken from another company.
        self.taxpayer_a.sector = "Transport"
        self.assertNotIn("sector_margin_benchmarks", self.data(self.case_a, self.auditor_a).rates)
        self.taxpayer_b.sector = "Commerce"
        rates = self.data(self.case_b, self.auditor_b).rates
        self.assertEqual(rates["sector_margin_benchmarks"], {"Commerce": (0.0, 0.90)})
        self.assertNotIn("sector_tax_effort_benchmarks", rates)
        self.assertNotIn(commerce, Benchmark.with_user(self.auditor_b).search([]))

    # ------------------------------------------------- expatriates (payroll)
    def test_reader_expatriate_column(self):
        for value in ("Oui", "yes", "X", "1", 1, True, "Expatrié", "Française", "1.0"):
            self.assertTrue(R.parse_expatriate(value), value)
        for value in ("", None, "Non", "no", "0", 0, False, "Camerounaise", "CMR", "-", "0.0"):
            self.assertFalse(R.parse_expatriate(value), value)
        for header in ("Expatrié", "Statut expatrié", "Nationalité", "Expatriate", "Nationality"):
            mapping = R.guess_mapping(["Nom", "Mois", "Salaire brut", header], "payroll")
            self.assertEqual(mapping[3], "expatriate", header)
        headers, rows = R.read_table(PAYROLL_CSV.encode("utf-8"), "paie.csv")
        records, errors = R.convert_rows(rows, R.guess_mapping(headers, "payroll"), "payroll")
        self.assertFalse(errors)
        self.assertEqual([r["expatriate"] for r in records], [False, True, False])

    def test_expatriates_reach_the_engine(self):
        wizard = (
            self.env["verifiscale.import.wizard"]
            .with_user(self.auditor_a)
            .with_company(self.company_a)
            .create(
                {
                    "case_id": self.case_a.id,
                    "kind": "payroll",
                    "fiscal_year": 2024,
                    "file": base64.b64encode(PAYROLL_CSV.encode("utf-8")),
                    "filename": "livre_de_paie.csv",
                }
            )
        )
        wizard.action_read_file()
        self.assertFalse(wizard.problems)
        self.assertIn("expatriate", wizard.column_ids.mapped("field"))
        dataset = (
            self.env["verifiscale.dataset"]
            .with_user(self.auditor_a)
            .browse(wizard.action_confirm()["res_id"])
        )
        self.assertEqual(
            dataset.payroll_line_ids.filtered("expatriate").mapped("employee_name"),
            ["DUPONT Jean"],
        )
        lines = self.data(self.case_a, self.auditor_a).payroll[2024]
        expatriates = [r for r in lines if r["expatriate"]]
        self.assertEqual([r["employee_name"] for r in expatriates], ["DUPONT Jean"])
        self.assertEqual(expatriates[0]["gross_salary"], 2_000_000)
