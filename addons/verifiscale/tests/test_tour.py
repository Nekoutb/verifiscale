import json

from odoo.tests import HttpCase, tagged

from .common import VeriFiscaleSetup


@tagged("post_install", "-at_install", "verifiscale")
class TestTour(VeriFiscaleSetup, HttpCase):
    """Browser tour of the main flow, as a restricted auditor.

    Needs Chrome and websocket-client: Odoo skips the test when they are
    missing, as in the default image (see docs/CONVENTIONS.md, Tests).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(
            cls.taxpayer_a,
            brigade_id=cls.brigade_a.id,
            auditor_ids=[(6, 0, cls.auditor_a.ids)],
        )

    def test_audit_flow_tour(self):
        """Upload → mapping grid → run controls → findings."""
        self.assertFalse(self.auditor_a.has_group("base.group_system"))
        self.assertFalse(self.auditor_a.has_group("verifiscale.group_verifiscale_admin"))
        self.start_tour(
            "/odoo/action-verifiscale.action_verifiscale_audit_case",
            "verifiscale_audit_flow",
            login=self.auditor_a.login,
        )
        self.env.invalidate_all()

        dataset = self.case.dataset_ids
        self.assertEqual(len(dataset), 1)
        self.assertEqual(dataset.create_uid, self.auditor_a)
        self.assertEqual((dataset.kind, dataset.state, dataset.line_count), ("tb", "done", 5))
        # The first column ("Cpte") was mapped by hand in the grid.
        mapping = json.loads(dataset.mapping)
        self.assertEqual(mapping["0"], "account_code")
        self.assertEqual(mapping["6"], "closing_debit")
        cash = dataset.tb_line_ids.filtered(lambda line: line.account_code == "571000")
        self.assertEqual(cash.closing_credit, 200_000)

        run = self.case.control_run_ids
        self.assertEqual(len(run), 1)
        self.assertEqual(run.user_id, self.auditor_a)
        self.assertIn("A-X1", run.finding_ids.mapped("code"))
