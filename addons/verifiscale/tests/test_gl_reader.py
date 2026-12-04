import datetime

from odoo.exceptions import AccessError, UserError
from odoo.tests import BaseCase, tagged

from ..services import gl_reader
from .common import VeriFiscaleCase


@tagged("post_install", "-at_install", "verifiscale")
class TestTrialBalanceFromLedger(BaseCase):
    def test_build_trial_balance(self):
        opening = {
            "521": ("Banque", 1000.0, 0.0),
            "101": ("Capital", 0.0, 800.0),
            "601": ("Achats", 300.0, 0.0),  # previous year: closed into 1210
            "701": ("Ventes", 0.0, 500.0),
        }
        period = [
            {"account_code": "601", "account_name": "Achats", "debit": 100.0, "credit": 0.0},
            {"account_code": "521", "account_name": "Banque", "debit": 0.0, "credit": 100.0},
        ]
        tb = {r["account_code"]: r for r in gl_reader.build_trial_balance(opening, period)}
        self.assertEqual(tb["521"]["opening_debit"], 1000)
        self.assertEqual(tb["521"]["closing_debit"], 900)
        self.assertEqual(tb["601"]["opening_debit"], 0, "class 6 opens at zero")
        self.assertEqual(tb["601"]["closing_debit"], 100)
        self.assertEqual(tb[gl_reader.RETAINED_EARNINGS]["opening_credit"], 200)
        total_debit = sum(r["closing_debit"] for r in tb.values())
        total_credit = sum(r["closing_credit"] for r in tb.values())
        self.assertEqual(total_debit, total_credit)


@tagged("post_install", "-at_install", "verifiscale")
class TestGlPull(VeriFiscaleCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)])

    def _wizard(self, user=None):
        return (
            self.env["verifiscale.gl.pull.wizard"]
            .with_user(user or self.auditor_a)
            .with_company(self.company_a)
            .create({"case_id": self.case.id, "fiscal_year": 2024})
        )

    def test_refused_when_not_allowed(self):
        wizard = self._wizard()
        self.assertEqual(wizard.date_from, datetime.date(2024, 1, 1))
        self.assertFalse(wizard.available)
        with self.assertRaisesRegex(UserError, "not allowed"):
            wizard.action_pull()

    def test_other_company_refused(self):
        with self.assertRaises(AccessError):
            self._wizard(user=self.auditor_b).action_pull()

    def test_pull_when_accounting_installed(self):
        if not gl_reader.accounting_installed(self.env):
            self.skipTest("Accounting is not installed")
        env = self.env
        self.auditor_a.group_ids |= env.ref("account.group_account_readonly")
        self.company_a.verifiscale_gl_access = True
        journal = env["account.journal"].create(
            {"name": "VF Misc", "code": "VFM", "type": "general", "company_id": self.company_a.id}
        )

        def account(code, name, account_type):
            return env["account.account"].create(
                {
                    "code": code,
                    "name": name,
                    "account_type": account_type,
                    "company_ids": [(6, 0, self.company_a.ids)],
                }
            )

        bank = account("521100", "Banque VF", "asset_current")
        sales = account("701100", "Ventes VF", "income")
        capital = account("101100", "Capital VF", "equity")

        def move(date, lines, post=True):
            m = env["account.move"].create(
                {
                    "journal_id": journal.id,
                    "date": date,
                    "company_id": self.company_a.id,
                    "line_ids": [
                        (0, 0, {"account_id": a.id, "debit": d, "credit": c, "name": "VF"})
                        for a, d, c in lines
                    ],
                }
            )
            if post:
                m.action_post()
            return m

        move("2023-06-30", [(bank, 1000, 0), (capital, 0, 1000)])
        move("2024-03-31", [(bank, 500, 0), (sales, 0, 500)])
        draft = move("2024-04-30", [(bank, 70, 0), (sales, 0, 70)], post=False)
        before = (draft.state, sum(env["account.move.line"].search([]).mapped("debit")))

        action = self._wizard().action_pull()
        datasets = env["verifiscale.dataset"].search(action["domain"])
        gl = datasets.filtered(lambda d: d.kind == "gl")
        tb = datasets.filtered(lambda d: d.kind == "tb")
        self.assertEqual(gl.source, "odoo_gl")
        self.assertEqual(gl.line_count, 2, "only posted 2024 items")
        self.assertEqual(gl.total_debit, 500)
        bank_tb = tb.tb_line_ids.filtered(lambda line: line.account_code == "521100")
        self.assertEqual(bank_tb.opening_debit, 1000)
        self.assertEqual(bank_tb.closing_debit, 1500)
        self.assertTrue(tb.balanced)
        after = (draft.state, sum(env["account.move.line"].search([]).mapped("debit")))
        self.assertEqual(before, after, "the ledger is unchanged")
        log = env["verifiscale.audit.log"].search([("event", "=", "gl_pull")])
        self.assertEqual(len(log), 1)
