import base64

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .common import VeriFiscaleCase

TB = (
    "Compte;Intitulé;Solde initial débit;Solde initial crédit;Mouvement débit;"
    "Mouvement crédit;Solde débit;Solde crédit\n"
    "101000;Capital;0;5000000;0;0;0;5000000\n"
    "521000;Banque;5000000;0;3000000;1000000;7000000;0\n"
    "571000;Caisse;0;0;0;200000;0;200000\n"
    "601000;Achats;0;0;1000000;0;1000000;0\n"
    "701000;Ventes;0;0;0;2800000;0;2800000\n"
)
GL = (
    "Date;Compte;Libellé;Débit;Crédit\n"
    "10/01/2024;601000;Achat ciment;1000000;0\n"
    "10/01/2024;521000;Achat ciment;0;1000000\n"
    "15/02/2024;521000;Vente;3000000;0\n"
    "15/02/2024;701000;Vente;0;2800000\n"
    "15/02/2024;571000;Sortie caisse;0;200000\n"
)


@tagged("post_install", "-at_install", "verifiscale")
class TestFlow(VeriFiscaleCase):
    """End to end, only as restricted users: no admin, no sudo."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.supervisor_a = new_test_user(
            cls.env,
            login="vf_sup_a",
            groups="verifiscale.group_verifiscale_supervisor",
            company_id=cls.company_a.id,
            company_ids=[(6, 0, cls.company_a.ids)],
        )
        cls.brigade_a.member_ids = [(4, cls.supervisor_a.id)]

    def _import(self, case, kind, text):
        wizard = (
            self.env["verifiscale.import.wizard"]
            .with_user(self.auditor_a)
            .create(
                {
                    "case_id": case.id,
                    "kind": kind,
                    "fiscal_year": 2024,
                    "file": base64.b64encode(text.encode()),
                    "filename": f"{kind}.csv",
                }
            )
        )
        wizard.action_read_file()
        wizard.balance_ack = True
        wizard.action_confirm()

    def test_full_flow(self):
        env_aud = self.env(user=self.auditor_a)
        env_aud = env_aud(context=dict(env_aud.context, allowed_company_ids=self.company_a.ids))
        taxpayer = env_aud["verifiscale.taxpayer"].create(
            {"name": "GAMMA BTP SARL", "niu": "P071400011223C"}
        )
        case = env_aud["verifiscale.audit.case"].create(
            {
                "taxpayer_id": taxpayer.id,
                "case_type": "vgc",
                "year_from": 2024,
                "year_to": 2024,
                "brigade_id": self.brigade_a.id,
            }
        )
        self.assertEqual(case.auditor_ids, self.auditor_a, "creator assigned")
        case.action_start_fieldwork()

        self._import(case, "tb", TB)
        self._import(case, "gl", GL)
        self.assertEqual(case.dataset_count, 2)

        run = env_aud["verifiscale.control.run"]._execute(case, ["A", "B", "C", "D", "H"])
        self.assertTrue(run.finding_ids)
        cash = run.finding_ids.filtered(lambda f: f.code == "A-X1")
        self.assertTrue(cash, "credit cash balance found")
        case.action_compute_is_analyses()
        case.action_run_reconciliations()
        self.assertTrue(case.reconciliation_ids)
        case.action_print_report()

        # Story 15: the supervisor sees the brigade's case and validates a verdict.
        sup_case = case.with_user(self.supervisor_a)
        self.assertIn(case, sup_case.search([]))
        finding = cash.with_user(self.auditor_a)
        finding.action_confirm()
        finding.with_user(self.supervisor_a).action_validate()
        self.assertTrue(finding.validated)

        # Story 16: only the chief reassigns and moves the case on.
        with self.assertRaises(AccessError):
            case.write({"auditor_ids": [(4, self.auditor_a2.id)]})
        with self.assertRaises(AccessError):
            case.action_to_report()
        chief_case = case.with_user(self.chief_a)
        chief_case.write({"auditor_ids": [(4, self.auditor_a2.id)]})
        self.assertIn(self.auditor_a2, case.auditor_ids)
        chief_case.action_to_contradictory()
        chief_case.action_to_report()
        chief_case.action_notify()
        chief_case.action_close()
        self.assertEqual(case.state, "closed")

        events = set(
            self.env["verifiscale.audit.log"]
            .search([("res_model", "=", "verifiscale.audit.case"), ("res_id", "=", case.id)])
            .mapped("event")
        )
        self.assertLessEqual({"create", "state", "run", "export"}, events)

    def test_auditor_cannot_reassign_brigade(self):
        case = self._case(self.taxpayer_a, auditor_ids=[(6, 0, self.auditor_a.ids)])
        with self.assertRaises(AccessError):
            case.with_user(self.auditor_a).write({"brigade_id": self.brigade_a.id})
        self.assertFalse(case.with_user(self.auditor_a).can_assign)
        self.assertTrue(case.with_user(self.chief_a).can_assign)
