import base64

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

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
        # Turn the cash account into a credit balance to trigger A08.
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
        catalogue = self.env["verifiscale.control"].search([("implemented", "=", True)])
        self.assertGreaterEqual(len(catalogue), 30)
        self.assertEqual(catalogue.filtered(lambda c: c.code == "A08").category, "A")

    def test_run_and_findings(self):
        action = self._run()
        findings = (
            self.env["verifiscale.control.finding"]
            .with_user(self.auditor_a)
            .search(action["domain"])
        )
        codes = set(findings.mapped("code"))
        self.assertIn("A08", codes, "credit cash balance")
        a08 = findings.filtered(lambda f: f.code == "A08")
        self.assertEqual(a08.severity, "high")
        self.assertEqual(a08.impact, round(200_000 * 0.1925 + 200_000 * 0.33))
        self.assertTrue(a08.legal_ref)
        run = self.case.control_run_ids
        self.assertEqual(len(run), 1)
        self.assertEqual(run.finding_count, len(findings))
        self.assertIn("A04", run.skipped, "no ledger imported")
        self.assertEqual(self.case.finding_count, len(findings))
        log = self.env["verifiscale.audit.log"].search([("event", "=", "run")])
        self.assertEqual(log.res_id, self.case.id)

    def test_rerun_keeps_history(self):
        self._run()
        self._run(cat_b=False, cat_c=False, cat_d=False, cat_h=False)
        self.assertEqual(len(self.case.control_run_ids), 2)
        self.assertEqual(self.case.control_run_ids[0].categories, "A")
        self.assertTrue(all(f.category == "A" for f in self.case.current_finding_ids))

    def test_verdicts_and_validation(self):
        action = self._run()
        finding = (
            self.env["verifiscale.control.finding"]
            .with_user(self.auditor_a)
            .search(action["domain"] + [("code", "=", "A08")])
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
