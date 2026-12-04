from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import VeriFiscaleCase


@tagged("post_install", "-at_install", "verifiscale")
class TestAuditLog(VeriFiscaleCase):
    """Weakness 2: the server writes the log, and nobody can edit or delete it."""

    def _entries(self, record):
        return self.env["verifiscale.audit.log"].search(
            [("res_model", "=", record._name), ("res_id", "=", record.id)], order="id"
        )

    def test_events_are_logged(self):
        case = self._case(self.taxpayer_a, brigade_id=self.brigade_a.id)
        case.with_user(self.auditor_a).action_start_fieldwork()
        ref, case_id = case.name, case.id
        case.with_user(self.admin_a).unlink()
        events = self.env["verifiscale.audit.log"].search(
            [("res_model", "=", "verifiscale.audit.case"), ("res_id", "=", case_id)], order="id"
        )
        self.assertEqual(events.mapped("event"), ["create", "state", "delete"])
        self.assertIn(ref, events[-1].res_name)
        self.assertEqual(events[-1].user_id, self.admin_a)

    def test_log_is_append_only(self):
        entry = self._entries(self._case(self.taxpayer_a))[0]
        for user in (self.admin_a, self.env.ref("base.user_admin")):
            with self.assertRaises(UserError):
                entry.with_user(user).sudo().write({"description": "x"})
            with self.assertRaises(UserError):
                entry.with_user(user).sudo().unlink()

    def test_users_cannot_forge_or_read(self):
        Log = self.env["verifiscale.audit.log"]
        with self.assertRaises(AccessError):
            Log.with_user(self.auditor_a).create({"event": "create", "description": "fake"})
        with self.assertRaises(AccessError):
            Log.with_user(self.auditor_a).search([])

    def test_admin_reads_only_own_company(self):
        self._case(self.taxpayer_a)
        self._case(self.taxpayer_b)
        companies = self.env["verifiscale.audit.log"].with_user(self.admin_a).search([]).company_id
        self.assertEqual(companies, self.company_a)
