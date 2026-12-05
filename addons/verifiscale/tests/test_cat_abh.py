"""Tests of the catalogue controls of categories A, B, H."""

import datetime

from odoo.tests import tagged

from ..engine import core, rates
from .test_engine import EngineCase, balanced_tb, gl_line, tb_line

D = datetime.date


def _entry(date, ref, debit_code, credit_code, amount, label="x", journal="OD"):
    return [
        gl_line(date, debit_code, debit=amount, label=label, ref=ref, journal=journal),
        gl_line(date, credit_code, credit=amount, label=label, ref=ref, journal=journal),
    ]


@tagged("post_install", "-at_install", "verifiscale")
class TestCatABH(EngineCase):
    def run_codes(self, data, code):
        findings, _skipped = core.run(data, codes=[code])
        return findings

    def two_years(self, prior, current):
        d = core.CaseData(years=[2023, 2024], rates=rates.get_rates(2024))
        d.tb = {2023: prior, 2024: current}
        d.case = {"state": "planning", "case_type": "vgc"}
        return d

    # ------------------------------------------------------------------ A
    def test_a2_date_and_voucher(self):
        gl = _entry("2024-02-01", "E1", "601000", "401000", 1000)
        self.assertFalse(self.run_codes(self.data(gl=gl), "A2"))
        gl[0]["date"] = None
        gl[1]["entry_ref"] = ""
        found = self.run_codes(self.data(gl=gl), "A2")
        self.assertEqual(len(found), 2)
        self.assertIn("without a date", found[0]["evidence"])
        self.assertIn("voucher reference", found[1]["evidence"])

    def test_a3_chronology(self):
        gl = (
            _entry("2024-01-05", "VT/2024/0001", "411000", "701000", 100, journal="VT")
            + _entry("2024-01-10", "VT/2024/0002", "411000", "701000", 100, journal="VT")
            + _entry("2024-02-01", "AC/2024/0001", "601000", "401000", 100, journal="AC")
        )
        self.assertFalse(self.run_codes(self.data(gl=gl), "A3"))
        # Entry 0003 dated before 0002: inserted afterwards.
        gl += _entry("2024-01-08", "VT/2024/0003", "411000", "701000", 100, journal="VT")
        found = self.run_codes(self.data(gl=gl), "A3")
        self.assertEqual(len(found), 1)
        self.assertIn("VT/2024/0003", found[0]["evidence"])

    def test_a4_identification(self):
        gl = _entry("2024-02-01", "E1", "601000", "401000", 1000, label="Achat")
        self.assertFalse(self.run_codes(self.data(gl=gl), "A4"))
        gl[0]["label"] = ""
        gl[1]["journal"] = ""
        found = self.run_codes(self.data(gl=gl), "A4")
        self.assertEqual(len(found), 1)
        self.assertIn("1 without journal", found[0]["evidence"])
        self.assertIn("1 without label", found[0]["evidence"])

    def test_a9_1_advances_are_on_their_side(self):
        """409 (advances paid to suppliers) is a debit account and 419
        (advances received from customers) a credit one."""
        tb = [
            tb_line("401100", cc=900_000),
            tb_line("409100", cd=500_000),
            tb_line("411100", cd=700_000),
            tb_line("419100", cc=300_000),
        ]
        self.assertFalse(self.run_codes(self.data(tb=tb), "A9-1"))
        wrong = [
            tb_line("401100", cd=900_000),
            tb_line("409100", cc=500_000),
            tb_line("411100", cc=700_000),
            tb_line("419100", cd=300_000),
        ]
        found = self.run_codes(self.data(tb=wrong), "A9-1")
        self.assertEqual(len(found), 1)
        for text in (
            "401100 supplier debit",
            "409100 supplier advances credit",
            "411100 customer credit",
            "419100 customer advances debit",
        ):
            self.assertIn(text, found[0]["evidence"])

    def test_a_x2_suspense_accounts(self):
        """Prepaid expenses (476) and deferred income (477) are balance sheet
        items, not suspense balances; 471, 474 and 475 are."""
        tb = [tb_line("476000", cd=2_000_000), tb_line("477000", cc=500_000)]
        self.assertFalse(self.run_codes(self.data(tb=tb), "A-X2"))
        tb += [tb_line("471100", cd=350_000), tb_line("475000", cc=50_000)]
        found = self.run_codes(self.data(tb=tb), "A-X2")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["base"], 400_000)
        self.assertNotIn("476000", found[0]["evidence"])

    def test_a13c_opening_entries(self):
        """A ledger that starts with the opening entries (à-nouveaux) is
        compared without them: the trial balance shows them as opening
        balances, not as movements."""
        tb = [
            tb_line("521000", od=5_000_000, cd=5_400_000),
            tb_line("101000", oc=5_000_000, cc=5_000_000),
            tb_line("701000", cc=400_000),
        ]
        an = {"journal": "AN", "label": "À nouveaux au 01/01/2024"}
        gl = [
            {**gl_line("2024-01-01", "521000", debit=5_000_000, ref="AN1"), **an},
            {**gl_line("2024-01-01", "101000", credit=5_000_000, ref="AN1"), **an},
            *_entry("2024-03-01", "V1", "521000", "701000", 400_000),
        ]
        self.assertFalse(self.run_codes(self.data(tb=tb, gl=gl), "A13c"))
        # Recognised by the label when the journal says nothing.
        for line in gl[:2]:
            line.update(journal="OD", label="Solde d'ouverture")
        self.assertFalse(self.run_codes(self.data(tb=tb, gl=gl), "A13c"))
        # A real difference is still found, opening entries or not.
        gl += _entry("2024-04-01", "V2", "521000", "701000", 100_000)
        found = self.run_codes(self.data(tb=tb, gl=gl), "A13c")
        self.assertEqual(len(found), 1)
        self.assertIn("2 account(s) differ", found[0]["evidence"])
        self.assertIn("701000", found[0]["evidence"])
        # A trial balance that counts the opening entries in its movements
        # agrees with the whole ledger.
        whole = [
            tb_line("521000", cd=5_500_000),
            tb_line("101000", cc=5_000_000),
            tb_line("701000", cc=500_000),
        ]
        self.assertFalse(self.run_codes(self.data(tb=whole, gl=gl), "A13c"))

    def test_a8_opening_vs_prior_closing(self):
        prior = [
            tb_line("101000", cc=5_000_000, oc=5_000_000),
            tb_line("521000", cd=6_000_000, od=5_000_000),
            tb_line("701000", cc=1_000_000),
        ]
        current = [
            tb_line("101000", cc=5_000_000, oc=5_000_000),
            tb_line("121000", cc=1_000_000, oc=1_000_000),  # N-1 result carried forward
            tb_line("521000", cd=6_000_000, od=6_000_000),
        ]
        data = self.two_years(prior, current)
        self.assertFalse(self.run_codes(data, "A8"))
        current[2]["opening_debit"] = 5_900_000
        found = [f for f in self.run_codes(data, "A8") if f["fiscal_year"] == 2024]
        self.assertEqual(len(found), 1)
        self.assertIn("521000", found[0]["evidence"])
        self.assertEqual(found[0]["base"], 100_000)
        self.assertEqual(found[0]["severity"], "critical")

    def test_a12_prior_year_correction(self):
        gl = _entry("2024-03-01", "E1", "605000", "401000", 500_000, label="Facture eau mars")
        gl += _entry("2024-03-02", "E2", "121000", "401000", 80_000, label="Correction erreur 2022")
        self.assertFalse(self.run_codes(self.data(gl=gl), "A12"))
        gl += _entry(
            "2024-04-01", "E3", "605000", "401000", 200_000, label="Correction erreur exercice 2023"
        )
        found = self.run_codes(self.data(gl=gl), "A12")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["base"], 200_000)
        self.assertEqual(found[0]["impact"], round(200_000 * 0.33))
        # With the turnover known and within the reduced-rate limit (CGI art.
        # 17), the impact is at the taxpayer's rate, as in category C.
        found = self.run_codes(self.data(tb=balanced_tb(), gl=gl), "A12")
        self.assertEqual(found[0]["impact"], round(200_000 * 0.275))
        large = [tb_line("701000", cc=4_000_000_000), tb_line("411000", cd=4_000_000_000)]
        found = self.run_codes(self.data(tb=large, gl=gl), "A12")
        self.assertEqual(found[0]["impact"], round(200_000 * 0.33))

    def test_a14_accounting_system(self):
        big = [
            tb_line("521000", cd=100_000_000),
            tb_line("701000", cc=100_000_000),
        ]
        found = self.run_codes(self.data(tb=big), "A14")
        self.assertEqual(len(found), 1)
        self.assertIn("SMT ceiling", found[0]["evidence"])
        self.assertFalse(self.run_codes(self.data(tb=big + [tb_line("411000")]), "A14"))
        self.assertFalse(self.run_codes(self.data(tb=balanced_tb()), "A14"))

    # ------------------------------------------------------------------ B
    def test_b4_2_depreciation_of_disposed_assets(self):
        """The register at closing no longer lists the assets disposed of in
        the year; their charge up to the disposal is in 681. It is accepted up
        to the depreciation written off (debits of 28)."""
        fa = [
            {
                "asset_code": "K1",
                "name": "Camion",
                "account_code": "245000",
                "gross_value": 20_000_000,
                "depreciation_year": 4_000_000,
                "accumulated_depreciation": 8_000_000,
            }
        ]
        kept = [tb_line("681300", cd=4_000_000), tb_line("284500", cc=8_000_000, oc=4_000_000)]
        self.assertFalse(self.run_codes(self.data(tb=kept, fa=fa), "B4-2"))
        # A pick-up sold in September: 1 500 000 charged for the year, its
        # accumulated depreciation of 6 000 000 written off.
        sold = [
            tb_line("681300", cd=5_500_000),
            tb_line("284500", oc=8_500_000, pd=6_000_000, pc=5_500_000, cc=8_000_000),
        ]
        self.assertFalse(self.run_codes(self.data(tb=sold, fa=fa), "B4-2"))
        # Charge above what the disposal can explain: the rest is flagged.
        sold[0] = tb_line("681300", cd=11_000_000)
        found = self.run_codes(self.data(tb=sold, fa=fa), "B4-2")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["base"], 1_000_000)
        self.assertEqual(found[0]["impact"], round(1_000_000 * 0.33))
        # No disposal: any excess is flagged, as is a charge below the register.
        kept[0] = tb_line("681300", cd=4_300_000)
        self.assertEqual(self.run_codes(self.data(tb=kept, fa=fa), "B4-2")[0]["base"], 300_000)
        kept[0] = tb_line("681300", cd=3_000_000)
        found = self.run_codes(self.data(tb=kept, fa=fa), "B4-2")
        self.assertEqual((found[0]["base"], found[0]["impact"]), (1_000_000, 0))

    def test_b3_stock_variation(self):
        tb = balanced_tb() + [
            tb_line("311000", cd=300_000, od=500_000),
            tb_line("603100", cd=200_000),
        ]
        self.assertFalse(self.run_codes(self.data(tb=tb), "B3"))
        tb[-1] = tb_line("603100", cd=350_000)
        found = self.run_codes(self.data(tb=tb), "B3")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["account_code"], "6031")
        self.assertEqual(found[0]["base"], 150_000)
        # balanced_tb: turnover 10 M, taxed at the reduced rate (27.5 %).
        self.assertEqual(found[0]["impact"], round(150_000 * 0.275))

    def test_b8_subsidy_release(self):
        tb = balanced_tb() + [
            tb_line("141000", cc=1_000_000, oc=1_000_000),
            tb_line("241000", cd=10_000_000, od=10_000_000),
            tb_line("681000", cd=2_000_000),
        ]
        found = self.run_codes(self.data(tb=tb), "B8")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["base"], 200_000)  # 1 M × 20 %
        self.assertEqual(found[0]["impact"], round(200_000 * 0.275))  # reduced rate
        tb.append(tb_line("799000", cc=200_000))
        self.assertFalse(self.run_codes(self.data(tb=tb), "B8"))

    def test_b9_exchange_loss_provision(self):
        tb = balanced_tb() + [tb_line("478000", cd=400_000)]
        found = self.run_codes(self.data(tb=tb), "B9")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["base"], 400_000)
        tb.append(tb_line("194000", cc=400_000))
        self.assertFalse(self.run_codes(self.data(tb=tb), "B9"))

    def test_b11_cash_discounts(self):
        gl = _entry("2024-05-01", "E1", "401000", "773000", 5_000, label="Escompte obtenu")
        self.assertFalse(self.run_codes(self.data(gl=gl), "B11"))
        gl += _entry("2024-05-02", "E2", "401000", "601000", 7_000, label="Escompte règlement")
        found = self.run_codes(self.data(gl=gl), "B11")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["base"], 7_000)

    def test_b13_result_account(self):
        # balanced_tb: income 10 M − purchases 6 M − IS 1.32 M = 2.68 M
        tb = balanced_tb()
        self.assertFalse(self.run_codes(self.data(tb=tb), "B13"))  # 13 not booked yet
        ok = tb + [tb_line("131000", cc=2_680_000), tb_line("521100", cd=2_680_000)]
        self.assertFalse(self.run_codes(self.data(tb=ok), "B13"))
        wrong = tb + [tb_line("131000", cc=2_500_000), tb_line("521100", cd=2_500_000)]
        found = self.run_codes(self.data(tb=wrong), "B13")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["base"], 180_000)

    def test_b14_treasury(self):
        current = [
            tb_line("521000", cd=800_000, od=500_000),
            tb_line("561000", cc=100_000),
            tb_line("101000", cc=700_000, oc=500_000),
        ]
        found = self.run_codes(self.data(tb=current), "B14")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "info")
        self.assertIn(f"= {core.fmt(700_000)};", found[0]["evidence"])
        prior = [tb_line("521000", cd=500_000), tb_line("101000", cc=500_000)]
        data = self.two_years(prior, current)
        self.assertEqual(
            len([f for f in self.run_codes(data, "B14") if f["fiscal_year"] == 2024]), 1
        )
        prior[0]["closing_debit"] = 450_000
        chained = [f for f in self.run_codes(data, "B14") if f["fiscal_year"] == 2024]
        self.assertEqual(len(chained), 2)
        self.assertEqual(chained[1]["base"], 50_000)

    # ------------------------------------------------------------------ H
    def test_h5_admin_reply(self):
        data = self.data(date_taxpayer_reply=D(2025, 3, 1), date_final_notice=D(2025, 4, 20))
        self.assertFalse(self.run_codes(data, "H5"))
        data.case["date_final_notice"] = D(2025, 5, 15)
        found = self.run_codes(data, "H5")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "critical")
        data.case["date_final_notice"] = None  # still no answer, long overdue
        self.assertEqual(len(self.run_codes(data, "H5")), 1)

    def test_h6_reassessment_delay(self):
        data = self.data(date_fieldwork_end=D(2025, 3, 1), date_reassessment=D(2025, 4, 25))
        self.assertFalse(self.run_codes(data, "H6"))
        data.case["date_reassessment"] = D(2025, 5, 5)
        found = self.run_codes(data, "H6")
        self.assertEqual(len(found), 1)
        self.assertIn("65 day(s)", found[0]["evidence"])

    def test_h7_late_interest(self):
        data = self.data(date_reassessment=D(2025, 3, 1))
        data.returns = [
            {
                "id": 1,
                "tax_type": "tva",
                "document_kind": "monthly",
                "period": D(2024, 1, 1),
                "tax_due": 1_000_000,
                "tax_paid": 1_000_000,
            },
        ]
        data.proofs = [{"return_id": 1, "date": D(2024, 2, 15), "amount": 1_000_000}]
        self.assertFalse(self.run_codes(data, "H7"))
        # Paid 2 months and 1 day late: 3 started months = 4.5 %.
        data.proofs[0]["date"] = D(2024, 4, 16)
        found = self.run_codes(data, "H7")
        self.assertEqual(found[0]["impact"], 45_000)
        # Half unpaid at the reassessment: 13 started months, 19.5 %.
        data.proofs[0].update(date=D(2024, 2, 10), amount=500_000)
        found = self.run_codes(data, "H7")
        self.assertEqual(found[0]["impact"], round(500_000 * 0.195))
        # Capped at 50 % of the tax.
        data.case["date_reassessment"] = D(2028, 1, 1)
        self.assertEqual(self.run_codes(data, "H7")[0]["impact"], 250_000)

    def test_h9_retention(self):
        data = self.data(date_notice=D(2025, 3, 1))
        data.years = [2014, 2015, 2024]
        found = self.run_codes(data, "H9")
        self.assertEqual(len(found), 1)
        self.assertIn("2014", found[0]["evidence"])
        self.assertNotIn("2015", found[0]["evidence"])
        data.years = [2024]
        self.assertFalse(self.run_codes(data, "H9"))
