from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import VeriFiscaleCase


@tagged("post_install", "-at_install", "verifiscale")
class TestTaxpayer(VeriFiscaleCase):
    """Spec story 6 (first half): NIU checked and unique in my company."""

    def test_auditor_creates_taxpayer(self):
        tp = (
            self.env["verifiscale.taxpayer"]
            .with_user(self.auditor_a)
            .create({"name": "GAMMA ETS", "niu": " p012345678901q "})
        )
        self.assertEqual(tp.niu, "P012345678901Q", "NIU is normalised")
        self.assertEqual(tp.company_id, self.company_a, "defaults to the user's company")

    def test_niu_format(self):
        Taxpayer = self.env["verifiscale.taxpayer"].with_user(self.auditor_a)
        for bad in ("12345", "M04120001234A", "MM41200012345A", "M041200012345"):
            with self.assertRaises(ValidationError, msg=bad):
                Taxpayer.create({"name": "Bad", "niu": bad})

    def test_niu_unique_per_company(self):
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError):
            self.env["verifiscale.taxpayer"].create(
                {"name": "Dup", "niu": self.taxpayer_a.niu, "company_id": self.company_a.id}
            )

    def test_same_niu_allowed_in_other_company(self):
        tp = self.env["verifiscale.taxpayer"].create(
            {"name": "Same", "niu": self.taxpayer_a.niu, "company_id": self.company_b.id}
        )
        self.assertTrue(tp)

    def test_case_count(self):
        self._case(self.taxpayer_a)
        self._case(self.taxpayer_a, year_from=2022, year_to=2023)
        self.assertEqual(self.taxpayer_a.case_count, 2)
