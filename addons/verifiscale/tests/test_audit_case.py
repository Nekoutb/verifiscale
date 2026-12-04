from datetime import date

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import VeriFiscaleCase


@tagged("post_install", "-at_install", "verifiscale")
class TestAuditCase(VeriFiscaleCase):
    """Spec story 6 (second half) plus statuses, LPF dates and roles."""

    def test_reference_per_company_and_year(self):
        Case = self.env["verifiscale.audit.case"].with_user(self.auditor_a)
        c1 = Case.create(
            {
                "taxpayer_id": self.taxpayer_a.id,
                "case_type": "vgc",
                "year_from": 2024,
                "year_to": 2024,
            }
        )
        c2 = Case.create(
            {
                "taxpayer_id": self.taxpayer_a.id,
                "case_type": "vp",
                "year_from": 2024,
                "year_to": 2024,
            }
        )
        year = date.today().year
        self.assertRegex(c1.name, rf"^CAS-{year}-\d{{4}}$")
        self.assertEqual(int(c2.name[-4:]), int(c1.name[-4:]) + 1)
        c_b = self._case(self.taxpayer_b)
        self.assertEqual(c_b.name, f"CAS-{year}-0001", "company B has its own numbering")
        self.assertIn(self.auditor_a, c1.auditor_ids, "creator is assigned")

    def test_fiscal_years(self):
        with self.assertRaises(ValidationError):
            self._case(self.taxpayer_a, year_from=2024, year_to=2023)

    def test_lpf_dates_in_order(self):
        case = self._case(self.taxpayer_a)
        with self.assertRaises(ValidationError):
            case.write({"date_notice": date(2025, 3, 1), "date_fieldwork_start": date(2025, 2, 1)})
        case.write(
            {
                "date_notice": date(2025, 1, 10),
                "date_fieldwork_start": date(2025, 2, 1),
                "date_fieldwork_end": date(2025, 4, 30),
            }
        )
        self.assertEqual(case.date_fieldwork_end, date(2025, 4, 30))

    def test_taxpayer_must_match_company(self):
        with self.assertRaises(UserError):
            self.env["verifiscale.audit.case"].create(
                {
                    "taxpayer_id": self.taxpayer_b.id,
                    "company_id": self.company_a.id,
                    "case_type": "vgc",
                    "year_from": 2024,
                    "year_to": 2024,
                }
            )

    def test_status_flow_and_roles(self):
        case = self._case(self.taxpayer_a, brigade_id=self.brigade_a.id)
        self.assertEqual(case.state, "planning")
        case.with_user(self.auditor_a).action_start_fieldwork()
        self.assertEqual(case.state, "fieldwork")
        with self.assertRaises(AccessError):
            case.with_user(self.auditor_a).action_to_report()
        case.with_user(self.chief_a).action_to_contradictory()
        case.with_user(self.chief_a).action_to_report()
        case.with_user(self.chief_a).action_notify()
        case.with_user(self.chief_a).action_close()
        self.assertEqual(case.state, "closed")
        with self.assertRaises(UserError):
            case.with_user(self.chief_a).action_notify()  # wrong starting state
        with self.assertRaises(AccessError):
            case.with_user(self.chief_a).action_reset_to_planning()
        case.with_user(self.admin_a).action_reset_to_planning()
        self.assertEqual(case.state, "planning")

    def test_only_admin_deletes(self):
        case = self._case(self.taxpayer_a)
        with self.assertRaises(AccessError):
            case.with_user(self.auditor_a).unlink()
        case.with_user(self.admin_a).unlink()
        self.assertFalse(case.exists())

    def test_creator_assigned_when_form_sends_empty_auditors(self):
        """The web form always sends auditor_ids, even when empty."""
        case = (
            self.env["verifiscale.audit.case"]
            .with_user(self.auditor_a)
            .create(
                {
                    "taxpayer_id": self.taxpayer_a.id,
                    "case_type": "vgc",
                    "year_from": 2024,
                    "year_to": 2024,
                    "auditor_ids": [(6, 0, [])],
                }
            )
        )
        self.assertEqual(case.auditor_ids, self.auditor_a)
