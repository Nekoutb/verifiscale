"""Tests of the catalogue controls of categories E, I."""

import base64
import datetime

from odoo.tests import BaseCase, tagged

from ..engine import core, rates
from ..services import controls_runner
from ..services import import_readers as R
from .common import VeriFiscaleCase

D = datetime.date
YEAR = 2024
GROSS = 500_000
# IRPP + CAC on 500 000 a month: (500 000 - 150 000 - 21 000) × 12 - 500 000 =
# 3 448 000 → 200 000 + 150 000 + 112 000 = 462 000 × 1.1 ÷ 12 = 42 350
IRPP = 42_350
CNPS_EMPLOYEE = 21_000
CNPS_TOTAL = 80_000
CFC = 12_500  # 2.5 % of 500 000
FNE = 5_000
RAV = 5_850


def pay(month, name="NGO Paul", gross=GROSS, **vals):
    line = {
        "employee_id": name[:3].upper(),
        "employee_name": name,
        "month": D(YEAR, month, 1),
        "gross_salary": gross,
        "benefits_in_kind": 0.0,
        "taxable_salary": 0.0,
        "irpp_withheld": IRPP,
        "cnps_employee": CNPS_EMPLOYEE,
        "cnps_employer": CNPS_TOTAL - CNPS_EMPLOYEE,
        "cfc_employee": 5_000,
        "rav": RAV,
    }
    line.update(vals)
    return line


_ids = iter(range(1, 100_000))


def ret(tax_type, month, tax_due, base=0.0, paid=None, filed=None, kind="monthly", year=YEAR):
    period = D(year, month, 1)
    return {
        "id": next(_ids),
        "tax_type": tax_type,
        "document_kind": kind,
        "period": period,
        "fiscal_year": year,
        "base": base,
        "tax_due": tax_due,
        "tax_paid": tax_due if paid is None else paid,
        "date_filed": filed or core.add_months(period, 1).replace(day=10),
        "reference": "",
    }


def gl(date, code, debit=0.0, credit=0.0, label="", ref="", partner="", journal="OD"):
    return {
        "date": D.fromisoformat(date),
        "journal": journal,
        "entry_ref": ref,
        "account_code": code,
        "account_name": "",
        "label": label,
        "partner": partner,
        "debit": debit,
        "credit": credit,
    }


def tb(code, balance):
    debit, credit = max(balance, 0.0), max(-balance, 0.0)
    return {
        "account_code": code,
        "account_name": "",
        "opening_debit": 0.0,
        "opening_credit": 0.0,
        "period_debit": debit,
        "period_credit": credit,
        "closing_debit": debit,
        "closing_credit": credit,
    }


def clean_returns():
    out = []
    for m in range(1, 13):
        out += [
            ret("irpp", m, IRPP, base=GROSS),
            ret("cnps", m, CNPS_TOTAL, base=GROSS),
            ret("cfc", m, CFC, base=GROSS),
            ret("fne", m, FNE, base=GROSS),
            ret("rav", m, RAV),
            ret("is_instalment", m, 100_000),
        ]
    out += [
        ret("patente", 1, 300_000, base=50_000_000, kind="notice"),
        ret("foncier", 1, 60_000, base=60_000_000, kind="notice"),
    ]
    return out


def clean_gl():
    lines = []
    for m in range(1, 13):
        date = f"{YEAR}-{m:02d}-28"
        lines += [
            gl(date, "661100", debit=GROSS, ref=f"PAIE{m}", journal="PAI"),
            gl(date, "447100", credit=IRPP, ref=f"PAIE{m}", journal="PAI"),
            gl(date, "431100", credit=CNPS_TOTAL, ref=f"PAIE{m}", journal="PAI"),
            gl(date, "421000", credit=GROSS - IRPP, ref=f"PAIE{m}", journal="PAI"),
        ]
    return lines


@tagged("post_install", "-at_install", "verifiscale")
class TestCatEIEngine(BaseCase):
    """Controls on sample data, no database."""

    def data(self, payroll=None, gl_lines=None, tb_lines=None, returns=None, proofs=(), **rates_):
        d = core.CaseData(years=[YEAR], rates={**rates.get_rates(YEAR), **rates_})
        d.payroll[YEAR] = [pay(m) for m in range(1, 13)] if payroll is None else payroll
        d.gl[YEAR] = clean_gl() if gl_lines is None else gl_lines
        d.tb[YEAR] = (
            [tb("661100", 12 * GROSS), tb("221000", 60_000_000), tb("701000", -50_000_000)]
            if tb_lines is None
            else tb_lines
        )
        d.returns = clean_returns() if returns is None else returns
        d.proofs = list(proofs)
        d.case = {"state": "planning", "case_type": "vgc"}
        return d

    def found(self, data):
        findings, _skipped = core.run(data, categories=["E", "I"])
        out = {}
        for f in findings:
            out.setdefault(f["code"], []).append(f)
        return out

    def test_registry(self):
        codes = {c for c in core.REGISTRY if c[0] in "EI"}
        self.assertEqual(
            codes,
            {
                *("E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E10", "E11", "E12"),
                *("E13", "E14", "E14-1", "E15", "E16", "E17", "E18"),
                *("I1", "I2", "I3", "I4", "I5", "I6", "I7", "I8"),
            },
        )
        for code, ref, severity in (
            ("E1", "CGI art. 29, 34, 69, 71", "high"),
            ("E2", "CGI art. 81", "low"),
            ("E11", "CGI art. 82", "critical"),
            ("E13", "Code prévoyance sociale", "critical"),
            ("E17", "Loi 77/10", "high"),
            ("I1", "CGI art. C 1-21", "critical"),
            ("I8", "CGI art. 358-557", "low"),
        ):
            self.assertEqual(core.REGISTRY[code].legal_ref, ref)
            self.assertEqual(core.REGISTRY[code].severity, severity)

    def test_clean_case(self):
        self.assertEqual(self.found(self.data()), {})

    def test_no_data_no_finding(self):
        """Without returns, payroll or ledger nothing is flagged."""
        found = self.found(self.data(payroll=[], gl_lines=[], tb_lines=[], returns=[]))
        self.assertEqual(found, {})

    # ------------------------------------------------------------------ E
    def test_e1_irpp_scale(self):
        payroll = [pay(m) for m in range(1, 12)] + [pay(12, irpp_withheld=30_000)]
        found = self.found(self.data(payroll=payroll))
        self.assertEqual(found["E1"][0]["impact"], IRPP - 30_000)
        self.assertIn("12/2024 NGO Paul", found["E1"][0]["evidence"])

    def test_e1_benefits_in_kind_raise_the_base(self):
        payroll = [pay(m, benefits_in_kind=75_000) for m in range(1, 13)]
        self.assertIn("E1", self.found(self.data(payroll=payroll)))

    def test_e2_exemption(self):
        payroll = [pay(m) for m in range(1, 13)] + [
            pay(1, name="ABA Marie", gross=60_000, irpp_withheld=1_000, rav=750, cfc_employee=600)
        ]
        found = self.found(self.data(payroll=payroll))
        self.assertEqual(found["E2"][0]["base"], 1_000)
        clean = [pay(m) for m in range(1, 13)] + [
            pay(1, name="ABA Marie", gross=60_000, irpp_withheld=0, rav=750, cfc_employee=600)
        ]
        self.assertNotIn("E2", self.found(self.data(payroll=clean)))

    def test_e3_benefits_in_kind(self):
        lines = [*clean_gl(), gl(f"{YEAR}-03-01", "622200", debit=900_000, label="Loyer DG villa")]
        found = self.found(self.data(gl_lines=lines))
        self.assertEqual(found["E3"][0]["base"], 900_000)
        payroll = [pay(m, benefits_in_kind=75_000, irpp_withheld=60_000) for m in range(1, 13)]
        self.assertNotIn("E3", self.found(self.data(payroll=payroll, gl_lines=lines)))

    def test_e4_deadline(self):
        returns = clean_returns()
        late = next(r for r in returns if r["tax_type"] == "irpp" and r["period"].month == 3)
        late["date_filed"] = D(YEAR, 4, 20)
        late["tax_paid"] = 10_000
        found = self.found(self.data(returns=returns))
        evidence = " ".join(f["evidence"] for f in found["E4"])
        self.assertIn("03/2024 filed 2024-04-20", evidence)
        self.assertEqual(sum(f["impact"] for f in found["E4"]), IRPP - 10_000)
        proofs = [{"return_id": late["id"], "tax_type": "irpp", "date": D(YEAR, 5, 2)}]
        proofs[0].update(amount=10_000, reference="Q1")
        found = self.found(self.data(returns=returns, proofs=proofs))
        self.assertIn("paid 2024-05-02", found["E4"][0]["evidence"])

    def test_e5_public_withholding(self):
        lines = [
            *clean_gl(),
            gl("2024-05-10", "521000", debit=2_000_000, ref="B1", journal="BQ"),
            gl(
                "2024-05-10",
                "411000",
                credit=2_000_000,
                ref="B1",
                partner="Ministère des Finances",
                journal="BQ",
            ),
            gl("2024-06-10", "521000", debit=945_000, ref="B2", journal="BQ"),
            gl("2024-06-10", "449200", debit=55_000, ref="B2", journal="BQ"),
            gl(
                "2024-06-10",
                "411000",
                credit=1_000_000,
                ref="B2",
                partner="Commune de Douala 1er",
                journal="BQ",
            ),
        ]
        found = self.found(self.data(gl_lines=lines))
        self.assertEqual(found["E5"][0]["base"], 2_000_000)
        self.assertNotIn("Douala", found["E5"][0]["evidence"])

    def test_e6_fees_withholding(self):
        lines = [
            *clean_gl(),
            gl("2024-02-01", "632400", debit=1_000_000, label="Honoraires avocat", ref="F1"),
            gl("2024-02-01", "401000", credit=1_000_000, ref="F1"),
        ]
        found = self.found(self.data(gl_lines=lines))
        self.assertEqual(found["E6"][0]["impact"], 50_000)
        withheld = [
            *lines,
            gl("2024-02-20", "401000", debit=1_000_000, ref="P1"),
            gl("2024-02-20", "447800", credit=50_000, label="Retenue honoraires avocat", ref="P1"),
            gl("2024-02-20", "521000", credit=950_000, ref="P1"),
        ]
        self.assertNotIn("E6", self.found(self.data(gl_lines=withheld)))

    def test_e7_agents_withholding(self):
        lines = [
            *clean_gl(),
            gl("2024-02-01", "632200", debit=400_000, label="Commission agent", ref="C1"),
            gl("2024-02-01", "447800", credit=20_000, ref="C1"),
            gl("2024-02-01", "401000", credit=380_000, ref="C1"),
        ]
        found = self.found(self.data(gl_lines=lines))
        self.assertEqual(found["E7"][0]["impact"], 20_000)
        lines[-2]["credit"], lines[-1]["credit"] = 40_000, 360_000
        self.assertNotIn("E7", self.found(self.data(gl_lines=lines)))

    def test_e8_tsr_rate(self):
        returns = [*clean_returns(), ret("tsr", 4, 150_000)]
        # 15 % computed on the net 1 000 000 and booked on top: 150 000 ÷ 1 150 000
        lines = [
            *clean_gl(),
            gl("2024-04-02", "632700", debit=1_150_000, label="Assistance technique", ref="T1"),
            gl("2024-04-02", "447500", credit=150_000, ref="T1"),
            gl("2024-04-02", "401000", credit=1_000_000, ref="T1"),
        ]
        found = self.found(self.data(gl_lines=lines, returns=returns))
        self.assertEqual(found["E8"][0]["impact"], round(1_150_000 * 0.15 - 150_000))
        self.assertNotIn("E15", found)
        lines[-3]["debit"] = 1_000_000
        self.assertNotIn("E8", self.found(self.data(gl_lines=lines, returns=returns)))

    def test_e10_personnel_costs(self):
        tb_lines = [tb("661100", 8_000_000), tb("221000", 60_000_000), tb("701000", -50_000_000)]
        found = self.found(self.data(tb_lines=tb_lines))
        self.assertEqual(len(found["E10"]), 2)  # IRPP base and payroll register
        self.assertEqual(found["E10"][0]["base"], 2_000_000)

    def test_e11_missing_irpp_returns(self):
        returns = [
            r for r in clean_returns() if not (r["tax_type"] == "irpp" and r["period"].month > 10)
        ]
        found = self.found(self.data(returns=returns))
        self.assertIn("11/2024, 12/2024", found["E11"][0]["evidence"])
        self.assertEqual(found["E11"][0]["impact"], 2 * IRPP)
        self.assertEqual(found["E11"][0]["severity"], "critical")

    def test_e11_without_register_uses_the_books(self):
        returns = [r for r in clean_returns() if r["tax_type"] != "irpp"]
        found = self.found(self.data(payroll=[], returns=returns))
        self.assertIn("661-663", found["E11"][0]["evidence"])

    def test_e12_irpp_ledger(self):
        lines = clean_gl()
        lines[1]["credit"] = IRPP + 10_000  # January
        found = self.found(self.data(gl_lines=lines))
        self.assertEqual(found["E12"][0]["impact"], 10_000)
        self.assertIn("01/2024", found["E12"][0]["evidence"])

    def test_e13_cnps(self):
        returns = clean_returns()
        cnps = [r for r in returns if r["tax_type"] == "cnps"]
        returns.remove(cnps[5])
        cnps[0]["tax_paid"] = 0
        found = self.found(self.data(returns=returns))
        evidence = " ".join(f["evidence"] for f in found["E13"])
        self.assertIn("06/2024", evidence)
        self.assertIn("not fully paid", evidence)

    def test_e14_cnps(self):
        lines = clean_gl()
        lines[2]["credit"] = 60_000
        found = self.found(self.data(gl_lines=lines))
        self.assertIn("4311", found["E14"][0]["account_code"])
        payroll = [pay(m, cnps_employee=15_000) for m in range(1, 13)]
        found = self.found(self.data(payroll=payroll))
        self.assertEqual(found["E14-1"][0]["impact"], 12 * 6_000)

    def test_e15_tsr_undeclared(self):
        lines = [
            *clean_gl(),
            gl("2024-04-02", "632700", debit=1_000_000, ref="T1"),
            gl("2024-04-02", "447500", credit=150_000, ref="T1"),
            gl("2024-04-02", "401000", credit=850_000, ref="T1"),
        ]
        found = self.found(self.data(gl_lines=lines))
        self.assertEqual(found["E15"][0]["impact"], 150_000)
        returns = [*clean_returns(), ret("tsr", 4, 150_000)]
        self.assertNotIn("E15", self.found(self.data(gl_lines=lines, returns=returns)))

    def test_e16_rent_withholding(self):
        lines = [*clean_gl(), gl("2024-01-05", "622200", debit=12_000_000, label="Loyer siège")]
        found = self.found(self.data(gl_lines=lines))
        self.assertEqual(found["E16"][0]["impact"], 600_000)
        returns = [*clean_returns(), ret("rent_withholding", 1, 1_200_000)]
        self.assertNotIn("E16", self.found(self.data(gl_lines=lines, returns=returns)))

    def test_e16_rate_by_landlord(self):
        def landlord(name, status):
            return {"name": name, "status": status, "niu": ""}

        lines = [
            *clean_gl(),
            gl("2024-01-05", "622200", debit=12_000_000, label="Loyer", partner="SCI BONANJO"),
        ]
        returns = [*clean_returns(), ret("rent_withholding", 1, 600_000)]

        def e16(landlords, lines=lines, returns=returns):
            d = self.data(gl_lines=lines, returns=returns)
            d.taxpayer = {"landlords": landlords}
            return self.found(d).get("E16")

        self.assertFalse(e16([]), "5 % declared: the minimum is covered")
        self.assertFalse(e16([landlord("Sci Bonanjo", "individual")]))
        (res,) = e16([landlord("Sci Bonanjo", "other")])
        self.assertEqual(res["impact"], 600_000, "10 % due, 5 % declared")
        self.assertIn("SCI BONANJO", res["evidence"].upper())
        self.assertNotIn("at least", res["evidence"])
        # Exempt landlord: nothing due, even with nothing declared
        self.assertFalse(e16([landlord("SCI Bonanjo", "exempt")], returns=clean_returns()))
        # A landlord that is not recorded keeps the minimum rate
        more = [*lines, gl("2024-02-05", "622200", debit=2_000_000, label="Loyer dépôt")]
        (res,) = e16([landlord("SCI Bonanjo", "other")], lines=more)
        self.assertEqual(res["impact"], 1_200_000 + 100_000 - 600_000)
        self.assertEqual(res["base"], 14_000_000)
        self.assertIn("landlords not recorded", res["evidence"])
        # The landlord is named in the label when the ledger has no partner
        more[-1]["label"] = "Loyer dépôt M. Essomba Jean"
        (res,) = e16(
            [landlord("SCI Bonanjo", "exempt"), landlord("ESSOMBA Jean", "other")],
            lines=more,
            returns=clean_returns(),
        )
        self.assertEqual(res["impact"], 200_000)
        self.assertEqual(res["base"], 2_000_000, "exempt rents left out of the base")

    def test_e17_e18_levies(self):
        returns = [r for r in clean_returns() if r["tax_type"] != "fne"]
        cfc = next(r for r in returns if r["tax_type"] == "cfc" and r["period"].month == 2)
        cfc["tax_due"] = cfc["tax_paid"] = 5_000
        found = self.found(self.data(returns=returns))
        self.assertEqual(found["E17"][0]["impact"], CFC - 5_000)
        self.assertEqual(found["E18"][0]["impact"], 12 * FNE)
        self.assertNotIn("I7", found)  # 5 000 employee CFC still covered

    # ------------------------------------------------------------------ I
    def test_i1_patente(self):
        returns = [r for r in clean_returns() if r["tax_type"] != "patente"]
        found = self.found(self.data(returns=returns))
        self.assertEqual(found["I1"][0]["severity"], "critical")
        returns.append(ret("patente", 1, 300_000, base=50_000_000, paid=100_000, kind="notice"))
        found = self.found(self.data(returns=returns))
        self.assertEqual(found["I1"][0]["impact"], 200_000)

    def test_i2_patente_amount(self):
        d = self.data()
        d.years = [YEAR - 1, YEAR]
        d.tb[YEAR - 1] = [tb("701000", -80_000_000)]
        found = self.found(d)
        self.assertEqual(found["I2"][0]["base"], 30_000_000)
        self.assertEqual(found["I2"][0]["impact"], 180_000)  # at the notice's 0.6 %
        found = self.found(self.data(patente_rate=0.01))
        self.assertEqual(found["I2"][0]["impact"], 200_000)
        self.assertNotIn("I2", self.found(self.data()))

    def test_i2_rate_of_the_taxpayer(self):
        """The rate recorded on the taxpayer recomputes the notice."""
        d = self.data()
        d.taxpayer = {"patente_rate": 0.01, "patente_class": "Classe 3"}
        (res,) = self.found(d)["I2"]
        self.assertEqual(res["impact"], 200_000, "50,000,000 × 1 % = 500,000, assessed 300,000")
        self.assertIn("Classe 3", res["evidence"])
        d.taxpayer = {"patente_rate": 0.006, "patente_class": "Classe 3"}
        self.assertNotIn("I2", self.found(d), "the notice is at the recorded rate")
        # The shortfall of base is valued at the recorded rate too
        d.taxpayer = {"patente_rate": 0.01, "patente_class": ""}
        d.years = [YEAR - 1, YEAR]
        d.tb[YEAR - 1] = [tb("701000", -80_000_000)]
        impacts = sorted(f["impact"] for f in self.found(d)["I2"])
        self.assertEqual(impacts, [200_000, 300_000])
        # No rate recorded: the notice's own rate, as before
        d.taxpayer = {"patente_rate": 0.0, "patente_class": ""}
        self.assertEqual([f["impact"] for f in self.found(d)["I2"]], [180_000])

    def test_i3_i4_property_tax(self):
        returns = [r for r in clean_returns() if r["tax_type"] != "foncier"]
        found = self.found(self.data(returns=returns))
        self.assertEqual(found["I3"][0]["base"], 60_000_000)
        returns.append(ret("foncier", 1, 40_000, base=60_000_000, kind="notice"))
        found = self.found(self.data(returns=returns))
        self.assertNotIn("I3", found)
        self.assertEqual(found["I4"][0]["impact"], 20_000)

    def test_i5_rav(self):
        payroll = [pay(m, rav=3_250 if m == 1 else RAV) for m in range(1, 13)]
        returns = [
            r for r in clean_returns() if not (r["tax_type"] == "rav" and r["period"].month == 7)
        ]
        found = self.found(self.data(payroll=payroll, returns=returns))
        self.assertEqual(len(found["I5"]), 2)
        self.assertEqual(found["I5"][0]["impact"], RAV - 3_250)
        self.assertIn("07/2024", found["I5"][1]["evidence"])

    def test_i6_is_instalments(self):
        returns = [
            r
            for r in clean_returns()
            if not (r["tax_type"] == "is_instalment" and r["period"].month in (4, 5, 6))
        ]
        found = self.found(self.data(returns=returns))
        self.assertIn("Q2", found["I6"][0]["evidence"])
        proofs = [
            {"return_id": None, "tax_type": "is_instalment", "date": D(YEAR, 6, 12), "amount": 1.0}
        ]
        proofs[0]["reference"] = ""
        self.assertNotIn("I6", self.found(self.data(returns=returns, proofs=proofs)))

    def test_i7_cfc_employee(self):
        payroll = [pay(m, cfc_employee=3_000 if m == 3 else 5_000) for m in range(1, 13)]
        found = self.found(self.data(payroll=payroll))
        self.assertEqual(found["I7"][0]["impact"], 2_000)
        returns = clean_returns()
        cfc = next(r for r in returns if r["tax_type"] == "cfc" and r["period"].month == 4)
        cfc["tax_due"] = cfc["tax_paid"] = 3_000
        found = self.found(self.data(returns=returns))
        self.assertIn("withheld but not declared", found["I7"][0]["evidence"])

    def test_i8_stamp_duty(self):
        lines = [*clean_gl(), gl("2024-09-01", "632500", debit=400_000, label="Frais acte notarié")]
        found = self.found(self.data(gl_lines=lines))
        self.assertEqual(found["I8"][0]["base"], 400_000)
        lines.append(gl("2024-09-01", "646200", debit=15_000, label="Droit de timbre"))
        self.assertNotIn("I8", self.found(self.data(gl_lines=lines)))

    def test_reader_payroll(self):
        headers, rows = R.read_table(PAYROLL_CSV.encode("cp1252"), "paie.csv")
        mapping = R.guess_mapping(headers, "payroll")
        self.assertEqual(
            sorted(mapping.values()),
            sorted(
                [
                    "employee_id",
                    "employee_name",
                    "month",
                    "gross_salary",
                    "benefits_in_kind",
                    "irpp_withheld",
                    "cnps_employee",
                    "cnps_employer",
                    "cfc_employee",
                    "rav",
                ]
            ),
        )
        records, errors = R.convert_rows(rows, mapping, "payroll")
        self.assertFalse(errors)
        self.assertEqual(len(records), 3, "the total row is skipped")
        self.assertEqual(records[0]["month"], D(2024, 1, 1))
        self.assertEqual(records[2]["month"], D(2024, 2, 1))
        self.assertEqual(R.compute_totals(records, "payroll")["debit"], 1_300_000)


PAYROLL_CSV = """Matricule;Nom et prénom;Mois;Salaire brut;Avantages en nature;IRPP;\
CNPS salarié;CNPS patronale;CFC;RAV
M01;NGO Paul;01/2024;500 000;0;42 350;21 000;59 000;5 000;5 850
M02;ABA Marie;31/01/2024;300 000;0;14 000;12 600;35 000;3 000;3 250
M01;NGO Paul;2024-02;500 000;0;42 350;21 000;59 000;5 000;5 850
;Total;;1 300 000;;;;;;
"""


@tagged("post_install", "-at_install", "verifiscale")
class TestCatEIImport(VeriFiscaleCase):
    """The payroll register goes through the import wizard and reaches the engine."""

    def test_payroll_import(self):
        case = self._case(self.taxpayer_a, auditor_ids=[(6, 0, self.auditor_a.ids)])
        wizard = (
            self.env["verifiscale.import.wizard"]
            .with_user(self.auditor_a)
            .with_company(self.company_a)
            .create(
                {
                    "case_id": case.id,
                    "kind": "payroll",
                    "fiscal_year": 2024,
                    "file": base64.b64encode(PAYROLL_CSV.encode("utf-8")),
                    "filename": "livre_de_paie.csv",
                }
            )
        )
        wizard.action_read_file()
        self.assertEqual(wizard.step, "mapping")
        self.assertFalse(wizard.problems)
        self.assertEqual(wizard.row_count, 3)
        self.assertEqual(wizard.difference, 0)
        dataset = (
            self.env["verifiscale.dataset"]
            .with_user(self.auditor_a)
            .browse(wizard.action_confirm()["res_id"])
        )
        self.assertEqual(dataset.state, "done")
        self.assertTrue(dataset.has_lines)
        self.assertEqual(len(dataset.payroll_line_ids), 3)
        self.assertEqual(dataset.total_debit, 1_300_000)
        self.assertEqual(dataset.payroll_line_ids[0].company_id, self.company_a)

        data = controls_runner.build_case_data(case.with_user(self.auditor_a))
        lines = data.payroll[2024]
        self.assertEqual(len(lines), 3)
        marie = next(r for r in lines if r["employee_name"] == "ABA Marie")
        self.assertEqual(marie["month"], D(2024, 1, 1))
        self.assertEqual(marie["gross_salary"], 300_000)
        self.assertEqual(marie["taxable_salary"], 0.0)

        # Isolation: other auditors do not see the lines.
        for user in (self.auditor_a2, self.auditor_b):
            self.assertFalse(
                self.env["verifiscale.payroll.line"]
                .with_user(user)
                .search([("dataset_id", "=", dataset.id)])
            )
