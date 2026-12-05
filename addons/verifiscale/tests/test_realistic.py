"""The controls on a realistic file: the books of one trading SARL for 2024
(``realistic.py``), clean and then seeded with known irregularities.

On the clean books the engine must report nothing but the findings listed
here, each with its reason; on the seeded books each irregularity must be
caught by the control meant for it, without setting off unrelated controls.
"""

import collections

from odoo.tests import BaseCase, tagged

from ..engine import core
from . import realistic
from .common import VeriFiscaleCase

YEAR = realistic.YEAR

# Findings of the clean books: (code, fiscal year) -> number. Nothing else may
# come out.
EXPECTED = {
    # Informational by design: the SIG cascade and the treasury of the TFT are
    # printed for each year with a trial balance, whatever the figures.
    ("B12", YEAR - 1): 1,
    ("B12", YEAR): 1,
    ("B14", YEAR - 1): 1,
    ("B14", YEAR): 1,
    # True for the file as loaded: the comparative year is a year of the case
    # (a trial balance is only imported for a year of the case) and none of
    # its VAT returns is entered.
    ("D17", YEAR - 1): 1,
}
# False positives still accepted on the clean books: {(code, year): count}.
# Delete an entry once its control is fixed.
TOLERATED = {}
# A recomputation of the whole year: any irregularity touching the result or
# the turnover legitimately moves it.
RECOMPUTED = {"C1", "G4"}
# Impact and base expected from the controls of categories A, B, D, F, G, H
# for one irregularity at a time: {anomaly: {code: [(impact, base), ...]}}.
AMOUNTS = {
    "unbalanced_entry": {"A13-3": [(0, 45_000)]},
    "suspense_account": {"A-X2": [(0, 3_400_000)]},
    "prior_year_correction": {"A12": [(261_250, 950_000)]},
    "depreciation_rate": {"B-X4": [(268_125, 975_000)]},
    "over_depreciated": {"B-X3": [(55_000, 200_000)]},
    # the instalment is counted once, by C20-1: G11 only points at it
    "unpaid_is_instalment": {"G11": [(0, 2_044_990)], "H7": [(674_847, 2_044_990)]},
    # one VAT reassessment (D27): the other controls describe the same gap
    "vat_underdeclared": {
        "D15": [(0, 3_850_000)],
        "D16": [(0, 13_500_000)],
        "D22": [(0, 3_850_000)],
        "D27": [(3_850_000, 20_000_000)],
        "D3": [(0, 3_850_000)],
        "G1": [(0, 13_500_000)],
    },
    "missing_vat_return": {
        "D17": [(0, 0)],
        "D27": [(7_786_065, 40_447_091)],
        "D3": [(0, 7_786_065)],
    },
    "late_vat": {
        "D18": [(0, 8_173_156)],
        "D20": [(0, 8_173_156)],
        "H7": [(122_597, 8_173_156)],
    },
    # the VAT of an invoice is refused once, by the invoice check
    "invoice_cash": {
        "F9": [(91_534, 475_500)],
        "F13": [(0, 475_500)],
        "D4": [(0, 475_500)],
    },
    "invoice_no_niu": {"F1": [(215_022, 1_117_000)]},
    "invoice_no_dgi": {"F7": [(66_701, 346_500)], "D4": [(0, 346_500)]},
    # both copies are listed, the VAT is refused on the second only
    "invoice_duplicate": {"F-X1": [(0, 3_853_000), (741_702, 3_853_000)]},
    "salaries_off_payroll": {"G7": [(0, 6_500_000)]},
    "foreign_service": {"G14": [(900_000, 10_000_000)], "D25": [(1_155_000, 6_000_000)]},
    "ircm_underdeclared": {"G12": [(1_950_000, 30_000_000)]},
    "sale_purchase_cycle": {"G9": [(0, 5_962_500)]},
    "vat_on_hotel": {"D6": [(154_000, 800_000)]},
    "wrong_vat_rate": {"D1": [(70_000, 4_000_000)]},
}


def counts(findings):
    return collections.Counter((f["code"], f["fiscal_year"]) for f in findings)


def amounts(findings):
    return collections.Counter(
        (f["code"], f["fiscal_year"], f["impact"], f["base"]) for f in findings
    )


def texts(findings):
    return collections.Counter((f["code"], f["evidence"]) for f in findings)


@tagged("post_install", "-at_install", "verifiscale")
class TestRealisticEngine(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.clean = realistic.build()
        cls.findings, cls.skipped = core.run(cls.clean.data)

    def test_data_set_is_consistent(self):
        """A real-regime trader of 1 to 2 billion, with books that balance,
        a bank that is never overdrawn and returns that follow the books."""
        data, stats = self.clean.data, self.clean.stats
        self.assertTrue(1_000_000_000 < stats["turnover"] < 2_000_000_000)
        self.assertTrue(1_000_000_000 < stats["prior"]["turnover"] < stats["turnover"])
        self.assertGreater(stats["lowest_bank"], 0)
        self.assertGreater(len(data.gl[YEAR]), 5_000)
        for year in (YEAR - 1, YEAR):
            tb = data.tb[year]
            for debit, credit in (
                ("opening_debit", "opening_credit"),
                ("period_debit", "period_credit"),
                ("closing_debit", "closing_credit"),
            ):
                self.assertEqual(sum(r[debit] for r in tb), sum(r[credit] for r in tb), year)
        entries = collections.defaultdict(float)
        ledger = collections.defaultdict(float)
        for line in data.gl[YEAR]:
            entries[line["journal"], line["entry_ref"]] += line["debit"] - line["credit"]
            ledger[line["account_code"]] += line["debit"] - line["credit"]
        self.assertFalse([ref for ref, gap in entries.items() if gap])
        closing = {
            r["account_code"]: r["closing_debit"] - r["closing_credit"] for r in data.tb[YEAR]
        }
        self.assertEqual(
            {code: v for code, v in ledger.items() if v or closing.get(code)},
            {code: v for code, v in closing.items() if v or ledger.get(code)},
        )
        opening = {
            r["account_code"]: r["opening_debit"] - r["opening_credit"] for r in data.tb[YEAR]
        }
        prior = {
            r["account_code"]: r["closing_debit"] - r["closing_credit"]
            for r in data.tb[YEAR - 1]
            if r["account_code"][0] in "12345"
        }
        # the balance sheet is carried forward, the 2023 result on account 131
        self.assertEqual(sum(opening.values()), 0)
        for code, value in prior.items():
            if not code.startswith("13"):
                self.assertEqual(opening.get(code, 0), value, code)
        vat = [r for r in data.returns if r["tax_type"] == "tva"]
        self.assertEqual(sorted(r["period"].month for r in vat), list(range(1, 13)))

    def test_data_set_is_deterministic(self):
        again = realistic.build()
        self.assertEqual(again.data.gl, self.clean.data.gl)
        self.assertEqual(again.data.tb, self.clean.data.tb)
        self.assertEqual(again.data.returns, self.clean.data.returns)
        self.assertEqual(again.data.invoices, self.clean.data.invoices)
        self.assertEqual(again.csv("payroll", YEAR), self.clean.csv("payroll", YEAR))

    def test_clean_books_yield_only_the_expected_findings(self):
        found = counts(self.findings)
        unexpected = {}
        for key, number in found.items():
            if number > EXPECTED.get(key, 0) + TOLERATED.get(key, 0):
                unexpected[key] = [
                    f"{f['impact']:,.0f} | {f['evidence'][:160]}"
                    for f in self.findings
                    if (f["code"], f["fiscal_year"]) == key
                ]
        self.assertFalse(unexpected)
        missing = {key: n for key, n in EXPECTED.items() if found.get(key, 0) != n}
        self.assertFalse(missing)

    def test_clean_books_carry_no_impact_of_our_own(self):
        """Apart from the tolerated false positives, nothing is reassessed."""
        impact = {
            (f["code"], f["fiscal_year"]): f["impact"]
            for f in self.findings
            if f["impact"] and (f["code"], f["fiscal_year"]) not in TOLERATED
        }
        self.assertFalse(impact)

    def test_only_files_not_provided_are_skipped(self):
        """Sub-ledgers, aged balances, bank statements and the inventory
        listing are not part of the data set."""
        self.assertFalse([code for code in self.skipped if "-X" not in code], self.skipped)

    def test_each_anomaly_is_caught_without_cascade(self):
        base_counts, base_amounts = counts(self.findings), amounts(self.findings)
        base_texts = texts(self.findings)
        for name, (what, expected) in realistic.ANOMALIES.items():
            with self.subTest(anomaly=name, what=what):
                findings, _skipped = core.run(realistic.build([name]).data)
                # each control meant for the anomaly says something new
                told = {key[0] for key in texts(findings) - base_texts}
                self.assertFalse([code for code in expected if code not in told])
                # no figure moves and no finding is added in the other controls
                new = amounts(findings) - base_amounts
                moved = {key[0] for key in new} | {key[0] for key in counts(findings) - base_counts}
                self.assertFalse(sorted(moved - set(expected) - RECOMPUTED))
                # and the findings of the clean books are still there
                found = counts(findings)
                lost = sorted(key for key, n in base_counts.items() if found.get(key, 0) < n)
                self.assertFalse([key for key in lost if key[0] not in RECOMPUTED])
                for code, pinned in AMOUNTS.get(name, {}).items():
                    got = sorted((key[2], key[3]) for key in new.elements() if key[0] == code)
                    self.assertEqual(got, sorted(pinned), code)

    def test_all_anomalies_together(self):
        demo = realistic.build(list(realistic.ANOMALIES))
        findings, _skipped = core.run(demo.data)
        codes = {f["code"] for f in findings}
        missing = {
            name: [code for code in expected if code not in codes]
            for name, (_what, expected) in realistic.ANOMALIES.items()
        }
        self.assertFalse({name: codes for name, codes in missing.items() if codes})
        allowed = {code for _what, expected in realistic.ANOMALIES.values() for code in expected}
        allowed |= RECOMPUTED | {key[0] for key in EXPECTED} | {key[0] for key in TOLERATED}
        self.assertFalse(sorted(codes - allowed))

    def test_unknown_anomaly_is_refused(self):
        with self.assertRaises(ValueError):
            realistic.build(["no_such_anomaly"])


@tagged("post_install", "-at_install", "verifiscale")
class TestRealisticCase(VeriFiscaleCase):
    """The same file through the application: CSV files read by the import
    wizard, documents entered and controls run by an auditor of the case."""

    def test_import_and_run_match_the_engine(self):
        demo = realistic.build(list(realistic.ANOMALIES))
        expected, skipped = core.run(demo.data)
        taxpayer = realistic.load_taxpayer(self.env, self.company_a)
        case = realistic.load_case(
            taxpayer,
            demo,
            user=self.auditor_a,
            brigade_id=self.brigade_a.id,
            auditor_ids=[(6, 0, self.auditor_a.ids)],
        )
        self.assertEqual(case.state, demo.data.case["state"])
        datasets = case.dataset_ids.filtered(lambda d: d.state == "done")
        self.assertEqual(
            sorted((d.kind, d.fiscal_year, d.line_count) for d in datasets),
            sorted((kind, year, len(demo.rows(kind, year))) for kind, year, _f in realistic.FILES),
        )
        self.assertEqual(len(case.tax_return_ids), len(demo.data.returns))
        self.assertEqual(len(case.payment_proof_ids), len(demo.data.proofs))
        self.assertEqual(len(case.supplier_invoice_ids), len(demo.data.invoices[YEAR]))

        wizard = self.env["verifiscale.control.run.wizard"].with_user(self.auditor_a)
        action = wizard.create({"case_id": case.id}).action_run()
        run = case.control_run_ids[:1]
        findings = self.env["verifiscale.control.finding"].search(action["domain"])
        self.assertEqual(findings, run.finding_ids)

        def totals(rows, get):
            return collections.Counter(
                (
                    get(r, "code"),
                    get(r, "fiscal_year") or 0,
                    round(get(r, "impact")),
                    round(get(r, "base")),
                )
                for r in rows
            )

        in_case = totals(findings, lambda rec, field: rec[field])
        in_engine = totals(expected, lambda res, field: res[field])
        self.assertEqual(in_case - in_engine, collections.Counter(), "only in the case")
        self.assertEqual(in_engine - in_case, collections.Counter(), "only in the engine")
        self.assertEqual(run.finding_count, len(expected))
        self.assertEqual(round(run.total_impact), round(sum(f["impact"] for f in expected)))
        self.assertEqual(run.skipped or "", ", ".join(skipped))
        for name, (_what, codes) in realistic.ANOMALIES.items():
            self.assertFalse(set(codes) - set(findings.mapped("code")), name)
