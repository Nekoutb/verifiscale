from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import VeriFiscaleCase


@tagged("post_install", "-at_install", "verifiscale")
class TestCompanyIsolation(VeriFiscaleCase):
    """Spec story 13 (fixes weakness 1): nothing of company B is visible from company A."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case_b = cls._case(cls.taxpayer_b)

    def test_search_hides_other_company(self):
        for model, record in (
            ("verifiscale.taxpayer", self.taxpayer_b),
            ("verifiscale.audit.case", self.case_b),
        ):
            Model = self.env[model].with_user(self.auditor_a)
            self.assertNotIn(record, Model.search([]), model)
            self.assertFalse(Model.search_count([("id", "=", record.id)]), model)

    def test_open_by_id_is_refused(self):
        """Knowing a record's ID (a link) is not enough to read or change it."""
        for record in (self.taxpayer_b, self.case_b):
            as_a = record.with_user(self.auditor_a)
            with self.assertRaises(AccessError):
                as_a.read(["name"])
            with self.assertRaises(AccessError):
                as_a.write({"name": "hijacked"})

    def test_export_is_refused(self):
        """Even with the export right, the company rule blocks the record."""
        self.auditor_a.group_ids = [(4, self.env.ref("base.group_allow_export").id)]
        with self.assertRaises(AccessError):
            self.case_b.with_user(self.auditor_a).export_data(["name"])

    def test_cannot_create_in_other_company(self):
        with self.assertRaises(AccessError):
            self.env["verifiscale.taxpayer"].with_user(self.auditor_a).create(
                {"name": "X", "niu": "P011111111111Z", "company_id": self.company_b.id}
            )

    def test_admin_of_a_cannot_see_b(self):
        Case = self.env["verifiscale.audit.case"].with_user(self.admin_a)
        self.assertNotIn(self.case_b, Case.search([]))

    def test_brigade_scoping(self):
        """An auditor outside the brigade does not see its cases (story 14)."""
        case = self._case(self.taxpayer_a, brigade_id=self.brigade_a.id)
        Case = self.env["verifiscale.audit.case"]
        self.assertIn(case, Case.with_user(self.auditor_a).search([]))  # brigade member
        self.assertIn(case, Case.with_user(self.chief_a).search([]))  # brigade chief
        self.assertIn(case, Case.with_user(self.admin_a).search([]))  # admin sees all
        self.assertNotIn(case, Case.with_user(self.auditor_a2).search([]))
        case.auditor_ids = [(4, self.auditor_a2.id)]
        self.assertIn(case, Case.with_user(self.auditor_a2).search([]))  # once assigned
