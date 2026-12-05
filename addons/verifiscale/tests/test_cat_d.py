"""Tests of the catalogue controls of category D (VAT), on engine data."""

import datetime

from odoo.tests import BaseCase, tagged

from ..engine import core, rates
from ..engine.controls import cat_d
from .test_engine import balanced_tb, gl_line, tb_line

D = datetime.date


def vat_return(month, base=0.0, tax_due=0.0, filed=None, rid=None, year=2024, kind="monthly"):
    return {
        "id": rid or month,
        "tax_type": "tva",
        "document_kind": kind,
        "period": D(year, month, 1),
        "fiscal_year": year,
        "base": base,
        "tax_due": tax_due,
        "tax_paid": 0.0,
        "date_filed": filed,
        "reference": "",
    }


def split_return(
    month, base, collected=0.0, deductible=0.0, deductible_assets=0.0, credit_forward=0.0
):
    """A VAT return entered with the split printed on it; tax_due follows."""
    ret = vat_return(month, base, collected - deductible - deductible_assets - credit_forward)
    ret.update(
        vat_collected=collected,
        vat_deductible=deductible,
        vat_deductible_assets=deductible_assets,
        vat_credit_forward=credit_forward,
    )
    return ret


def proof(rid, date, amount, tax_type="tva"):
    return {"return_id": rid, "tax_type": tax_type, "date": date, "amount": amount, "reference": ""}


def invoice(**vals):
    inv = {
        "id": 1,
        "supplier_name": "SUP",
        "supplier_niu": "M012345678901A",
        "invoice_number": "F1",
        "invoice_date": D(2024, 3, 1),
        "description": "Fournitures",
        "amount_untaxed": 1_000_000,
        "amount_vat": 192_500,
        "amount_total": 1_192_500,
        "supplier_regime": "reel",
        "supplier_fca_active": "yes",
        "dgi_reference": "DGI-1",
        "vat_exempt": False,
        "payment_method": "bank",
        "payment_date": D(2024, 3, 10),
        "vat_deduction_date": D(2024, 3, 31),
        "account_code": "604000",
        "entry_ref": "",
        "is_import": False,
        "customs_ref": "",
        "customs_value": 0.0,
    }
    inv.update(vals)
    return inv


def sale(month, amount, vat, ref):
    date = f"2024-{month:02d}-10"
    return [
        gl_line(date, "411000", debit=amount + vat, ref=ref),
        gl_line(date, "701000", credit=amount, ref=ref),
        gl_line(date, "443100", credit=vat, ref=ref),
    ]


def purchase(month, amount, vat, ref, account="601000", label=""):
    date = f"2024-{month:02d}-12"
    return [
        gl_line(date, account, debit=amount, ref=ref, label=label),
        gl_line(date, "445200", debit=vat, ref=ref, label=label),
        gl_line(date, "401000", credit=amount + vat, ref=ref, label=label),
    ]


def settlement(month, collected, deducted, ref, vat_account="445200"):
    """Monthly VAT settlement (liquidation): 443 and 445 cleared into 4441
    (VAT payable) or 4449 (VAT credit)."""
    date = f"2024-{month:02d}-28"
    net = collected - deducted
    label = f"Liquidation TVA {month:02d}/2024"
    return [
        gl_line(date, "443100", debit=collected, ref=ref, label=label),
        gl_line(date, vat_account, credit=deducted, ref=ref, label=label),
        gl_line(
            date,
            "444100" if net >= 0 else "444900",
            debit=max(-net, 0),
            credit=max(net, 0),
            ref=ref,
            label=label,
        ),
    ]


def opening(code, debit=0.0, credit=0.0):
    """Line of the opening entry (à-nouveaux) a ledger export starts with."""
    return gl_line(
        "2024-01-01",
        code,
        debit=debit,
        credit=credit,
        ref="AN1",
        journal="AN",
        label="À nouveaux au 01/01/2024",
    )


@tagged("post_install", "-at_install", "verifiscale")
class TestCatD(BaseCase):
    def data(self, tb=None, gl=None, fa=None, invoices=None, returns=(), proofs=(), **kw):
        d = core.CaseData(years=[2024], rates=rates.get_rates(2024))
        for attr, value in (("tb", tb), ("gl", gl), ("fa", fa), ("invoices", invoices)):
            if value is not None:
                getattr(d, attr)[2024] = value
        d.returns = list(returns)
        d.proofs = list(proofs)
        for key, value in kw.items():
            setattr(d, key, value)
        return d

    def run_code(self, data, code):
        findings, _skipped = core.run(data, codes=[code])
        return findings

    def assertFlags(self, data, code, count=1):
        found = self.run_code(data, code)
        self.assertEqual(len(found), count, found)
        return found

    # ------------------------------------------------------------ registry
    def test_registry(self):
        expected = {
            "D1": ("CGI art. 142", "high"),
            "D4": ("CGI art. 143", "critical"),
            "D5": ("CGI art. 143 + 149 (2)", "high"),
            "D10": ("CGI art. 147", "critical"),
            "D17": ("CGI art. 149", "critical"),
            "D19": ("LPF art. M 2", "critical"),
            "D25": ("CGI art. 130 bis + 149", "high"),
        }
        for code, (ref, severity) in expected.items():
            self.assertEqual(core.REGISTRY[code].legal_ref, ref)
            self.assertEqual(core.REGISTRY[code].severity, severity)
        for code in (
            *("D1", "D2", "D4", "D5", "D6", "D7", "D9", "D10", "D12", "D14", "D15", "D16"),
            *("D17", "D18", "D19", "D20", "D21-1", "D21-2", "D22", "D23", "D24", "D25"),
            *("D26", "D27"),
        ):
            self.assertIn(code, core.REGISTRY)

    def test_clean_sample(self):
        """The clean engine sample (TB only, no returns) raises no D finding."""
        findings, _skipped = core.run(self.data(tb=balanced_tb()), categories=["D"])
        self.assertEqual(findings, [])

    # --------------------------------------------------------------- D1
    def test_d1_rate(self):
        gl = sale(1, 1_000_000, 192_500, "S1") + sale(2, 1_000_000, 180_000, "S2")
        found = self.assertFlags(self.data(gl=gl), "D1")
        self.assertIn("S2", found[0]["evidence"])
        self.assertNotIn("S1:", found[0]["evidence"])
        self.assertEqual(found[0]["impact"], 12_500)
        self.assertFlags(self.data(gl=sale(1, 1_000_000, 192_500, "S1")), "D1", 0)

    # --------------------------------------------------------------- D2
    def test_d2_regime(self):
        tb = [tb_line("701000", cc=60_000_000), tb_line("443100", cc=1_000_000)]
        found = self.assertFlags(self.data(tb=tb, taxpayer={"regime": "simplifie"}), "D2", 2)
        self.assertEqual(found[0]["base"], 1_000_000)
        self.assertFlags(self.data(tb=tb, taxpayer={"regime": "reel"}), "D2", 0)
        small = [tb_line("701000", cc=10_000_000)]
        self.assertFlags(self.data(tb=small, taxpayer={"regime": "simplifie"}), "D2", 0)

    # --------------------------------------------------------------- D4
    def test_d4_conditions(self):
        invoices = [
            invoice(),
            invoice(id=2, invoice_number="F2", supplier_fca_active="no"),
            invoice(id=3, invoice_number="F3", payment_method="cash"),
            invoice(id=4, invoice_number="F4", dgi_reference=""),
            invoice(id=5, invoice_number="F5", supplier_regime="simplified"),
            invoice(
                id=6,
                invoice_number="F6",
                invoice_date=D(2021, 3, 1),
                vat_deduction_date=D(2024, 3, 31),
            ),
            invoice(id=7, invoice_number="F7", vat_exempt=True, dgi_reference=""),
            invoice(
                id=8,
                invoice_number="F8",
                payment_method="cash",
                amount_untaxed=50_000,
                amount_vat=9_625,
                amount_total=59_625,
            ),
        ]
        found = self.assertFlags(self.data(invoices=invoices), "D4", 5)
        # The VAT of an irregular invoice is counted once, by the first
        # category F control it fails (invoice_checks): D4 lists the invoice
        # without counting its VAT again. The test invoices carry no customer
        # NIU: F1 comes first.
        self.assertEqual({f["impact"] for f in found}, {0})
        self.assertEqual({f["base"] for f in found}, {1_000_000})
        self.assertIn("FCA", found[0]["evidence"])
        self.assertIn("VAT counted under F1", found[0]["evidence"])
        self.assertFlags(self.data(invoices=[invoice()]), "D4", 0)

    def test_d4_dgi_reference_scope(self):
        """Like F7: no DGI reference is expected on a foreign invoice, nor
        before e-invoicing started."""
        imported = invoice(is_import=True, dgi_reference="", customs_ref="DAU-1")
        self.assertFlags(self.data(invoices=[imported]), "D4", 0)
        early = self.data(invoices=[invoice(dgi_reference="")])
        self.assertFlags(early, "D4")
        early.rates = {**early.rates, "e_invoicing_start": D(2025, 1, 1)}
        self.assertFlags(early, "D4", 0)

    # --------------------------------------------------------------- D5
    def test_d5_withheld(self):
        gl = [
            gl_line("2024-04-30", "444900", debit=50_000, label="TVA retenue à la source MINFI"),
            gl_line("2024-04-30", "411000", credit=50_000, label="TVA retenue à la source MINFI"),
        ]
        found = self.assertFlags(self.data(gl=gl), "D5")
        self.assertEqual(found[0]["base"], 50_000)
        self.assertFlags(self.data(gl=purchase(1, 100_000, 19_250, "P1")), "D5", 0)

    # --------------------------------------------------------------- D6
    def test_d6_excluded(self):
        gl = purchase(1, 1_000_000, 192_500, "P1", label="Hôtel Hilton séminaire")
        gl += purchase(2, 400_000, 77_000, "P2", account="638300")
        gl += purchase(3, 500_000, 96_250, "P3", label="Location véhicule utilitaire")
        gl += purchase(4, 500_000, 96_250, "P4", label="Réception marchandises")
        found = self.assertFlags(self.data(gl=gl), "D6")
        self.assertEqual(found[0]["impact"], 192_500 + 77_000)
        self.assertNotIn("P3", found[0]["evidence"])
        invoices = [
            invoice(description="Location voiture de tourisme"),
            invoice(id=2, invoice_number="F2", description="Ciment"),
        ]
        found = self.assertFlags(self.data(invoices=invoices), "D6")
        self.assertEqual(found[0]["impact"], 192_500)
        self.assertFlags(self.data(gl=purchase(1, 100_000, 19_250, "P1")), "D6", 0)

    # --------------------------------------------------------------- D7
    def test_d7_reexport(self):
        invoices = [invoice(is_import=True, description="Pièces réexportées vers le Tchad")]
        found = self.assertFlags(self.data(invoices=invoices), "D7")
        self.assertEqual(found[0]["impact"], 192_500)
        gl = purchase(1, 1_000_000, 192_500, "P1", label="Marchandises en ré-exportation")
        self.assertFlags(self.data(gl=gl), "D7")
        self.assertFlags(self.data(invoices=[invoice(is_import=True)]), "D7", 0)

    # --------------------------------------------------------------- D9
    def test_d9_disposal(self):
        truck = {
            "asset_code": "T1",
            "name": "Camion",
            "account_code": "245000",
            "acquisition_date": D(2022, 6, 1),
            "gross_value": 10_000_000,
        }
        old = {**truck, "asset_code": "T0", "acquisition_date": D(2015, 1, 1)}
        kept = {**truck, "asset_code": "K1", "name": "Bureau"}
        gl = [
            gl_line("2024-05-01", "521000", debit=4_000_000, ref="C1"),
            gl_line("2024-05-01", "822000", credit=4_000_000, ref="C1"),
        ]
        data = self.data(fa=[kept], gl=gl)
        data.fa[2023] = [truck, old]
        found = self.assertFlags(data, "D9")
        # 2 years elapsed: 10 M × 19.25 % × 3/5
        self.assertEqual(found[0]["impact"], 1_155_000)
        self.assertNotIn("T0", found[0]["evidence"])
        taxed = [
            gl_line("2024-05-01", "521000", debit=4_770_000, ref="C1"),
            gl_line("2024-05-01", "822000", credit=4_000_000, ref="C1"),
            gl_line("2024-05-01", "443100", credit=770_000, ref="C1"),
        ]
        data = self.data(fa=[kept], gl=taxed)
        data.fa[2023] = [truck]
        self.assertFlags(data, "D9", 0)

    # -------------------------------------------------------------- D10
    def test_d10_prorata(self):
        tb = [
            tb_line("701000", cc=100_000_000),
            tb_line("445200", cd=1_000_000),
        ]
        low = [vat_return(m, base=500_000) for m in range(1, 13)]
        found = self.assertFlags(self.data(tb=tb, returns=low), "D10")
        self.assertEqual(found[0]["impact"], 1_000_000)
        high = [vat_return(m, base=8_000_000) for m in range(1, 13)]
        self.assertFlags(self.data(tb=tb, returns=high), "D10", 0)
        self.assertFlags(self.data(tb=tb, returns=low[:11]), "D10", 0)

    # -------------------------------------------------------------- D12
    def test_d12_cash_refund(self):
        tb = [tb_line("444900", cd=100_000)]
        invoices = [invoice(payment_method="cash"), invoice(id=2, invoice_number="F2")]
        found = self.assertFlags(self.data(tb=tb, invoices=invoices), "D12")
        # The VAT of the cash invoice is already counted as not deductible by
        # the invoice checks (category F): D12 reports it without impact.
        self.assertEqual((found[0]["impact"], found[0]["base"]), (0, 192_500))
        self.assertIn("counted by the invoice checks", found[0]["evidence"])
        self.assertFlags(self.data(tb=[], invoices=invoices), "D12", 0)
        self.assertFlags(self.data(tb=tb, invoices=invoices[1:]), "D12", 0)
        # A regular invoice below the cash limit: its VAT stays deductible but
        # cannot back the refund, up to the credit.
        regular = {
            "supplier_address": "BP 1 Douala",
            "supplier_rccm": "RC/DLA/2015/B/1",
            "customer_name": "ALPHA",
            "customer_niu": "M051300067890B",
        }
        small = invoice(
            payment_method="cash",
            amount_untaxed=50_000,
            amount_vat=9_625,
            amount_total=59_625,
            **regular,
        )
        found = self.assertFlags(self.data(tb=tb, invoices=[small]), "D12")
        self.assertEqual(found[0]["impact"], 9_625)

    # -------------------------------------------------------------- D14
    def test_d14_nil_returns(self):
        gl = sale(1, 1_000_000, 192_500, "S1")
        found = self.assertFlags(self.data(gl=gl, returns=[vat_return(1), vat_return(2)]), "D14")
        self.assertIn("01/2024", found[0]["evidence"])
        self.assertNotIn("02/2024", found[0]["evidence"])
        ok = [vat_return(1, base=1_000_000, tax_due=192_500)]
        self.assertFlags(self.data(gl=gl, returns=ok), "D14", 0)

    # ------------------------------------------------- D15, D22, D23, D27
    def ledger(self):
        return sale(1, 1_000_000, 192_500, "S1") + purchase(1, 500_000, 96_250, "P1")

    def test_d15_net_vat(self):
        found = self.assertFlags(
            self.data(gl=self.ledger(), returns=[vat_return(1, 1_000_000, 50_000)]), "D15"
        )
        self.assertEqual(found[0]["base"], 46_250)
        self.assertEqual(found[0]["impact"], 0)
        ok = [vat_return(1, 1_000_000, 96_250)]
        self.assertFlags(self.data(gl=self.ledger(), returns=ok), "D15", 0)

    def test_settlement_and_opening_entries_are_not_vat(self):
        """Books that settle VAT every month (443 and 445 cleared into 444)
        and a ledger that starts with the opening entries: the VAT of a month
        is what was invoiced and deducted, not what the settlement cleared nor
        the balances carried forward."""
        gl = (
            [opening("444100", credit=300_000), opening("521000", debit=300_000)]
            + self.ledger()
            + settlement(1, 192_500, 96_250, "L1")
        )
        tb = [tb_line("443100", pd=192_500, pc=192_500), tb_line("445200", pd=96_250, pc=96_250)]
        tb.append(tb_line("444100", cc=96_250))
        exact = [split_return(1, 1_000_000, collected=192_500, deductible=96_250)]
        for code in ("D14", "D15", "D16", "D22", "D23", "D24", "D27"):
            self.assertFlags(self.data(tb=tb, gl=gl, returns=exact), code, 0)
        # Under-declared: the gaps are measured on the VAT invoiced.
        under = [split_return(1, 1_000_000, collected=150_000, deductible=96_250)]
        data = self.data(tb=tb, gl=gl, returns=under)
        self.assertEqual(self.assertFlags(data, "D22")[0]["base"], 42_500)
        self.assertEqual(self.assertFlags(data, "D15")[0]["base"], 42_500)
        self.assertEqual(self.assertFlags(data, "D27")[0]["impact"], 42_500)
        # Without the ledger, the trial balance gives the same yearly gap: the
        # net VAT settled is what 444 received.
        self.assertEqual(
            self.assertFlags(self.data(tb=tb, returns=under), "D27")[0]["impact"], 42_500
        )
        self.assertFlags(self.data(tb=tb, returns=exact), "D27", 0)

    def test_vat_books(self):
        gl = self.ledger() + settlement(1, 192_500, 96_250, "L1")
        self.assertEqual(list(cat_d._settlements(gl)), [("OD", "L1")])
        # An entry that moves 444 with accounts outside 44 is not a settlement,
        # nor is the payment of the VAT.
        other = [
            gl_line("2024-01-20", "443100", debit=192_500, ref="X1"),
            gl_line("2024-01-20", "444100", credit=100_000, ref="X1"),
            gl_line("2024-01-20", "758000", credit=92_500, ref="X1"),
            gl_line("2024-02-15", "444100", debit=96_250, ref="B1"),
            gl_line("2024-02-15", "521000", credit=96_250, ref="B1"),
        ]
        self.assertEqual(cat_d._settlements(other), {})
        tb = [
            tb_line("443100", pd=192_500, pc=192_500),
            tb_line("445200", pd=96_250, pc=96_250),
            tb_line("444100", cc=96_250),
        ]
        self.assertEqual(cat_d.vat_books(self.data(tb=tb, gl=gl), 2024), (192_500, 96_250))
        self.assertEqual(cat_d.vat_books(self.data(tb=tb), 2024), (192_500, 96_250))
        # A month in credit: the settlement debits the VAT credit (4449).
        credit_tb = [
            tb_line("443100", pd=100_000, pc=100_000),
            tb_line("445200", pd=150_000, pc=150_000),
            tb_line("444900", cd=50_000),
        ]
        self.assertEqual(cat_d.vat_books(self.data(tb=credit_tb), 2024), (100_000, 150_000))
        # Books without settlement entries: the net movements.
        plain = [tb_line("443100", cc=192_500), tb_line("445200", cd=96_250)]
        self.assertEqual(cat_d.vat_books(self.data(tb=plain), 2024), (192_500, 96_250))

    def test_d22_collected(self):
        under = [vat_return(1, 600_000, 19_250)]
        found = self.assertFlags(self.data(gl=self.ledger(), returns=under), "D22")
        self.assertEqual(found[0]["base"], 192_500 - 115_500)
        ok = [vat_return(1, 1_000_000, 96_250)]
        self.assertFlags(self.data(gl=self.ledger(), returns=ok), "D22", 0)

    def test_d23_deductible(self):
        # Declared net 50 000 on a 1 M turnover implies 142 500 deducted vs 96 250 booked.
        over = [vat_return(1, 1_000_000, 50_000)]
        found = self.assertFlags(self.data(gl=self.ledger(), returns=over), "D23")
        self.assertEqual(found[0]["base"], 46_250)
        ok = [vat_return(1, 1_000_000, 96_250)]
        self.assertFlags(self.data(gl=self.ledger(), returns=ok), "D23", 0)
        # Exempt turnover in the base: the estimate is not reliable, no flag.
        exempt = [vat_return(1, 3_000_000, 50_000)]
        self.assertFlags(self.data(gl=self.ledger(), returns=exempt), "D23", 0)

    def test_d27_synthesis(self):
        tb = [tb_line("443100", cc=2_310_000), tb_line("445200", cd=1_155_000)]
        rets = [vat_return(m, 500_000, 96_250) for m in range(1, 7)]
        found = self.assertFlags(self.data(tb=tb, returns=rets), "D27")
        self.assertEqual(found[0]["impact"], 1_155_000 - 577_500)
        full = [vat_return(m, 500_000, 96_250) for m in range(1, 13)]
        self.assertFlags(self.data(tb=tb, returns=full), "D27", 0)
        self.assertFlags(self.data(tb=tb), "D27", 0)
        # Returns entered for another year only: nothing is known of 2024
        # (the missing returns are D17's finding), no VAT is counted.
        other_year = [vat_return(m, 500_000, 96_250, year=2023) for m in range(1, 13)]
        self.assertFlags(self.data(tb=tb, returns=other_year), "D27", 0)
        self.assertFlags(self.data(tb=tb, returns=other_year), "D17")
        # Monthly returns of another tax entered for 2024, no VAT return: the
        # VAT of the books was not declared.
        payroll = [{**vat_return(1, 1_000_000, 100_000), "tax_type": "irpp"}]
        found = self.assertFlags(self.data(tb=tb, returns=payroll), "D27")
        self.assertEqual(found[0]["impact"], 1_155_000)

    # --------------------------------------------------------------- D3
    def test_d3_vat_unpaid(self):
        """The VAT of December, payable by 15 January, is not unpaid VAT."""
        tb = [tb_line("444100", cc=500_000, pd=3_000_000, pc=3_500_000)]
        december = [vat_return(12, 2_000_000, 500_000)]
        self.assertFlags(self.data(tb=tb, returns=december), "D3", 0)
        found = self.assertFlags(
            self.data(tb=tb, returns=[vat_return(12, 2_000_000, 380_000)]), "D3"
        )
        self.assertEqual(found[0]["base"], 120_000)
        # No December return: the credits of 4441 booked in December.
        gl = [
            gl_line("2024-11-30", "444100", credit=400_000, ref="L11"),
            gl_line("2024-12-15", "444100", debit=400_000, ref="B12"),
            gl_line("2024-12-31", "444100", credit=350_000, ref="L12"),
        ]
        found = self.assertFlags(self.data(tb=tb, gl=gl), "D3")
        self.assertEqual(found[0]["base"], 150_000)
        # Trial balance alone: more than two average months of VAT payable.
        self.assertFlags(self.data(tb=tb), "D3", 0)  # 500 000 < 3.5 M / 6
        late = [tb_line("444100", cc=1_500_000, pd=2_000_000, pc=3_500_000)]
        found = self.assertFlags(self.data(tb=late), "D3")
        self.assertEqual(found[0]["base"], round(1_500_000 - 3_500_000 / 6))
        # A trial balance without movements: the whole balance, as before.
        bare = [tb_line("444100", cc=500_000, pd=0, pc=0)]
        self.assertEqual(self.assertFlags(self.data(tb=bare), "D3")[0]["base"], 500_000)

    # -------------------------------------------------------------- D16
    def test_d16_turnover(self):
        gl = sale(1, 1_000_000, 192_500, "S1")
        found = self.assertFlags(self.data(gl=gl, returns=[vat_return(1, 800_000)]), "D16")
        self.assertEqual(found[0]["base"], 200_000)
        self.assertFlags(self.data(gl=gl, returns=[vat_return(1, 1_000_000)]), "D16", 0)
        tb = [tb_line("701000", cc=12_000_000)]
        annual = vat_return(1, 11_000_000, kind="annual", rid=99)
        annual["tax_type"] = "other"
        self.assertFlags(self.data(tb=tb, returns=[annual]), "D16")
        annual["base"] = 12_000_000
        self.assertFlags(self.data(tb=tb, returns=[annual]), "D16", 0)
        # The base of the annual income tax return is the taxable result
        # (C22), not a turnover.
        income_tax = {**annual, "tax_type": "is", "base": 1_500_000}
        self.assertFlags(self.data(tb=tb, returns=[income_tax]), "D16", 0)

    def test_d16_other_taxable_income(self):
        """The VAT base also holds the proceeds of asset disposals (82) and
        other operating income (75): declared above the sales up to them is
        regular, beyond is turnover declared and not booked."""
        gl = sale(1, 1_000_000, 192_500, "S1") + [
            gl_line("2024-01-20", "485000", debit=596_250, ref="C1"),
            gl_line("2024-01-20", "822000", credit=500_000, ref="C1"),
            gl_line("2024-01-20", "443100", credit=96_250, ref="C1"),
        ]
        self.assertFlags(self.data(gl=gl, returns=[vat_return(1, 1_500_000)]), "D16", 0)
        self.assertFlags(self.data(gl=gl, returns=[vat_return(1, 1_000_000)]), "D16", 0)
        found = self.assertFlags(self.data(gl=gl, returns=[vat_return(1, 1_800_000)]), "D16")
        self.assertEqual(found[0]["base"], 300_000)
        self.assertIn("declared and not booked", found[0]["evidence"])
        # Trial balance alone, the 12 months declared.
        tb = [tb_line("701000", cc=12_000_000), tb_line("822000", cc=500_000)]
        twelve = [vat_return(m, 1_000_000) for m in range(1, 12)] + [vat_return(12, 1_500_000)]
        self.assertFlags(self.data(tb=tb, returns=twelve), "D16", 0)

    # -------------------------------------------------------------- D17
    def test_d17_missing(self):
        rets = [vat_return(m) for m in range(1, 11)]
        found = self.assertFlags(self.data(returns=rets), "D17")
        self.assertIn("11, 12", found[0]["evidence"])
        self.assertEqual(found[0]["severity"], "critical")
        full = [vat_return(m) for m in range(1, 13)]
        self.assertFlags(self.data(returns=full), "D17", 0)
        self.assertFlags(self.data(), "D17", 0)
        simplified = self.data(returns=rets, taxpayer={"regime": "simplifie"})
        self.assertFlags(simplified, "D17", 0)

    # -------------------------------------------------------- D18 - D21
    def test_d18_late_filing(self):
        rets = [vat_return(1, filed=D(2024, 2, 20)), vat_return(2, filed=D(2024, 3, 15))]
        found = self.assertFlags(self.data(returns=rets), "D18")
        self.assertIn("5 days late", found[0]["evidence"])

    def test_d19_d20_d21_payments(self):
        rets = [
            vat_return(1, tax_due=100_000, rid=1),
            vat_return(2, tax_due=100_000, rid=2),
            vat_return(3, tax_due=100_000, rid=3),
            vat_return(4, tax_due=100_000, rid=4),
            vat_return(5, tax_due=0.0, rid=5),
        ]
        proofs = [
            proof(1, D(2024, 2, 15), 100_000),
            proof(2, D(2024, 3, 25), 60_000),
            proof(None, D(2024, 4, 10), 120_000),  # unlinked: matches March
        ]
        data = self.data(returns=rets, proofs=proofs)
        d19 = self.assertFlags(data, "D19")
        self.assertIn("04/2024", d19[0]["evidence"])
        d20 = self.assertFlags(data, "D20")
        self.assertIn("02/2024", d20[0]["evidence"])
        under = self.assertFlags(data, "D21-1")
        self.assertEqual(under[0]["base"], 40_000)
        over = self.assertFlags(data, "D21-2")
        self.assertEqual(over[0]["base"], 20_000)
        self.assertEqual(over[0]["severity"], "low")
        paid = self.data(returns=rets[:1], proofs=proofs[:1])
        for code in ("D19", "D20", "D21-1", "D21-2"):
            self.assertFlags(paid, code, 0)

    # -------------------------------------------------------------- D24
    def test_d24_asset_vat(self):
        gl = purchase(3, 10_000_000, 2_500_000, "I1", account="245000")
        found = self.assertFlags(self.data(gl=gl), "D24")
        self.assertEqual(found[0]["impact"], 575_000)
        ok = purchase(3, 10_000_000, 1_925_000, "I1", account="245000")
        self.assertFlags(self.data(gl=ok), "D24", 0)

    # -------------------------------------------------------------- D25
    def test_d25_reverse_charge(self):
        gl = [
            gl_line("2024-03-01", "632000", debit=1_000_000, ref="X1"),
            gl_line("2024-03-01", "401000", credit=1_000_000, ref="X1"),
        ]
        inv = invoice(is_import=True, amount_vat=0.0, entry_ref="X1", account_code="632000")
        found = self.assertFlags(self.data(gl=gl, invoices=[inv]), "D25")
        self.assertEqual(found[0]["impact"], 192_500)
        selfassessed = gl + [
            gl_line("2024-03-01", "445400", debit=192_500, ref="X1"),
            gl_line("2024-03-01", "443200", credit=192_500, ref="X1"),
        ]
        self.assertFlags(self.data(gl=selfassessed, invoices=[inv]), "D25", 0)
        goods = {**inv, "customs_ref": "DAU-1"}
        self.assertFlags(self.data(gl=gl, invoices=[goods]), "D25", 0)

    # -------------------------------------------------------------- D26
    def test_d26_credit_forward(self):
        data = self.data(tb=[tb_line("444900", cd=300_000, od=500_000)])
        data.tb[2023] = [tb_line("444900", cd=400_000)]
        data.years = [2023, 2024]
        found = self.assertFlags(data, "D26")
        self.assertEqual(found[0]["impact"], 100_000)
        self.assertEqual(found[0]["fiscal_year"], 2024)
        data.tb[2023] = [tb_line("444900", cd=500_000)]
        self.assertFlags(data, "D26", 0)

    # ------------------------------------------------ returns with VAT split
    def test_split_collected_and_deductible(self):
        """With the split entered, D22/D23 compare it exactly, even where the
        turnover × rate estimate would not flag (exempt turnover)."""
        ledger = self.ledger()  # 443: 192 500, 445: 96 250
        exact = [split_return(1, 3_000_000, collected=192_500, deductible=96_250)]
        self.assertFlags(self.data(gl=ledger, returns=exact), "D22", 0)
        self.assertFlags(self.data(gl=ledger, returns=exact), "D23", 0)
        self.assertFlags(self.data(gl=ledger, returns=exact), "D15", 0)
        under = [split_return(1, 3_000_000, collected=150_000, deductible=96_250)]
        found = self.assertFlags(self.data(gl=ledger, returns=under), "D22")
        self.assertEqual(found[0]["base"], 42_500)
        over = [split_return(1, 3_000_000, collected=192_500, deductible=140_000)]
        found = self.assertFlags(self.data(gl=ledger, returns=over), "D23")
        self.assertEqual(found[0]["base"], 43_750)

    def test_split_asset_vat(self):
        gl = purchase(3, 10_000_000, 1_925_000, "I1", account="245000")
        for line in gl:
            if line["account_code"] == "445200":
                line["account_code"] = "445100"
        ok = [split_return(3, 0, deductible_assets=1_925_000)]
        self.assertFlags(self.data(gl=gl, returns=ok), "D24", 0)
        self.assertFlags(self.data(gl=gl, returns=ok), "D23", 0)
        over = [split_return(3, 0, deductible_assets=2_500_000)]
        found = self.assertFlags(self.data(gl=gl, returns=over), "D24")
        self.assertEqual((found[0]["base"], found[0]["impact"]), (575_000, 0))

    def test_split_credit_forward(self):
        tb = [tb_line("444900", od=300_000, cd=300_000)]
        ok = [split_return(1, 0, collected=0, deductible=100_000, credit_forward=300_000)]
        self.assertFlags(self.data(tb=tb, returns=ok), "D26", 0)
        over = [split_return(1, 0, collected=0, deductible=100_000, credit_forward=500_000)]
        found = self.assertFlags(self.data(tb=tb, returns=over), "D26")
        self.assertEqual(found[0]["impact"], 200_000)

    def test_credit_forward_is_not_undeclared_vat(self):
        """tax_due is net of the credit brought forward: D15 and D27 add it back."""
        ledger = self.ledger()
        rets = [split_return(1, 1_000_000, 192_500, 96_250, credit_forward=96_250)]
        self.assertEqual(rets[0]["tax_due"], 0)
        self.assertFlags(self.data(gl=ledger, returns=rets), "D15", 0)
        tb = [tb_line("443100", cc=192_500), tb_line("445200", cd=96_250)]
        year = rets + [vat_return(m, rid=m) for m in range(2, 13)]
        self.assertFlags(self.data(tb=tb, returns=year), "D27", 0)
