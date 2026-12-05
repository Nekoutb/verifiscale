import base64

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..engine import core
from .common import VeriFiscaleCase
from .test_import import TB_CSV


@tagged("post_install", "-at_install", "verifiscale")
class TestControlRun(VeriFiscaleCase):
    """Spec story 8, run as a restricted auditor."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(
            cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)], brigade_id=cls.brigade_a.id
        )
        # Turn the cash account into a credit balance to trigger A-X1.
        tb = TB_CSV.replace(
            "571000;Caisse;500 000;0;3 000 000;2 800 000;700 000;0",
            "571000;Caisse;500 000;0;3 000 000;3 700 000;0;200 000",
        )
        tb = tb.replace(
            "411100;Clients;8 000 000;0;9 000 000;7 000 000;10 000 000;0",
            "411100;Clients;8 000 000;0;9 000 000;6 100 000;10 900 000;0",
        )
        wizard = (
            cls.env["verifiscale.import.wizard"]
            .with_user(cls.auditor_a)
            .create(
                {
                    "case_id": cls.case.id,
                    "kind": "tb",
                    "fiscal_year": 2024,
                    "file": base64.b64encode(tb.encode()),
                    "filename": "tb.csv",
                }
            )
        )
        wizard.action_read_file()
        wizard.action_confirm()

    def _run(self, user=None, **cats):
        vals = {"case_id": self.case.id, **cats}
        wizard = self.env["verifiscale.control.run.wizard"].with_user(user or self.auditor_a)
        return wizard.create(vals).action_run()

    def test_catalogue_synced(self):
        """The 143 catalogue entries exist; Implemented follows the engine codes."""
        catalogue = self.env["verifiscale.control"].search([])
        self.assertEqual(len(catalogue), 143)
        self.assertEqual(set(catalogue.mapped("category")), set("ABCDEFGHI"))
        by_code = {c.code: c for c in catalogue}
        a13 = by_code["A13"]
        self.assertTrue(a13.implemented)
        self.assertEqual(a13.engine_codes, "A13-1, A13-2, A13-3")
        self.assertEqual(a13.severity, "critical")
        self.assertEqual(a13.legal_ref, "SYSCOHADA art. 17.2 + 34")
        self.assertTrue(a13.catalogue_title.startswith("Équilibre global"))
        self.assertTrue(a13.automated)
        self.assertEqual(by_code["A6"].data_needed, "JOURNAL, TRIAL_BALANCE")
        self.assertFalse(by_code["A7"].automated)
        e1 = by_code["E1"]
        self.assertFalse(by_code["A7"].implemented, "manual entries have no engine check")
        self.assertEqual((e1.severity, e1.legal_ref), ("high", "CGI art. 29, 34, 69, 71"))
        self.assertEqual(by_code["C1"].name, "Income tax booked covers the tax due")
        implemented = {c.code for c in catalogue if c.implemented}
        # Every automatable entry has an engine check, except H8 (penalty rate
        # depends on the auditor's good-faith assessment of the reassessment).
        automated = {c.code for c in catalogue if c.automated}
        self.assertEqual(automated - implemented, {"H8"})
        engine = {core.base_code(code) for code in core.REGISTRY}
        self.assertEqual(implemented, engine & set(by_code))
        self.assertEqual(
            engine - set(by_code),
            {code for code in core.REGISTRY if "-X" in code},
            "every engine code is a catalogue code, a suffixed one or an engine-only -X code",
        )

    def test_run_and_findings(self):
        action = self._run()
        findings = (
            self.env["verifiscale.control.finding"]
            .with_user(self.auditor_a)
            .search(action["domain"])
        )
        codes = set(findings.mapped("code"))
        self.assertIn("A-X1", codes, "credit cash balance")
        ax1 = findings.filtered(lambda f: f.code == "A-X1")
        self.assertEqual(ax1.severity, "high")
        self.assertEqual(ax1.impact, round(200_000 * 0.1925 + 200_000 * 0.33))
        self.assertTrue(ax1.legal_ref)
        run = self.case.control_run_ids
        self.assertEqual(len(run), 1)
        self.assertEqual(run.finding_count, len(findings))
        self.assertIn("A13-3", run.skipped, "no ledger imported")
        self.assertEqual(self.case.finding_count, len(findings))
        log = self.env["verifiscale.audit.log"].search([("event", "=", "run")])
        self.assertEqual(log.res_id, self.case.id)

    def test_years_not_summed(self):
        """A year is a label: grouped lists never add years up."""
        year_fields = [
            ("verifiscale.audit.case", "year_from"),
            ("verifiscale.audit.case", "year_to"),
            ("verifiscale.control.finding", "fiscal_year"),
            ("verifiscale.dataset", "fiscal_year"),
            ("verifiscale.tax.return", "fiscal_year"),
            ("verifiscale.reconciliation", "fiscal_year"),
            ("verifiscale.is.analysis", "fiscal_year"),
            ("verifiscale.is.analysis.line", "fiscal_year"),
        ]
        for model, name in year_fields:
            with self.subTest(model=model, field=name):
                self.assertFalse(self.env[model]._fields[name].aggregator)

    def test_lpf_procedure_optional(self):
        """A company that does not follow the LPF procedure runs no H control."""
        self.assertTrue(self.case.lpf_procedure, "on by default")
        self.company_a.verifiscale_lpf_procedure = False
        self.assertFalse(self.case.lpf_procedure)
        self._run()
        run = self.case.control_run_ids
        self.assertNotIn("H", run.categories.split(","))
        self.assertFalse(run.finding_ids.filtered(lambda f: f.code.startswith("H")))
        with self.assertRaises(UserError):
            self._run(**{f"cat_{c}": c == "h" for c in "abcdefghi"})

    def test_rerun_keeps_history(self):
        self._run()
        self._run(
            cat_b=False,
            cat_c=False,
            cat_d=False,
            cat_e=False,
            cat_f=False,
            cat_g=False,
            cat_h=False,
            cat_i=False,
        )
        self.assertEqual(len(self.case.control_run_ids), 2)
        self.assertEqual(self.case.control_run_ids[0].categories, "A")
        self.assertTrue(all(f.category == "A" for f in self.case.current_finding_ids))

    def test_verdicts_and_validation(self):
        action = self._run()
        finding = (
            self.env["verifiscale.control.finding"]
            .with_user(self.auditor_a)
            .search(action["domain"] + [("code", "=", "A-X1")])
        )
        with self.assertRaisesRegex(UserError, "reason"):
            finding.action_dismiss()
        finding.verdict_reason = "Cash book error, corrected"
        finding.action_dismiss()
        self.assertEqual(finding.verdict, "dismissed")
        self.assertEqual(finding.verdict_user_id, self.auditor_a)
        with self.assertRaises(AccessError):
            finding.action_validate()
        with self.assertRaises(AccessError):
            finding.write({"validated": True})
        supervisor = finding.with_user(self.chief_a)  # chief ⊃ supervisor
        supervisor.action_validate()
        self.assertTrue(finding.validated)
        self.assertEqual(finding.validated_by, self.chief_a)
        finding.action_reset()
        self.assertFalse(finding.validated, "a new verdict needs a new validation")

    def test_isolation(self):
        action = self._run()
        Finding = self.env["verifiscale.control.finding"]
        self.assertFalse(Finding.with_user(self.auditor_b).search(action["domain"]))
        self.assertFalse(Finding.with_user(self.auditor_b).search([]))
        with self.assertRaises(AccessError):
            self._run(user=self.auditor_b)
