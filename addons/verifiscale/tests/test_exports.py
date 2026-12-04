import base64

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import VeriFiscaleCase


@tagged("post_install", "-at_install", "verifiscale")
class TestExports(VeriFiscaleCase):
    """Story 12: findings report (PDF) and donations CSV."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)])
        Finding = cls.env["verifiscale.control.finding"]
        Finding.create(
            [
                {
                    "case_id": cls.case.id,
                    "code": "D10",
                    "category": "D",
                    "name": "Irregular supplier invoice",
                    "severity": "medium",
                    "evidence": "SOFAMAC n° F-2: NIU missing.",
                    "impact": 192_500,
                    "fiscal_year": 2024,
                    "source": "invoice",
                },
                {
                    "case_id": cls.case.id,
                    "code": "D10",
                    "category": "D",
                    "name": "Dismissed finding",
                    "severity": "critical",
                    "impact": 1_000_000,
                    "fiscal_year": 2024,
                    "source": "invoice",
                    "verdict": "dismissed",
                    "verdict_reason": "Invoice corrected",
                },
            ]
        )
        analysis = cls.env["verifiscale.is.analysis"].create(
            {"case_id": cls.case.id, "kind": "donations", "fiscal_year": 2024}
        )
        cls.env["verifiscale.is.analysis.line"].with_context(verifiscale_recompute=True).create(
            {
                "analysis_id": analysis.id,
                "key": "1",
                "date": "2024-06-01",
                "account_code": "658200",
                "partner": "Association Espoir",
                "label": "Don",
                "amount": 300_000,
                "computed_verdict": "add_back",
                "computed_add_back": 300_000,
                "note": "Donee not approved",
            }
        )

    def _exports(self):
        return self.env["verifiscale.audit.log"].search(
            [("event", "=", "export"), ("res_id", "=", self.case.id)]
        )

    def test_findings_report(self):
        case = self.case.with_user(self.auditor_a)
        action = case.action_print_report()
        self.assertEqual(action["report_name"], "verifiscale.report_case")
        self.assertEqual(len(self._exports()), 1)
        html, _type = (
            self.env["ir.actions.report"]
            .with_user(self.auditor_a)
            ._render_qweb_html("verifiscale.report_case", case.ids)
        )
        html = html.decode()
        self.assertIn("Irregular supplier invoice", html)
        self.assertIn("192 500", html)
        self.assertNotIn("Dismissed finding", html)
        self.assertIn("300 000", html, "IS add-back total")

    def test_donations_csv(self):
        action = self.case.with_user(self.auditor_a).action_export_donations()
        attachment_id = int(action["url"].split("/")[3].split("?")[0])
        attachment = self.env["ir.attachment"].browse(attachment_id)
        content = base64.b64decode(attachment.datas).decode("utf-8-sig")
        rows = [line.split(";") for line in content.strip().splitlines()]
        self.assertEqual(rows[0][3], "Donee")
        self.assertEqual(rows[1][3], "Association Espoir")
        self.assertEqual(rows[1][7], "300000")
        self.assertEqual(len(self._exports()), 1)

    def test_no_export_for_other_company(self):
        """Story 13: an auditor of company B cannot export company A's case."""
        with self.assertRaises(AccessError):
            self.case.with_user(self.auditor_b).action_print_report()
        with self.assertRaises(AccessError):
            self.case.with_user(self.auditor_b).action_export_donations()


@tagged("post_install", "-at_install", "verifiscale")
class TestInvite(VeriFiscaleCase):
    """Story 3: invite a colleague by email with a role."""

    def _invite(self, user, **vals):
        vals = {"name": "Awa Ngono", "email": "Awa.Ngono@example.com", "role": "auditor", **vals}
        Wizard = self.env["verifiscale.invite.wizard"].with_user(user)
        return Wizard.with_company(self.company_a).create(vals).action_invite()

    def test_invite(self):
        self._invite(self.admin_a, role="supervisor", brigade_id=self.brigade_a.id)
        user = self.env["res.users"].search([("login", "=", "awa.ngono@example.com")])
        self.assertTrue(user)
        self.assertEqual(user.company_ids, self.company_a)
        self.assertTrue(user.has_group("verifiscale.group_verifiscale_supervisor"))
        self.assertFalse(user.has_group("verifiscale.group_verifiscale_brigade_chief"))
        self.assertFalse(user.has_group("base.group_system"))
        self.assertIn(user, self.brigade_a.member_ids)
        # auth_signup prepared a signup link and emailed it (sent at once, auto-deleted).
        self.assertEqual(user.partner_id.sudo().signup_type, "signup")
        self.env.cr.execute("SELECT password FROM res_users WHERE id = %s", [user.id])
        self.assertFalse(self.env.cr.fetchone()[0], "no password is set")
        log = self.env["verifiscale.audit.log"].search(
            [("event", "=", "invite"), ("res_id", "=", user.id)]
        )
        self.assertEqual(log.user_id, self.admin_a)

    def test_only_admin_invites(self):
        with self.assertRaises(AccessError):
            self._invite(self.chief_a)

    def test_duplicate_login(self):
        self._invite(self.admin_a)
        with self.assertRaises(UserError):
            self._invite(self.admin_a, name="Again")


@tagged("post_install", "-at_install", "verifiscale")
class TestDeletionLogged(VeriFiscaleCase):
    def test_delete_case_logged(self):
        """Story 5: the deletion of a case is in the audit log."""
        case = self._case(self.taxpayer_a)
        case_id, name = case.id, case.display_name
        case.with_user(self.admin_a).unlink()
        log = self.env["verifiscale.audit.log"].search(
            [("event", "=", "delete"), ("res_model", "=", "verifiscale.audit.case")]
        )
        self.assertEqual(log.res_id, case_id)
        self.assertEqual(log.res_name, name)
        self.assertEqual(log.user_id, self.admin_a)
