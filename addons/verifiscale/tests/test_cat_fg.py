"""Tests of the catalogue controls of categories F, G (engine level, no database)."""

import datetime

from odoo.tests import tagged

from ..engine import core, invoice_checks, rates
from ..engine.controls import cat_f, cat_g
from .test_engine import EngineCase, balanced_tb, gl_line, tb_line

D = datetime.date
TAXPAYER = {"name": "SOCIETE ALPHA SARL", "niu": "M051300067890B", "sector": "Commerce general"}
FULL_INVOICE = {
    "id": 1,
    "supplier_name": "SOFAMAC SARL",
    "supplier_niu": "M041200012345A",
    "invoice_number": "F-2024-001",
    "invoice_date": D(2024, 5, 2),
    "description": "Ciment",
    "amount_untaxed": 1_000_000,
    "amount_vat": 192_500,
    "amount_total": 1_192_500,
    "supplier_address": "BP 123 Douala",
    "supplier_rccm": "RC/DLA/2015/B/1234",
    "supplier_regime": "reel",
    "supplier_fca_active": "yes",
    "customer_name": "SOCIETE ALPHA SARL",
    "customer_niu": "M051300067890B",
    "dgi_reference": "DGI-2024-000123",
    "vat_exempt": False,
    "exempt_mention": False,
    "payment_method": "bank",
    "payment_date": D(2024, 5, 20),
    "vat_deduction_date": D(2024, 5, 1),
    "account_code": "601100",
    "entry_ref": "",
    "is_import": False,
    "customs_ref": "",
    "customs_value": 0.0,
    "forwarder": "",
}


def inv(**vals):
    return {**FULL_INVOICE, **vals}


def ret(tax_type, month=1, base=0.0, tax_due=0.0, kind="monthly", year=2024, tax_paid=0.0):
    return {
        "id": hash((tax_type, month, kind, year)),
        "tax_type": tax_type,
        "document_kind": kind,
        "period": D(year, month, 1),
        "fiscal_year": year,
        "base": base,
        "tax_due": tax_due,
        "tax_paid": tax_paid,
        "date_filed": None,
        "reference": "",
    }


@tagged("post_install", "-at_install", "verifiscale")
class TestCatF(EngineCase):
    def setUp(self):
        super().setUp()
        self.r = rates.get_rates(2024)

    def issues(self, invoice, **kw):
        return invoice_checks.invoice_issues(invoice, self.r, taxpayer=TAXPAYER, **kw)

    def codes_of(self, invoice, **kw):
        return {code for code, _text in self.issues(invoice, **kw)}

    def run_f(self, invoices, gl=None, tb=None):
        data = self.data(tb=tb if tb is not None else balanced_tb(), gl=gl)
        data.invoices = {2024: invoices}
        data.taxpayer = TAXPAYER
        findings, _skipped = core.run(data, categories=["F"])
        by_code = {}
        for f in findings:
            by_code.setdefault(f["code"], []).append(f)
        return by_code

    def test_full_invoice_is_compliant(self):
        self.assertEqual(self.issues(FULL_INVOICE), [])
        self.assertEqual(self.run_f([FULL_INVOICE]), {})

    def test_f1_customer_niu(self):
        self.assertIn("F1", self.codes_of(inv(customer_niu="")))
        self.assertIn(
            "Customer NIU XYZ is not valid",
            invoice_checks.check_invoice(inv(customer_niu="XYZ"), self.r),
        )
        self.assertNotIn("F1", self.codes_of(FULL_INVOICE))

    def test_f2_address_and_rccm(self):
        texts = invoice_checks.check_invoice(inv(supplier_address="", supplier_rccm=" "), self.r)
        self.assertIn("Supplier address missing", texts)
        self.assertIn("Supplier RCCM number missing", texts)
        self.assertEqual(self.codes_of(inv(supplier_rccm="")), {"F2"})

    def test_f3_customer_identity(self):
        self.assertEqual(self.codes_of(inv(customer_name="")), {"F3"})
        other = inv(customer_niu="M099900011111Z")
        self.assertEqual(self.codes_of(other), {"F3"})
        # Without the taxpayer's NIU the addressee cannot be compared.
        self.assertEqual(invoice_checks.check_invoice(other, self.r), [])

    def test_f6_exemption_mention(self):
        exempt = inv(vat_exempt=True, amount_vat=0, amount_total=1_000_000)
        self.assertEqual(self.codes_of(exempt), {"F6"})
        self.assertEqual(self.codes_of({**exempt, "exempt_mention": True}), set())
        charged = inv(vat_exempt=True, exempt_mention=True)
        self.assertEqual(self.codes_of(charged), {"F6"})

    def test_f7_dgi_reference(self):
        self.assertEqual(self.codes_of(inv(dgi_reference="")), {"F7"})
        imported = inv(
            dgi_reference="", is_import=True, customs_ref="DAU-1", forwarder="T", customs_value=1
        )
        self.assertEqual(self.codes_of(imported), set())
        r = {**self.r, "e_invoicing_start": D(2025, 1, 1)}
        self.assertEqual(
            invoice_checks.invoice_issues(inv(dgi_reference=""), r, taxpayer=TAXPAYER), []
        )

    def test_f8_supplier_status(self):
        self.assertEqual(self.codes_of(inv(supplier_fca_active="no")), {"F8"})
        self.assertEqual(self.codes_of(inv(supplier_regime="simplified")), {"F8"})
        unknown = inv(supplier_fca_active="unknown", supplier_regime=None)
        self.assertEqual(self.codes_of(unknown), set())
        no_vat = inv(supplier_regime="simplified", amount_vat=0, amount_total=1_000_000)
        self.assertEqual(self.codes_of(no_vat), set())

    def test_f9_cash_payment(self):
        self.assertEqual(self.codes_of(inv(payment_method="cash")), {"F9"})
        small = inv(
            payment_method="cash", amount_untaxed=83_000, amount_vat=15_978, amount_total=98_978
        )
        self.assertEqual(self.codes_of(small), set())

    def test_f10_deduction_period(self):
        self.assertEqual(self.codes_of(inv(vat_deduction_date=D(2027, 1, 1))), {"F10"})
        self.assertEqual(self.codes_of(inv(vat_deduction_date=D(2026, 12, 1))), set())
        self.assertEqual(self.codes_of(inv(vat_deduction_date=D(2024, 3, 1))), {"F10"})
        self.assertEqual(self.codes_of(inv(vat_deduction_date=None)), set())

    def test_f14_import_mentions(self):
        imported = inv(is_import=True, dgi_reference="")
        texts = [t for c, t in self.issues(imported) if c == "F14"]
        self.assertEqual(len(texts), 3)
        complete = {**imported, "customs_ref": "DAU-1", "forwarder": "T", "customs_value": 1e6}
        self.assertEqual(self.codes_of(complete), set())
        # An imported service passes no customs: nothing to mention.
        service = inv(is_import=True, dgi_reference="", account_code="632400")
        self.assertEqual(self.codes_of(service), set())

    def test_foreign_supplier_mentions(self):
        """A foreign supplier has no NIU and no RCCM number, prints no
        customer NIU and no DGI reference, and its VAT is assessed by customs:
        none of these is a missing mention on an import."""
        foreign = inv(
            is_import=True,
            supplier_name="GUANGZHOU HARDWARE TRADING CO LTD",
            supplier_niu="",
            supplier_rccm="",
            supplier_address="Guangzhou, China",
            customer_niu="",
            dgi_reference="",
            supplier_regime="other",
            supplier_fca_active="unknown",
            amount_vat=0,
            amount_total=1_000_000,
            customs_ref="DAU-2024-1",
            forwarder="TRANSIT SARL",
            customs_value=1_100_000,
        )
        self.assertEqual(self.issues(foreign), [])
        # VAT assessed on the customs value, not on the invoice amount.
        self.assertEqual(self.issues({**foreign, "amount_vat": 250_000, "amount_total": 0}), [])
        # The same invoice from a local supplier lacks all of them.
        local = {**foreign, "is_import": False}
        self.assertEqual(self.codes_of(local), {"F1", "F2", "F7"})
        self.assertEqual(len([c for c, _t in self.issues(local) if c == "F1"]), 2)
        # The mentions of any invoice stay required, and an import addressed
        # to somebody else is still not the taxpayer's.
        self.assertEqual(self.codes_of({**foreign, "supplier_address": ""}), {"F2"})
        self.assertEqual(self.codes_of({**foreign, "customer_niu": "M099900011111Z"}), {"F3"})

    def test_f_x1_duplicate_counts_one_vat(self):
        """Two invoices with the same number: one is genuine, the VAT is lost
        on the duplicate only."""
        found = self.run_f([inv(), inv(id=2)])["F-X1"]
        self.assertEqual([f["impact"] for f in found], [0, 192_500])
        self.assertIn("First occurrence", found[0]["evidence"])
        self.assertNotIn("First occurrence", found[1]["evidence"])
        three = self.run_f([inv(), inv(id=2), inv(id=3)])["F-X1"]
        self.assertEqual(sum(f["impact"] for f in three), 2 * 192_500)

    def test_vat_counted_once(self):
        found = self.run_f([inv(dgi_reference="", supplier_fca_active="no")])
        self.assertEqual(set(found), {"F7", "F8"})
        self.assertEqual(found["F7"][0]["impact"], 192_500)
        self.assertEqual(found["F7"][0]["severity"], "critical")
        self.assertEqual(found["F8"][0]["impact"], 0)
        self.assertIn("VAT counted under F7", found["F8"][0]["evidence"])

    def test_f11_account_nature(self):
        laptop = inv(id=2, description="Ordinateur portable", account_code="605400")
        supplies = inv(
            id=3, invoice_number="F-3", description="Fournitures de bureau", account_code="604700"
        )
        wrong_class = inv(id=4, invoice_number="F-4", account_code="401000")
        found = self.run_f([laptop, supplies, wrong_class])["F11"]
        self.assertEqual(len(found), 2)
        self.assertIn("capitalise", found[0]["evidence"])
        self.assertIn("not an asset, stock or expense", found[1]["evidence"])
        gl = [
            gl_line("2024-05-02", "605000", debit=1_000_000, ref="E1"),
            gl_line("2024-05-02", "401000", credit=1_192_500, ref="E1"),
        ]
        found = self.run_f([inv(entry_ref="E1")], gl=gl)
        self.assertIn("debits 605000, not 601100", found["F11"][0]["evidence"])
        self.assertNotIn("F11", self.run_f([inv(entry_ref="E1", account_code="605")], gl=gl))

    def test_f11_goods_for_resale_and_services(self):
        """What a trader buys to sell reads like an asset: purchases of goods
        (601), raw materials (602) and packaging (608) are not tested on their
        description. Services about a building or a machine are expenses."""
        goods = [
            inv(id=2, description="Pompes de surface et surpresseurs", account_code="601100"),
            inv(id=3, invoice_number="F-3", description="Carrelage grès cérame 60x60"),
            inv(id=4, invoice_number="F-4", description="Moteurs", account_code="602100"),
        ]
        self.assertNotIn("F11", self.run_f(goods))
        services = [
            inv(id=5, description="Gardiennage magasin et dépôt 09/2024", account_code="637100"),
            inv(id=6, invoice_number="F-6", description="Nettoyage bureaux", account_code="624000"),
        ]
        self.assertNotIn("F11", self.run_f(services))
        # The same pump expensed outside the purchases of goods is flagged.
        pump = inv(id=7, description="Pompes de surface et surpresseurs", account_code="605600")
        self.assertIn("capitalise", self.run_f([pump])["F11"][0]["evidence"])

    def test_f12_invoice_traced_to_ledger(self):
        gl = [
            gl_line("2024-05-02", "601100", debit=1_000_000, ref="E1"),
            gl_line("2024-05-02", "445200", debit=192_500, ref="E1"),
            gl_line("2024-05-02", "401000", credit=1_192_500, ref="E1"),
        ]
        self.assertNotIn("F12", self.run_f([inv(entry_ref="E1")], gl=gl))
        found = self.run_f([inv(entry_ref="E9")], gl=gl)["F12"]
        self.assertIn("not found", found[0]["evidence"])
        found = self.run_f([inv(entry_ref="E1", amount_total=1_300_000)], gl=gl)
        self.assertIn("credits the supplier", found["F12"][0]["evidence"])
        self.assertNotIn("F12", self.run_f([inv(entry_ref="E9")]), "no ledger, no check")

    def test_f13_cash_settlement(self):
        is_rate = self.r["is_rate_reduced"]  # turnover 10 M: reduced rate
        found = self.run_f([inv(payment_method="cash")])["F13"]
        self.assertEqual(found[0]["impact"], round(1_000_000 * is_rate))
        split = [
            gl_line("2024-05-10", "571000", credit=90_000, label="Règlement F-2024-001"),
            gl_line("2024-05-11", "571000", credit=90_000, label="Solde F-2024-001"),
            gl_line("2024-05-11", "571000", credit=90_000, label="Règlement F-2024-0012"),
        ]
        found = self.run_f([inv()], gl=split)["F13"]
        self.assertIn(f"2 cash payment(s) for {core.fmt(180_000)}", found[0]["evidence"])
        self.assertIn("split", found[0]["evidence"])
        self.assertEqual(found[0]["impact"], round(1_000_000 * is_rate))
        single = [gl_line("2024-05-10", "571000", credit=1_192_500, label="F-2024-001")]
        found = self.run_f([inv()], gl=single)["F13"]
        self.assertEqual(found[0]["impact"], 0)
        self.assertIn("C4", found[0]["evidence"])
        self.assertNotIn("F13", self.run_f([inv()]))


@tagged("post_install", "-at_install", "verifiscale")
class TestCatG(EngineCase):
    def make(self, tb=None, gl=None, returns=(), proofs=(), **kw):
        data = self.data(tb=tb if tb is not None else balanced_tb(), gl=gl)
        data.returns = list(returns)
        data.proofs = list(proofs)
        data.taxpayer = dict(TAXPAYER)
        for key, value in kw.items():
            setattr(data, key, value)
        return data

    def test_g1_turnover(self):
        monthly = [ret("tva", m, base=10_000_000 / 12) for m in range(1, 13)]
        self.assertEqual(cat_g.g1_turnover(self.make(returns=monthly), 2024), [])
        low = monthly[:-1] + [ret("tva", 12, base=0)]
        found = cat_g.g1_turnover(self.make(returns=low), 2024)
        self.assertEqual(found[0]["base"], round(10_000_000 / 12))
        # No impact: the VAT not declared is measured on the VAT accounts and
        # carried by D27 (it was counted twice when G1 also carried it).
        self.assertEqual(found[0]["impact"], 0)
        self.assertIn(f"{core.fmt(10_000_000 / 12 * 0.1925)}: see D27", found[0]["evidence"])
        annual = monthly + [ret("tva", 12, base=9_000_000, kind="annual")]
        found = cat_g.g1_turnover(self.make(returns=annual), 2024)
        self.assertIn(f"annual return {core.fmt(9_000_000)}", found[0]["evidence"])
        self.assertEqual(found[0]["impact"], 0, "monthly returns match the books")
        self.assertEqual(cat_g.g1_turnover(self.make(), 2024), [])

    def test_g3_gross_margin(self):
        self.assertEqual(cat_g.g3_gross_margin(self.make(), 2024), [])
        tb = balanced_tb() + [tb_line("601200", cd=5_000_000), tb_line("521100", cc=5_000_000)]
        found = cat_g.g3_gross_margin(self.make(tb=tb), 2024)
        self.assertIn("below cost", found[0]["evidence"])
        data = self.make()
        data.rates = {**data.rates, "sector_margin_benchmarks": {"commerce": (0.10, 0.30)}}
        found = cat_g.g3_gross_margin(data, 2024)
        self.assertIn("'commerce' sector range", found[0]["evidence"])

    def test_g4_ratio_changes(self):
        data = self.make()
        data.tb[2023] = balanced_tb()
        self.assertEqual(cat_g.g4_ratio_changes(data, 2024), [])
        data.tb[2023] = balanced_tb() + [tb_line("661000", cd=1_000_000), tb_line("421000", cc=1e6)]
        found = cat_g.g4_ratio_changes(data, 2024)
        self.assertIn("Personnel / turnover 10.0% → 0.0%", found[0]["evidence"])
        self.assertEqual(cat_g.g4_ratio_changes(self.make(), 2024), [], "no prior year")

    def test_g5_stock_consistency(self):
        tb = balanced_tb() + [tb_line("311000", cd=500_000, od=1_000_000)]
        self.assertEqual(cat_g.g5_stock_consistency(self.make(tb=tb), 2024), [])
        tb = balanced_tb() + [tb_line("311000", cd=9_000_000, od=1_000_000)]
        found = cat_g.g5_stock_consistency(self.make(tb=tb), 2024)
        self.assertIn("exceeds what was available", found[0]["evidence"])
        tb = [r for r in balanced_tb() if r["account_code"] != "701000"]
        found = cat_g.g5_stock_consistency(self.make(tb=tb), 2024)
        self.assertIn("no sale of goods", found[0]["evidence"])
        self.assertEqual(found[0]["base"], 6_000_000)

    def test_g6_treasury(self):
        gl = [gl_line("2024-02-01", "521000", debit=3_650_000)]
        self.assertEqual(cat_g.g6_treasury(self.make(gl=gl), 2024), [])
        gl = [gl_line("2024-02-01", "521000", debit=3_000_000)]
        found = cat_g.g6_treasury(self.make(gl=gl), 2024)
        self.assertEqual(found[0]["base"], 650_000)
        tb = balanced_tb() + [tb_line("585000", cd=40_000), tb_line("401000", cc=40_000)]
        found = cat_g.g6_treasury(self.make(tb=tb), 2024)
        self.assertIn("Internal transfers", found[0]["evidence"])
        # The opening entry of the ledger is a balance, not a flow.
        gl = [
            gl_line("2024-01-01", "521000", debit=5_000_000, journal="AN", label="À nouveaux"),
            gl_line("2024-02-01", "521000", debit=3_650_000),
        ]
        self.assertEqual(cat_g.g6_treasury(self.make(gl=gl), 2024), [])

    def test_g8_g2_settled_vat_and_exports(self):
        """VAT settled every month leaves 443 and 445 empty: G8 and G2 read
        the VAT before its settlement. Sales outside the Region (7012) are
        exports and bear no VAT."""
        tb = [
            tb_line("701100", cc=8_000_000),
            tb_line("701200", cc=2_000_000),
            tb_line("601000", cd=6_000_000),
            tb_line("443100", pd=1_540_000, pc=1_540_000),
            tb_line("445200", pd=1_155_000, pc=1_155_000),
            tb_line("444100", cc=385_000),
        ]
        self.assertEqual(cat_g.g8_vat_collected(self.make(tb=tb), 2024), [])
        self.assertEqual(cat_g.g2_vat_deductible(self.make(tb=tb), 2024), [])
        # With the ledger, the settlement entries are read entry by entry.
        gl = [
            gl_line("2024-12-31", "443100", debit=1_540_000, ref="L1"),
            gl_line("2024-12-31", "445200", credit=1_155_000, ref="L1"),
            gl_line("2024-12-31", "444100", credit=385_000, ref="L1"),
        ]
        self.assertEqual(cat_g.g8_vat_collected(self.make(tb=tb, gl=gl), 2024), [])
        # VAT collected on half of the local sales only.
        tb[3] = tb_line("443100", pd=770_000, pc=770_000)
        tb[5] = tb_line("444900", cd=385_000)
        found = cat_g.g8_vat_collected(self.make(tb=tb), 2024)
        self.assertEqual(found[0]["impact"], 770_000)
        self.assertEqual(found[0]["base"], 4_000_000)
        self.assertIn("less exports", found[0]["evidence"])
        # Deductible VAT above the rate on purchases.
        tb[4] = tb_line("445200", pd=1_500_000, pc=1_500_000)
        tb[5] = tb_line("444900", cd=730_000)
        found = cat_g.g2_vat_deductible(self.make(tb=tb), 2024)
        self.assertEqual(found[0]["impact"], 1_500_000 - 1_155_000)

    def test_g7_payroll_returns(self):
        tb = balanced_tb() + [tb_line("661100", cd=12_000_000), tb_line("422000", cc=12e6)]
        irpp = [ret("irpp", m, base=1_000_000) for m in range(1, 13)]
        self.assertEqual(cat_g.g7_payroll_returns(self.make(tb=tb, returns=irpp), 2024), [])
        found = cat_g.g7_payroll_returns(self.make(tb=tb, returns=irpp[:10]), 2024)
        self.assertIn(f"salaries not declared {core.fmt(2_000_000)}", found[0]["evidence"])
        cnps = [ret("cnps", m, base=800_000) for m in range(1, 13)]
        self.assertEqual(cat_g.g7_payroll_returns(self.make(tb=tb, returns=cnps), 2024), [])
        self.assertEqual(cat_g.g7_payroll_returns(self.make(tb=tb), 2024), [])

    def test_g9_cycles(self):
        gl = [
            gl_line("2024-03-01", "411000", debit=2_000_000),
            gl_line("2024-03-20", "401000", credit=2_000_000),
        ]
        for line in gl:
            line["partner"] = "Ets KAMGA SARL"
        found = cat_g.g9_cycles(self.make(gl=gl), 2024)
        self.assertEqual(found[0]["base"], 2_000_000)
        gl[1]["credit"] = 1_500_000
        self.assertEqual(cat_g.g9_cycles(self.make(gl=gl), 2024), [])

    def test_g10_tax_effort(self):
        data = self.make(
            returns=[ret("tva", 1, tax_due=300_000), ret("tva", 1, year=2023, tax_due=1e6)]
        )
        data.tb[2023] = balanced_tb()
        found = cat_g.g10_tax_effort(data, 2024)
        self.assertIn("down from 10.00%", found[0]["evidence"])
        data.rates = {**data.rates, "sector_tax_effort_benchmarks": {"commerce": 0.02}}
        self.assertEqual(cat_g.g10_tax_effort(data, 2024), [])
        self.assertEqual(cat_g.g10_tax_effort(self.make(), 2024), [])

    def test_g11_is_instalments(self):
        due = 10_000_000 * 0.022
        paid = [ret("is_instalment", m, tax_due=due / 12, tax_paid=due / 12) for m in range(1, 13)]
        self.assertEqual(cat_g.g11_is_instalments(self.make(returns=paid), 2024), [])
        found = cat_g.g11_is_instalments(self.make(returns=paid[:6]), 2024)
        self.assertEqual(found[0]["impact"], round(due / 2))
        loose = [
            {
                "return_id": None,
                "tax_type": "is_instalment",
                "date": D(2025, 1, 15),
                "amount": due / 2,
                "reference": "",
            }
        ]
        data = self.make(returns=paid[:6], proofs=loose)
        self.assertEqual(cat_g.g11_is_instalments(data, 2024), [])
        self.assertEqual(cat_g.g11_is_instalments(self.make(), 2024), [])

    def test_g11_does_not_count_twice(self):
        """The detailed controls carry the amounts when they have their data:
        C2-1 (ledger) the instalments declared below the rate, C20-1 (payment
        proofs) the declared instalments left unpaid."""
        due = 10_000_000 * 0.022
        month = due / 12
        declared = [ret("is_instalment", m, tax_due=month, tax_paid=month) for m in range(1, 13)]
        declared[7]["tax_paid"] = 0  # August declared, never paid
        proofs = [
            {
                "return_id": r["id"],
                "tax_type": "is_instalment",
                "date": D(2024, 2, 15),
                "amount": month,
                "reference": "",
            }
            for r in declared
            if r["tax_paid"]
        ]
        found = cat_g.g11_is_instalments(self.make(returns=declared), 2024)
        self.assertEqual(found[0]["impact"], round(month))  # no proofs: only G11 sees it
        found = cat_g.g11_is_instalments(self.make(returns=declared, proofs=proofs), 2024)
        self.assertEqual((found[0]["impact"], found[0]["base"]), (0, round(month)))
        self.assertIn("C20-1", found[0]["evidence"])
        # Six months declared and paid: the other six are C2-1's with the ledger.
        gl = [gl_line("2024-09-10", "701000", credit=10_000_000)]
        found = cat_g.g11_is_instalments(self.make(returns=declared[:6], gl=gl), 2024)
        self.assertEqual((found[0]["impact"], found[0]["base"]), (0, round(due / 2)))
        self.assertIn("C2-1", found[0]["evidence"])

    def test_g12_dividends(self):
        gl = [
            gl_line("2024-06-30", "465000", credit=1_000_000),
            gl_line("2024-06-30", "121000", debit=1_000_000),
        ]
        other = [ret("tva", 1, tax_due=1)]

        def general(**kw):
            """Turnover above the reduced-rate limit: 16.5 %."""
            d = self.make(gl=gl, **kw)
            d.rates["ircm_dividend_reduced_turnover_limit"] = 1_000_000
            return d

        found = cat_g.g12_dividends(general(returns=other), 2024)
        self.assertEqual(found[0]["impact"], 165_000)
        declared = other + [ret("ircm", 7, tax_due=165_000)]
        self.assertEqual(cat_g.g12_dividends(general(returns=declared), 2024), [])
        self.assertEqual(cat_g.g12_dividends(general(), 2024), [], "no returns captured")
        # IRCM withheld at 10 % on the dividends; the IRCM declared on interest
        # in December must not hide the shortfall.
        low = other + [
            ret("ircm", 7, base=1_000_000, tax_due=100_000),
            ret("ircm", 12, base=300_000, tax_due=49_500),
        ]
        found = cat_g.g12_dividends(general(returns=low), 2024)
        self.assertEqual(found[0]["impact"], 65_000)
        self.assertIn("07/2024 base", found[0]["evidence"])
        self.assertNotIn("12/2024 base", found[0]["evidence"])

    def test_g12_dividends_reduced_and_tax_haven_rates(self):
        """CGI 2026 art. 70: 10 % + CAC when turnover is at most 3 bn (here
        10 M); 30 % + CAC on the share held from a tax haven."""
        gl = [
            gl_line("2024-06-30", "465000", credit=1_000_000),
            gl_line("2024-06-30", "121000", debit=1_000_000),
        ]
        other = [ret("tva", 1, tax_due=1)]
        found = cat_g.g12_dividends(self.make(gl=gl, returns=other), 2024)
        self.assertEqual(found[0]["impact"], 110_000)
        self.assertIn("within", found[0]["evidence"])
        declared = other + [ret("ircm", 7, base=1_000_000, tax_due=110_000)]
        self.assertEqual(cat_g.g12_dividends(self.make(gl=gl, returns=declared), 2024), [])
        # 40 % held from a tax haven: 0.4 × 33 % + 0.6 × 11 % = 19.8 %
        haven = self.make(gl=gl, returns=declared)
        haven.taxpayer["shareholders"] = [
            {"name": "OFFSHORE HOLDING LTD", "percentage": 40.0, "tax_haven": True},
            {"name": "M. NJOYA", "percentage": 60.0, "tax_haven": False},
        ]
        found = cat_g.g12_dividends(haven, 2024)
        self.assertEqual(found[0]["impact"], 198_000 - 110_000)
        self.assertIn("tax havens", found[0]["evidence"])

    def test_g13_rents(self):
        tb = balanced_tb() + [tb_line("622200", cd=2_400_000), tb_line("401000", cc=2_400_000)]
        other = [ret("tva", 1, tax_due=1)]
        found = cat_g.g13_rents(self.make(tb=tb, returns=other), 2024)
        self.assertEqual(found[0]["base"], 2_400_000)
        declared = other + [ret("rent_withholding", 1, tax_due=360_000)]
        self.assertEqual(cat_g.g13_rents(self.make(tb=tb, returns=declared), 2024), [])
        self.assertEqual(cat_g.g13_rents(self.make(tb=tb), 2024), [])

    def test_g14_foreign_services(self):
        gl = [
            gl_line(
                "2024-04-01",
                "632400",
                debit=1_000_000,
                label="Assistance technique société non-résidente",
            )
        ]
        other = [ret("tva", 1, tax_due=1)]
        found = cat_g.g14_foreign_services(self.make(gl=gl, returns=other), 2024)
        self.assertEqual(found[0]["impact"], 150_000)
        self.assertIn("no TSR declared", found[0]["evidence"])
        declared = other + [ret("tsr", 4, tax_due=150_000)]
        self.assertEqual(cat_g.g14_foreign_services(self.make(gl=gl, returns=declared), 2024), [])
        gl[0]["label"] = "Honoraires cabinet local"
        self.assertEqual(cat_g.g14_foreign_services(self.make(gl=gl, returns=other), 2024), [])

    def test_clean_sample_raises_no_g_finding(self):
        findings, _skipped = core.run(self.make(), categories=["G"])
        self.assertEqual(findings, [])
        self.assertTrue(all(code in core.REGISTRY for code in ("F3", "F14", "G1", "G14")))
        self.assertIs(cat_f.f13_cash_settlement, core.REGISTRY["F13"].func)
