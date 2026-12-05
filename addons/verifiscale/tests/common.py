from odoo.tests import TransactionCase, new_test_user


class VeriFiscaleSetup:
    """Two companies, a brigade in company A and one user per role.

    Tests act as these restricted users (``with_user``), never as admin.
    Mixin: put it before the Odoo test class (``TransactionCase``, ``HttpCase``).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Company = cls.env["res.company"]
        cls.company_a = Company.create({"name": "VF Company A"})
        cls.company_b = Company.create({"name": "VF Company B"})

        def user(login, group, company):
            return new_test_user(
                cls.env,
                login=login,
                groups=f"verifiscale.{group}",
                company_id=company.id,
                company_ids=[(6, 0, company.ids)],
            )

        cls.auditor_a = user("vf_aud_a", "group_verifiscale_auditor", cls.company_a)
        cls.auditor_a2 = user("vf_aud_a2", "group_verifiscale_auditor", cls.company_a)
        cls.chief_a = user("vf_chief_a", "group_verifiscale_brigade_chief", cls.company_a)
        cls.admin_a = user("vf_admin_a", "group_verifiscale_admin", cls.company_a)
        cls.auditor_b = user("vf_aud_b", "group_verifiscale_auditor", cls.company_b)

        cls.brigade_a = cls.env["verifiscale.brigade"].create(
            {
                "name": "Brigade 1",
                "company_id": cls.company_a.id,
                "chief_id": cls.chief_a.id,
                "member_ids": [(6, 0, cls.auditor_a.ids)],
            }
        )
        cls.taxpayer_a = cls.env["verifiscale.taxpayer"].create(
            {"name": "SOCIETE ALPHA SARL", "niu": "M041200012345A", "company_id": cls.company_a.id}
        )
        cls.taxpayer_b = cls.env["verifiscale.taxpayer"].create(
            {"name": "SOCIETE BETA SA", "niu": "M051300067890B", "company_id": cls.company_b.id}
        )

    @classmethod
    def _case(cls, taxpayer, **vals):
        vals.setdefault("case_type", "vgc")
        vals.setdefault("year_from", 2024)
        vals.setdefault("year_to", 2024)
        return cls.env["verifiscale.audit.case"].create(
            {"taxpayer_id": taxpayer.id, "company_id": taxpayer.company_id.id, **vals}
        )


class VeriFiscaleCase(VeriFiscaleSetup, TransactionCase):
    """The shared records, for tests that run in one transaction."""
