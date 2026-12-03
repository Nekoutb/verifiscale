from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install", "verifiscale")
class TestInstall(TransactionCase):
    """Phase 0: the module installs with its roles and menu root."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.auditor = new_test_user(
            cls.env, login="vf_auditor", groups="verifiscale.group_verifiscale_auditor"
        )
        cls.vf_admin = new_test_user(
            cls.env, login="vf_admin", groups="verifiscale.group_verifiscale_admin"
        )
        cls.internal = new_test_user(cls.env, login="vf_internal", groups="base.group_user")

    def test_role_chain(self):
        """Each role implies the one below it (Admin > Chief > Supervisor > Auditor)."""
        ref = self.env.ref
        admin = ref("verifiscale.group_verifiscale_admin")
        for xmlid in (
            "verifiscale.group_verifiscale_brigade_chief",
            "verifiscale.group_verifiscale_supervisor",
            "verifiscale.group_verifiscale_auditor",
            "base.group_user",
        ):
            self.assertIn(ref(xmlid), admin.all_implied_ids, xmlid)
        self.assertTrue(self.vf_admin.has_group("verifiscale.group_verifiscale_auditor"))
        self.assertFalse(self.auditor.has_group("verifiscale.group_verifiscale_admin"))

    def test_roles_share_one_privilege(self):
        privilege = self.env.ref("verifiscale.res_groups_privilege_verifiscale")
        self.assertEqual(len(privilege.group_ids), 4)

    def test_menu_root_visibility(self):
        """The app root is restricted to VeriFiscale roles and hidden from other users.

        Phase 0 only ships Configuration > Settings (system admins), so the root is
        visible to a VeriFiscale admin who is also a system admin. Auditors see it
        from Phase 1, when the first menus with actions land.
        """
        root = self.env.ref("verifiscale.menu_verifiscale_root")
        self.assertEqual(root.group_ids, self.env.ref("verifiscale.group_verifiscale_auditor"))
        Menu = self.env["ir.ui.menu"]
        self.assertIn(root.id, Menu.with_user(self.env.ref("base.user_admin"))._visible_menu_ids())
        self.assertNotIn(root.id, Menu.with_user(self.internal)._visible_menu_ids())
