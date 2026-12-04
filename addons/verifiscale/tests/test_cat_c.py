"""Tests of the catalogue controls of category C (engine level, no database)."""

import datetime

from odoo.tests import tagged

from .test_engine import EngineCase, balanced_tb, gl_line, tb_line

D = datetime.date
IS_RATE = 0.275  # turnover of balanced_tb() is within the reduced-rate limit


def ret(period, tax_due, rid=None, kind="monthly", base=0.0, filed=None, tax_type="is_instalment"):
    return {
        "id": rid,
        "tax_type": tax_type,
        "document_kind": kind,
        "period": period,
        "fiscal_year": period.year,
        "base": base,
        "tax_due": tax_due,
        "tax_paid": 0.0,
        "date_filed": filed,
        "reference": "",
    }


def invoice(**vals):
    inv = {
        "id": vals.pop("id", 1),
        "supplier_name": "Fournisseur SA",
        "supplier_niu": "M123456789012A",
        "supplier_address": "Douala",
        "supplier_rccm": "RC/DLA/2020/B/001",
        "customer_name": "Client SARL",
        "customer_niu": "P123456789012B",
        "invoice_number": "F-001",
        "invoice_date": D(2024, 3, 1),
        "description": "Ciment",
        "amount_untaxed": 1_000_000,
        "amount_vat": 192_500,
        "amount_total": 1_192_500,
        "dgi_reference": "DGI-0001",
        "supplier_fca_active": "yes",
        "account_code": "601000",
    }
    inv.update(vals)
    return inv


def asset(name, account, gross, dep, net, acquired):
    return {
        "asset_code": name[:3].upper(),
        "name": name,
        "account_code": account,
        "acquisition_date": acquired,
        "gross_value": gross,
        "depreciation_rate": 0,
        "depreciation_year": dep,
        "accumulated_depreciation": gross - net,
        "net_value": net,
    }


@tagged("post_install", "-at_install", "verifiscale")
class TestCatC(EngineCase):
    def found(self, data):
        return self.codes(data, categories=["C"])

    # ------------------------------------------------------------ C2, C20
    def sales_gl(self):
        return [
            gl_line("2024-01-10", "701000", credit=1_000_000, ref="S1"),
            gl_line("2024-02-10", "701000", credit=1_000_000, ref="S2"),
        ]

    def test_c2_instalment_amounts(self):
        data = self.data(tb=balanced_tb(), gl=self.sales_gl())
        self.assertNotIn("C2-1", self.found(data), "no return recorded: not judged")
        data.returns = [ret(D(2024, 1, 1), 22_000), ret(D(2024, 2, 1), 10_000)]
        c2 = self.found(data)["C2-1"]
        self.assertEqual(c2["impact"], 12_000)
        self.assertEqual(c2["base"], 1_000_000)
        self.assertIn("02/2024", c2["evidence"])
        data.returns[1]["tax_due"] = 21_900  # within the 1 % rounding tolerance
        self.assertNotIn("C2-1", self.found(data))

    def test_c2_instalment_filing(self):
        data = self.data(tb=balanced_tb())
        data.returns = [ret(D(2024, 1, 1), 22_000, filed=D(2024, 2, 15))]
        self.assertNotIn("C2-2", self.found(data))
        data.returns.append(ret(D(2024, 2, 1), 22_000, filed=D(2024, 3, 16)))
        c2 = self.found(data)["C2-2"]
        self.assertIn("02/2024", c2["evidence"])
        self.assertEqual(c2["impact"], 0)

    def test_c20_instalment_payments(self):
        data = self.data(tb=balanced_tb())
        data.returns = [ret(D(2024, 1, 1), 22_000, rid=1), ret(D(2024, 2, 1), 22_000, rid=2)]
        self.assertFalse({"C20-1", "C20-2"} & set(self.found(data)), "no proofs: not judged")
        data.proofs = [
            {"return_id": 1, "tax_type": "is_instalment", "date": D(2024, 2, 10), "amount": 12_000},
            {"return_id": 2, "tax_type": "is_instalment", "date": D(2024, 3, 20), "amount": 22_000},
        ]
        found = self.found(data)
        self.assertEqual(found["C20-1"]["impact"], 10_000)
        self.assertIn("01/2024", found["C20-1"]["evidence"])
        self.assertIn("02/2024", found["C20-2"]["evidence"])
        self.assertNotIn("01/2024", found["C20-2"]["evidence"])
        data.proofs[0]["amount"] = 22_000
        data.proofs[1]["date"] = D(2024, 3, 15)
        self.assertFalse({"C20-1", "C20-2"} & set(self.found(data)))

    # --------------------------------------------------------- C5, C6, C7
    def test_c5_c6_c7_invoices(self):
        data = self.data(tb=balanced_tb())
        data.invoices[2024] = [invoice()]
        self.assertFalse({"C5", "C6", "C7"} & set(self.found(data)), "compliant invoice")
        data.invoices[2024] = [
            invoice(),
            invoice(id=2, invoice_number="F-002", dgi_reference=""),
            invoice(id=3, invoice_number="F-003", supplier_fca_active="no", description=""),
            invoice(id=4, invoice_number="F-004", dgi_reference="", account_code="245100"),
        ]
        found = self.found(data)
        self.assertEqual(found["C6"]["base"], 1_000_000)
        self.assertEqual(found["C6"]["impact"], round(1_000_000 * IS_RATE))
        self.assertEqual(found["C7"]["impact"], round(1_000_000 * IS_RATE))
        self.assertEqual(found["C5"]["base"], 1_000_000)
        self.assertEqual(found["C5"]["impact"], 0, "counted once, under C7")
        self.assertIn("IS counted under C7", found["C5"]["evidence"])
        self.assertNotIn("F-004", found["C6"]["evidence"], "fixed asset purchase")

    # ------------------------------------------------------------------ C10
    def test_c10_leisure(self):
        gl = [
            gl_line("2024-04-01", "628800", debit=600_000, label="Location bateau de plaisance"),
            gl_line("2024-04-02", "624100", debit=80_000, label="Réparation chasse d'eau"),
        ]
        c10 = self.found(self.data(tb=balanced_tb(), gl=gl))["C10-1"]
        self.assertEqual(c10["base"], 600_000)
        self.assertEqual(c10["impact"], round(600_000 * IS_RATE))
        self.assertNotIn("C10-1", self.found(self.data(tb=balanced_tb(), gl=gl[1:])))

    def test_c10_allowances(self):
        gl = [
            gl_line("2024-05-31", "663100", debit=300_000, label="Indemnité de représentation DG"),
        ]
        self.assertNotIn("C10-2", self.found(self.data(tb=balanced_tb(), gl=gl)))
        gl.append(
            gl_line("2024-06-03", "638400", debit=150_000, label="Frais de représentation dîner")
        )
        c10 = self.found(self.data(tb=balanced_tb(), gl=gl))["C10-2"]
        self.assertEqual((c10["base"], c10["impact"], c10["severity"]), (300_000, 0, "low"))

    # ------------------------------------------------------------ C11, C12
    def test_c11_head_office_fees(self):
        tb = balanced_tb() + [tb_line("632800", cd=1_000_000)]
        gl = [gl_line("2024-12-31", "632800", debit=1_000_000, label="Frais de siège groupe")]
        c11 = self.found(self.data(tb=tb, gl=gl))["C11"]
        # Profit before the fees 4,000,000 × 2.5 % = 100,000 deductible
        self.assertEqual(c11["base"], 900_000)
        self.assertEqual(c11["impact"], round(900_000 * IS_RATE))
        gl[0]["debit"] = 90_000
        tb[-1]["closing_debit"] = 90_000
        self.assertNotIn("C11", self.found(self.data(tb=tb, gl=gl)))

    def test_c12_foreign_commissions(self):
        gl = [gl_line("2024-07-01", "632100", debit=100_000, label="Commission agent étranger")]
        c12 = self.found(self.data(tb=balanced_tb(), gl=gl))["C12"]
        # Purchases 6,000,000 × 1 % = 60,000
        self.assertEqual(c12["base"], 40_000)
        self.assertEqual(c12["impact"], round(40_000 * IS_RATE))
        gl[0]["label"] = "Commission courtier"
        c12 = self.found(self.data(tb=balanced_tb(), gl=gl))["C12"]
        self.assertEqual((c12["impact"], c12["severity"]), (0, "low"), "residence unknown")
        gl[0]["account_code"] = "632200"  # commissions on sales
        self.assertNotIn("C12", self.found(self.data(tb=balanced_tb(), gl=gl)))
        gl[0].update(account_code="632100", debit=50_000)
        self.assertNotIn("C12", self.found(self.data(tb=balanced_tb(), gl=gl)))

    # ------------------------------------------------------------------ C13
    def test_c13_expat_pensions(self):
        gl = [
            gl_line("2024-01-31", "662100", debit=1_000_000, label="Salaire expatrié"),
            gl_line("2024-01-31", "664200", debit=200_000, label="Cotisation retraite expatrié"),
        ]
        c13 = self.found(self.data(tb=balanced_tb(), gl=gl))["C13"]
        self.assertEqual(c13["base"], 50_000)
        self.assertEqual(c13["impact"], round(50_000 * IS_RATE))
        gl[1]["debit"] = 150_000
        self.assertNotIn("C13", self.found(self.data(tb=balanced_tb(), gl=gl)))

    # ------------------------------------------------------------------ C14
    def test_c14_shareholder_interest(self):
        tb = balanced_tb() + [
            tb_line("462100", cc=10_000_000, oc=10_000_000),
            tb_line("674100", cd=1_000_000),
        ]
        data = self.data(tb=tb)
        found = self.found(data)
        # 10,000,000 × (3.5 % BEAC + 2 points) = 550,000 deductible
        self.assertEqual(found["C14-1"]["base"], 450_000)
        self.assertEqual(found["C14-1"]["impact"], round(450_000 * IS_RATE))
        # Equity 5,000,000 × 1.5 = 7,500,000: 25 % of the advances is above it
        self.assertEqual(found["C14-2"]["base"], round(550_000 * 0.25))
        # Remaining 412,500 below 25 % × (3,000,000 + 1,000,000) = 1,000,000
        self.assertNotIn("C14-3", found)
        data.add_backs = {2024: 450_000}
        self.assertEqual(self.found(data)["C14-1"]["impact"], 0, "counted in C1")

    def test_c14_earnings_stripping(self):
        tb = [
            tb_line("101000", cc=50_000_000),
            tb_line("462100", cc=1_000_000, oc=1_000_000),
            tb_line("674100", cd=50_000),
            tb_line("601000", cd=9_900_000),
            tb_line("701000", cc=10_000_000),
        ]
        found = self.found(self.data(tb=tb))
        self.assertNotIn("C14-1", found, "5 % within BEAC + 2 points")
        self.assertNotIn("C14-2", found)
        # 25 % × (50,000 + 50,000) = 25,000
        self.assertEqual(found["C14-3"]["base"], 25_000)
        tb[3]["closing_debit"] = 9_000_000
        self.assertNotIn("C14-3", self.found(self.data(tb=tb)))

    # ------------------------------------------------------------ C15, C16
    def test_c15_small_equipment(self):
        gl = [
            gl_line("2024-02-01", "605600", debit=600_000, label="Ordinateur portable"),
            gl_line("2024-02-01", "605600", debit=499_999, label="Imprimante"),
        ]
        data = self.data(tb=balanced_tb(), gl=gl)
        c15 = self.found(data)["C15"]
        self.assertEqual(c15["base"], 600_000)
        self.assertEqual(c15["impact"], round(600_000 * IS_RATE))
        data.add_backs = {2024: 600_000}
        self.assertEqual(self.found(data)["C15"]["impact"], 0, "counted in C1")
        self.assertNotIn("C15", self.found(self.data(tb=balanced_tb(), gl=gl[1:])))

    def test_c16_omitted_depreciation(self):
        fa = [
            asset("Ordinateur", "244200", 1_000_000, 0, 800_000, D(2022, 1, 1)),
            asset("Bureau neuf", "244400", 1_000_000, 0, 1_000_000, D(2024, 6, 1)),
            asset("Terrain", "221000", 5_000_000, 0, 5_000_000, D(2020, 1, 1)),
            asset("Camion", "245100", 1_000_000, 0, 0, D(2015, 1, 1)),
        ]
        c16 = self.found(self.data(fa=fa))["C16"]
        self.assertEqual((c16["base"], c16["impact"]), (250_000, 0))
        self.assertIn("Ordinateur", c16["evidence"])
        fa[0]["depreciation_year"] = 250_000
        self.assertNotIn("C16", self.found(self.data(fa=fa)))

    # ------------------------------------------------------------------ C17
    def test_c17_loss_carryforward(self):
        tb = balanced_tb() + [tb_line("129000", cd=2_000_000, od=2_000_000)]
        data = self.data(tb=tb)
        c17 = self.found(data)["C17"]
        self.assertEqual((c17["base"], c17["impact"]), (2_000_000, 0))
        self.assertIn("2020 or later (4 years)", c17["evidence"])
        data.taxpayer = {"sector": "Banque commerciale"}
        self.assertIn("(6 years)", self.found(data)["C17"]["evidence"])
        self.assertNotIn("C17", self.found(self.data(tb=balanced_tb())))
        loss = tb + [tb_line("605000", cd=5_000_000)]
        self.assertNotIn("C17", self.found(self.data(tb=loss)), "loss year")

    # ------------------------------------------------------------------ C18
    def test_c18_shareholder_rent(self):
        gl = [
            gl_line("2024-03-01", "622300", debit=300_000, label="Location engin", ref="R1"),
            gl_line("2024-03-01", "462100", credit=300_000, label="Loyer engin M. Kamga", ref="R1"),
            gl_line("2024-03-01", "622200", debit=500_000, label="Loyer bureau", ref="R2"),
            gl_line("2024-03-01", "462100", credit=500_000, ref="R2"),
            gl_line("2024-04-01", "622300", debit=200_000, label="Location groupe", ref="R3"),
            gl_line("2024-04-01", "521000", credit=200_000, ref="R3"),
        ]
        c18 = self.found(self.data(tb=balanced_tb(), gl=gl))["C18"]
        self.assertEqual(c18["base"], 300_000, "buildings and third parties excluded")
        self.assertEqual(c18["impact"], round(300_000 * IS_RATE))
        gl[4]["partner"] = "Kamga Paul"
        gl[1]["partner"] = "KAMGA PAUL"
        self.assertEqual(self.found(self.data(tb=balanced_tb(), gl=gl))["C18"]["base"], 500_000)
        self.assertNotIn("C18", self.found(self.data(tb=balanced_tb(), gl=gl[2:4])))

    # ------------------------------------------------------------ C21, C22
    def test_c21_tax_credits(self):
        tb = balanced_tb()  # IS booked 1,320,000, payable at closing (441) 1,320,000
        tb[7]["closing_credit"] = 320_000
        data = self.data(tb=tb)
        self.assertNotIn("C21", self.found(data), "no instalment return: not judged")
        data.returns = [ret(D(2024, m, 1), 50_000) for m in range(1, 13)]
        c21 = self.found(data)["C21"]
        self.assertEqual((c21["base"], c21["impact"]), (1_000_000, 400_000))
        tb[7]["closing_credit"] = 720_000
        self.assertNotIn("C21", self.found(data))

    def test_c22_annual_return(self):
        data = self.data(tb=balanced_tb())
        data.returns = [ret(D(2024, 12, 1), 1_000_000, kind="annual", base=3_000_000)]
        found = self.found(data)
        self.assertEqual(found["C22-1"]["impact"], 320_000)
        # Losses before 2024 may explain the 1,000,000 gap: no impact
        self.assertEqual((found["C22-2"]["base"], found["C22-2"]["impact"]), (1_000_000, 0))
        self.assertIn("see C17", found["C22-2"]["evidence"])
        data.years = [2020, 2021, 2022, 2023, 2024]
        for year in data.years:
            data.tb[year] = balanced_tb()
        found = self.found(data)
        self.assertEqual(found["C22-2"]["impact"], round(1_000_000 * IS_RATE))
        data.tb[2022] = balanced_tb() + [tb_line("605000", cd=5_000_000)]  # loss 1,000,000
        self.assertNotIn("C22-2", self.found(data))
        data.returns = [ret(D(2024, 12, 1), 1_320_000, kind="annual", base=4_000_000)]
        self.assertFalse({"C22-1", "C22-2"} & set(self.found(data)))
