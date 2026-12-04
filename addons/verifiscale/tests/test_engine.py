"""Control functions on sample data, without a database (spec test entry point 1)."""

import datetime

from odoo.tests import BaseCase, tagged

from ..engine import core, rates


def tb_line(code, cd=0.0, cc=0.0, od=0.0, oc=0.0, pd=None, pc=None, name=""):
    # Movements default to closing − opening so that A03 holds.
    if pd is None and pc is None:
        net = (cd - cc) - (od - oc)
        pd, pc = max(net, 0.0), max(-net, 0.0)
    return {
        "account_code": code,
        "account_name": name,
        "opening_debit": od,
        "opening_credit": oc,
        "period_debit": pd or 0.0,
        "period_credit": pc or 0.0,
        "closing_debit": cd,
        "closing_credit": cc,
    }


def gl_line(date, code, debit=0.0, credit=0.0, label="", ref="", journal="OD"):
    return {
        "date": datetime.date.fromisoformat(date),
        "journal": journal,
        "entry_ref": ref,
        "account_code": code,
        "account_name": "",
        "label": label,
        "partner": "",
        "debit": debit,
        "credit": credit,
    }


def balanced_tb():
    """Sales 10 M, purchases 6 M, VAT collected at 19.25 %, IS booked."""
    return [
        tb_line("101000", cc=5_000_000, oc=5_000_000),
        tb_line("521000", cd=8_650_000, od=5_000_000),
        tb_line("601000", cd=6_000_000),
        tb_line("701000", cc=10_000_000),
        tb_line("443100", cc=1_925_000),
        tb_line("445100", cd=1_155_000),
        tb_line("891000", cd=1_320_000),
        tb_line("441000", cc=1_320_000),
        tb_line("411000", cd=1_120_000),
    ]


class EngineCase(BaseCase):
    def data(self, tb=None, gl=None, fa=None, **case):
        years = [2024]
        d = core.CaseData(years=years, rates=rates.get_rates(2024))
        if tb is not None:
            d.tb[2024] = tb
        if gl is not None:
            d.gl[2024] = gl
        if fa is not None:
            d.fa[2024] = fa
        d.case = {"state": "planning", "case_type": "vgc", **case}
        return d

    def codes(self, data, categories=None):
        findings, _skipped = core.run(data, categories=categories)
        return {f["code"]: f for f in findings}


@tagged("post_install", "-at_install", "verifiscale")
class TestEngine(EngineCase):
    def test_sample_is_clean(self):
        tb = balanced_tb()
        self.assertEqual(sum(r["closing_debit"] for r in tb), sum(r["closing_credit"] for r in tb))
        found = self.codes(self.data(tb=tb), categories=["A", "C", "D"])
        self.assertEqual(set(found), set(), found)

    def test_registry(self):
        self.assertGreaterEqual(len(core.REGISTRY), 30)
        for ctl in core.REGISTRY.values():
            self.assertIn(ctl.category, core.CATEGORIES)
            self.assertIn(ctl.severity, core.SEVERITIES)
            self.assertTrue(ctl.legal_ref)

    def test_unbalanced_tb(self):
        tb = balanced_tb()
        tb[1]["closing_debit"] += 50_000
        tb[1]["period_debit"] += 50_000
        found = self.codes(self.data(tb=tb), categories=["A"])
        self.assertIn("A01", found)
        self.assertEqual(found["A01"]["base"], 50_000)

    def test_cash_credit_balance(self):
        tb = balanced_tb() + [tb_line("571000", cc=200_000), tb_line("411100", cd=200_000)]
        found = self.codes(self.data(tb=tb), categories=["A"])
        a08 = found["A08"]
        self.assertEqual(a08["severity"], "high")
        self.assertEqual(a08["impact"], round(200_000 * 0.1925 + 200_000 * 0.33))

    def test_cash_payment_threshold(self):
        """100,000 XAF is the limit: 99,999 passes, 100,000 is caught."""
        gl = [
            gl_line("2024-03-01", "605000", debit=99_999, ref="P1"),
            gl_line("2024-03-01", "571000", credit=99_999, ref="P1"),
            gl_line("2024-03-02", "605000", debit=100_000, ref="P2"),
            gl_line("2024-03-02", "571000", credit=100_000, ref="P2"),
        ]
        found = self.codes(self.data(tb=balanced_tb(), gl=gl), categories=["C"])
        self.assertIn("C03", found)
        self.assertEqual(found["C03"]["base"], 100_000)
        self.assertEqual(found["C03"]["impact"], round(100_000 * 0.275))

    def test_is_due_and_minimum_tax(self):
        tb = balanced_tb()
        for r in tb:
            if r["account_code"] in ("891000", "441000"):
                r["closing_debit"] = r["closing_credit"] = 0.0
                r["period_debit"] = r["period_credit"] = 0.0
        data = self.data(tb=tb)
        found = self.codes(data, categories=["C"])
        # Result 4,000,000 × 27.5 % (turnover ≤ 3 bn) = 1,100,000 > minimum 220,000
        self.assertEqual(found["C01"]["impact"], 1_100_000)
        data.add_backs = {2024: 1_000_000}
        found = self.codes(data, categories=["C"])
        self.assertEqual(found["C01"]["impact"], round(5_000_000 * 0.275))

    def test_minimum_tax_on_loss(self):
        tb = [
            tb_line("601000", cd=12_000_000),
            tb_line("701000", cc=10_000_000),
            tb_line("521000", cc=2_000_000),
        ]
        found = self.codes(self.data(tb=tb), categories=["C"])
        self.assertEqual(found["C01"]["impact"], round(10_000_000 * 0.022))
        self.assertIn("C05", found)

    def test_vat_collected_gap(self):
        tb = balanced_tb()
        tb[4]["closing_credit"] = tb[4]["period_credit"] = 1_000_000
        tb[1]["closing_debit"] -= 925_000
        tb[1]["period_debit"] -= 925_000
        found = self.codes(self.data(tb=tb), categories=["D"])
        self.assertEqual(found["D01"]["impact"], 925_000)

    def test_small_equipment_threshold_in_depreciation(self):
        fa = [
            {
                "asset_code": "T1",
                "name": "Truck",
                "account_code": "245100",
                "acquisition_date": None,
                "gross_value": 10_000_000,
                "depreciation_rate": 33,
                "depreciation_year": 3_300_000,
                "accumulated_depreciation": 3_300_000,
                "net_value": 6_700_000,
            },
            {
                "asset_code": "L1",
                "name": "Land",
                "account_code": "221000",
                "acquisition_date": None,
                "gross_value": 20_000_000,
                "depreciation_rate": 5,
                "depreciation_year": 500_000,
                "accumulated_depreciation": 500_000,
                "net_value": 19_500_000,
            },
        ]
        found, _ = core.run(self.data(fa=fa), categories=["B"])
        b06 = [f for f in found if f["code"] == "B06"]
        self.assertEqual(len(b06), 2)
        self.assertEqual(sorted(f["base"] for f in b06), [500_000, 800_000])

    def test_lpf_dates(self):
        data = self.data(
            date_notice=datetime.date(2025, 3, 1),
            date_fieldwork_start=datetime.date(2025, 3, 10),
            date_fieldwork_end=datetime.date(2025, 7, 15),
            date_reassessment=datetime.date(2025, 8, 1),
            date_final_notice=datetime.date(2025, 8, 20),
        )
        data.years = [2020, 2021, 2024]
        found = self.codes(data, categories=["H"])
        self.assertEqual(set(found), {"H01", "H02", "H03", "H04"})
        self.assertIn("2020", found["H04"]["evidence"])
        self.assertNotIn("2021", found["H04"]["evidence"])

    def test_missing_data_is_skipped(self):
        _findings, skipped = core.run(self.data(tb=balanced_tb()), categories=["A"])
        self.assertIn("A04", skipped)  # needs a ledger
        self.assertNotIn("A01", skipped)

    def test_gl_controls(self):
        gl = [
            gl_line("2024-05-01", "601000", debit=1000, ref="E1"),
            gl_line("2024-05-01", "401000", credit=900, ref="E1"),
            gl_line("2023-12-31", "601000", debit=50, ref="E2"),
            gl_line("2023-12-31", "401000", credit=50, ref="E2"),
            gl_line(
                "2024-06-01", "658000", debit=75_000, label="Pénalités de retard CNPS", ref="E3"
            ),
            gl_line("2024-06-01", "521000", credit=75_000, ref="E3"),
        ]
        found = self.codes(self.data(tb=balanced_tb(), gl=gl), categories=["A", "C"])
        self.assertIn("A04", found)
        self.assertIn("A05", found)
        self.assertIn("A11", found)
        self.assertEqual(found["C02"]["base"], 75_000)
