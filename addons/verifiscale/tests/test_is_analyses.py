import base64
import io
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from ..engine import is_analyses
from ..services import beac_rates
from .common import VeriFiscaleCase
from .test_engine import EngineCase, balanced_tb, gl_line, tb_line


def pay(ref, date, expense, amount, cash="571000", label="", partner=""):
    lines = [
        gl_line(date, expense, debit=amount, ref=ref, label=label, journal="CAI"),
        gl_line(date, cash, credit=amount, ref=ref, label=label, journal="CAI"),
    ]
    for line in lines:
        line["partner"] = partner
    return lines


@tagged("post_install", "-at_install", "verifiscale")
class TestIsEngine(EngineCase):
    def lines(self, kind, **kw):
        data = self.data(tb=kw.pop("tb", balanced_tb()), gl=kw.pop("gl", []), fa=kw.pop("fa", None))
        for key, value in kw.items():
            setattr(data, key, value)
        return is_analyses.analyse(data, kind, 2024)

    def test_cash_payments_threshold(self):
        gl = (
            pay("P1", "2024-01-10", "605000", 99_999)
            + pay("P2", "2024-01-11", "605000", 100_000)
            + pay("P3", "2024-01-12", "521000", 500_000)
        )  # cash to bank: not an expense
        lines = self.lines("cash_payments", gl=gl)
        self.assertEqual(len(lines), 2, "99,999 is under the limit")
        by_amount = {line["amount"]: line for line in lines}
        self.assertEqual(by_amount[100_000]["verdict"], "add_back")
        self.assertEqual(by_amount[100_000]["add_back"], 100_000)
        self.assertEqual(by_amount[500_000]["verdict"], "ok")

    def test_small_equipment_threshold(self):
        gl = pay("S1", "2024-02-01", "605600", 499_999) + pay("S2", "2024-02-02", "605600", 500_000)
        lines = self.lines("small_equipment", gl=gl)
        self.assertEqual([line["amount"] for line in lines], [500_000])

    def test_donations(self):
        gl = pay(
            "D1", "2024-03-01", "658200", 30_000, cash="521000", partner="Orphelinat Espoir"
        ) + pay("D2", "2024-03-02", "658200", 20_000, cash="521000", partner="Club privé")
        donees = {is_analyses.normalise_name("ORPHELINAT ESPOIR"): True}
        lines = self.lines("donations", gl=gl, donees=donees)
        by_partner = {line["partner"]: line for line in lines}
        # Turnover 10 M × 0.5 % = 50,000 limit: the approved 30,000 is within it.
        self.assertEqual(by_partner["Orphelinat Espoir"]["verdict"], "ok")
        self.assertEqual(by_partner["Club privé"]["add_back"], 20_000)
        gl += pay("D3", "2024-03-03", "658200", 40_000, cash="521000", partner="Orphelinat Espoir")
        lines = self.lines("donations", gl=gl, donees=donees)
        self.assertEqual(is_analyses.total_add_back(lines), 20_000 + 20_000, "70,000 − 50,000")

    def test_insurance(self):
        gl = pay(
            "I1", "2024-04-01", "625000", 300_000, cash="521000", partner="Assureur Agréé SA"
        ) + pay("I2", "2024-04-02", "625000", 100_000, cash="521000", partner="Offshore Re")
        lines = self.lines(
            "insurance", gl=gl, insurers={is_analyses.normalise_name("ASSUREUR AGREE")}
        )
        self.assertEqual(is_analyses.total_add_back(lines), 100_000)

    def test_shareholder_interest(self):
        tb = balanced_tb() + [
            tb_line("462100", cc=10_000_000, oc=10_000_000),
            tb_line("521100", cd=10_000_000, od=10_000_000),
        ]
        gl = pay("H1", "2024-12-31", "674100", 800_000, cash="462100")
        lines = self.lines("shareholder_interest", tb=tb, gl=gl, beac_rates={2024: 0.035})
        # 10 M × (3.5 % + 2 %) = 550,000 allowed → 250,000 added back
        self.assertEqual(is_analyses.total_add_back(lines), 250_000)

    def test_depreciation(self):
        fa = [
            {
                "asset_code": "T1",
                "name": "Truck",
                "account_code": "245100",
                "acquisition_date": None,
                "gross_value": 10_000_000,
                "depreciation_rate": 30,
                "depreciation_year": 3_000_000,
                "accumulated_depreciation": 3_000_000,
                "net_value": 7_000_000,
            }
        ]
        lines = self.lines("depreciation", fa=fa)
        # "Truck" is a heavy vehicle (20 %), whatever its account: 3 M − 2 M
        self.assertEqual(lines[0]["add_back"], 1_000_000)
        self.assertEqual(lines[0]["key"], "fa|T1")


@tagged("post_install", "-at_install", "verifiscale")
class TestIsAnalyses(VeriFiscaleCase):
    """Spec story 9, as a restricted auditor."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)])
        import openpyxl  # noqa: PLC0415

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append(["Date", "Journal", "Pièce", "Compte", "Libellé", "Tiers", "Débit", "Crédit"])
        rows = [
            ("2024-01-10", "CAI", "P1", "605000", "Carburant", "", 150_000, 0),
            ("2024-01-10", "CAI", "P1", "571000", "Carburant", "", 0, 150_000),
            ("2024-01-11", "CAI", "P2", "605000", "Fournitures", "", 250_000, 0),
            ("2024-01-11", "CAI", "P2", "571000", "Fournitures", "", 0, 250_000),
        ]
        for row in rows:
            sheet.append(row)
        buffer = io.BytesIO()
        workbook.save(buffer)
        wizard = (
            cls.env["verifiscale.import.wizard"]
            .with_user(cls.auditor_a)
            .create(
                {
                    "case_id": cls.case.id,
                    "kind": "gl",
                    "fiscal_year": 2024,
                    "file": base64.b64encode(buffer.getvalue()),
                    "filename": "gl.xlsx",
                }
            )
        )
        wizard.action_read_file()
        wizard.action_confirm()

    def _analysis(self):
        self.case.with_user(self.auditor_a).action_compute_is_analyses()
        return self.case.is_analysis_ids.filtered(lambda a: a.kind == "cash_payments")

    def test_compute_and_override(self):
        analysis = self._analysis().with_user(self.auditor_a)
        self.assertEqual(analysis.line_count, 2)
        self.assertEqual(analysis.total_add_back, 400_000)
        line = analysis.line_ids.filtered(lambda line: line.amount == 250_000)
        with self.assertRaises(ValidationError):
            line.write({"override": True, "override_verdict": "ok"})
        line.write(
            {
                "override": True,
                "override_verdict": "ok",
                "override_reason": "Paid by bank transfer, cash entry misposted",
            }
        )
        self.assertEqual(line.final_add_back, 0)
        self.assertEqual(analysis.total_add_back, 150_000, "the amount to add back updates")
        self.assertEqual(line.overridden_by, self.auditor_a)
        self.assertEqual(self.case._is_add_backs_by_year(), {2024: 150_000})
        log = self.env["verifiscale.audit.log"].search([("event", "=", "override")])
        self.assertIn("Paid by bank transfer", log.description)
        # Recomputing keeps the override on the unchanged line.
        analysis.action_recompute()
        self.assertTrue(line.exists() and line.override)
        self.assertEqual(analysis.total_add_back, 150_000)

    def test_computed_fields_are_protected(self):
        line = self._analysis().with_user(self.auditor_a).line_ids[:1]
        with self.assertRaises(UserError):
            line.write({"amount": 1})
        with self.assertRaises(UserError):
            line.unlink()

    def test_add_backs_feed_control_c01(self):
        self._analysis()
        run = (
            self.env["verifiscale.control.run"].with_user(self.auditor_a)._execute(self.case, ["C"])
        )
        self.assertTrue(run)  # no TB, so C1 is skipped but the run is recorded
        self.assertIn("C1", run.skipped)

    def test_isolation(self):
        self._analysis()
        Analysis = self.env["verifiscale.is.analysis"]
        self.assertFalse(Analysis.with_user(self.auditor_b).search([]))
        self.assertFalse(
            self.env["verifiscale.is.analysis.line"].with_user(self.auditor_a2).search([])
        )

    def test_registries(self):
        insurer = (
            self.env["verifiscale.insurer"]
            .with_user(self.admin_a)
            .create({"name": "Assureur Agréé SA"})
        )
        self.assertTrue(insurer.with_user(self.auditor_b).read(["name"]), "shared registry")
        with self.assertRaises(AccessError):
            insurer.with_user(self.auditor_a).write({"name": "X"})


@tagged("post_install", "-at_install", "verifiscale")
class TestBeacRate(VeriFiscaleCase):
    def test_parse(self):
        html = "<td>TIAO</td><td>Taux</td><td>3,50 %</td>"
        self.assertEqual(beac_rates.parse_rate(html), 3.5)
        html = "<p>Taux d'Intérêt des Appels d'Offres : 5 %</p>"
        self.assertEqual(beac_rates.parse_rate(html), 5.0)
        with self.assertRaises(beac_rates.FetchError):
            beac_rates.parse_rate("TIAO " + "x" * 200 + " 4,75 %")
        with self.assertRaises(beac_rates.FetchError):
            beac_rates.parse_rate("<p>nothing here</p>")

    def test_cron_success_and_failure(self):
        Rate = self.env["verifiscale.beac.rate"]
        with patch.object(beac_rates, "fetch_rate", return_value=3.25):
            self.assertTrue(Rate._cron_fetch())
        self.assertEqual(Rate.search([], limit=1).rate, 3.25)
        self.assertEqual(Rate._rate_at("2999-12-31"), 0.0325)
        with patch.object(beac_rates, "fetch_rate", side_effect=beac_rates.FetchError("down")):
            self.assertFalse(Rate._cron_fetch())
        last = Rate.search([], limit=1)
        self.assertEqual(last.rate, 3.25, "the last known rate is kept")
        self.assertTrue(last.activity_ids, "admins are warned")
