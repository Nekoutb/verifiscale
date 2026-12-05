"""The other tabular files: FEC, journals, partner sub-ledgers, aged balances,
bank statements and inventory listings (readers, import, reconciliations, checks)."""

import base64
import datetime

from odoo.tests import BaseCase, tagged

from ..engine import core, rates, reconciliations
from ..services import controls_runner
from ..services import import_readers as R
from .common import VeriFiscaleCase
from .test_engine import EngineCase, gl_line, tb_line
from .test_import import GL_ROWS, TB_CSV, _gl_xlsx

D = datetime.date

# The opening entries (journal AN) are left out; V1 and V2 are each unbalanced
# by 500 the other way, so the file balances but two entries do not.
FEC = (
    "JournalCode|JournalLib|EcritureNum|EcritureDate|CompteNum|CompteLib|CompAuxNum|CompAuxLib|"
    "PieceRef|PieceDate|EcritureLib|Debit|Credit|EcritureLet|DateLet|ValidDate|Montantdevise|"
    "Idevise\n"
    "AN|A nouveaux|AN1|20240101|521000|Banque|||AN|20240101|A nouveaux|2500000,00|0,00|||||\n"
    "AN|A nouveaux|AN1|20240101|101000|Capital|||AN|20240101|A nouveaux|0,00|2500000,00|||||\n"
    "VT|Ventes|V1|20240105|411100|Clients|C001|CLIENT ALPHA|F1|20240105|Facture 1|1192500,00|0,00"
    "|||||\n"
    "VT|Ventes|V1|20240105|701000|Ventes|||F1|20240105|Facture 1|0,00|1000000,00|||||\n"
    "VT|Ventes|V1|20240105|443100|TVA facturée|||F1|20240105|Facture 1|0,00|192000,00|||||\n"
    "VT|Ventes|V2|20240210|411100|Clients|C001|CLIENT ALPHA|F2|20240210|TOTAL ENERGIES F2"
    "|119250,00|0,00|||||\n"
    "VT|Ventes|V2|20240210|701000|Ventes|||F2|20240210|TOTAL ENERGIES F2|0,00|100000,00|||||\n"
    "VT|Ventes|V2|20240210|443100|TVA facturée|||F2|20240210|TOTAL ENERGIES F2|0,00|19750,00"
    "|||||\n"
)
FEC_SIGNED = (
    "JournalCode\tEcritureNum\tEcritureDate\tCompteNum\tEcritureLib\tMontant\tSens\n"
    "VT\tV1\t20240301\t411100\tVente A\t1192500,00\tD\n"
    "VT\tV1\t20240301\t701000\tVente A\t1000000,00\tC\n"
    "VT\tV1\t20240301\t443100\tVente A\t192500,00\tC\n"
)
JOURNAL_SALES = """Date;Code journal;N° pièce;Compte;Intitulé du compte;Libellé;Débit;Crédit
05/01/2024;VT;V001;411100;Clients;Facture 001;1 192 500;
05/01/2024;VT;V001;701000;Ventes;Facture 001;;1 000 000
05/01/2024;VT;V001;443100;TVA facturée;Facture 001;;192 500
;;;Total journal;;;1 192 500;1 192 500
"""
JOURNAL_PURCHASES = """Entry date,Journal,Entry,Account,Label,Debit,Credit
2024-01-08,ACH,A001,601000,Purchase,500000,0
2024-01-08,ACH,A001,401100,Purchase,0,500000
"""
# Agrees with account 401100 of TB_CSV (closing credit 2 200 000).
SUBLEDGER_AP = """\
Code tiers;Nom du tiers;Date;Journal;N° pièce;Libellé;Échéance;Lettrage;Débit;Crédit
F001;SOFAMAC SARL;01/01/2024;AN;AN1;Report à nouveau;;;0;1 000 000
F001;SOFAMAC SARL;05/01/2024;ACH;P001;Facture F123;04/02/2024;A;0;5 200 000
F001;SOFAMAC SARL;15/02/2024;BQ;CHQ1;Règlement;;A;3 700 000;0
F002;TOTAL ENERGIES CAMEROUN;10/03/2024;BQ;CHQ2;Avance sur commande;;;300 000;0
;Total fournisseurs;;;;;;;4 000 000;6 200 000
"""
SUBLEDGER_GROUPED = """Compte;Intitulé;Date;Pièce;Libellé;Débit;Crédit;Solde
411001;CLIENT ALPHA;;;;1 500 000;500 000;1 000 000
;;05/01/2024;V001;Facture 001;1 500 000;;
;;20/02/2024;BQ12;Règlement;;500 000;
411002;CLIENT BETA;;;;0;200 000;-200 000
;;20/03/2024;BQ15;Avance reçue;;200 000;
Total général;;;;;1 500 000;700 000;800 000
"""
SUBLEDGER_BALANCES = """Supplier,Balance
SOFAMAC,2500000
TOTAL ENERGIES,-300000
Total,2200000
"""
AGING_AP = """\
Code fournisseur;Fournisseur;Total;Non échu;1-30 jours;31-60 jours;61-90 jours;> 90 jours
F001;SOFAMAC SARL;1 500 000;500 000;0;0;0;1 000 000
F002;TOTAL ENERGIES;-300 000;-300 000;0;0;0;0
F003;CIMENCAM;700 000;0;700 000;0;0;0
Total;;1 900 000;200 000;700 000;0;0;1 000 000
"""
# Agrees with account 411100 of TB_CSV (closing debit 10 000 000).
AGING_AR = """Customer,Total,Not due,1-30,31-60,61-90,91-120,Older
CLIENT ALPHA,7500000,5000000,1000000,0,0,500000,1000000
CLIENT BETA,3000000,3000000,0,0,0,0,0
CLIENT GAMMA,-500000,-500000,0,0,0,0,0
Aged Receivable,10000000,7500000,1000000,0,0,500000,1000000
"""
AGING_ITEMS = """Partner,Invoice Date,Due Date,Invoice,Total
CLIENT ALPHA,,,,900000
,2023-01-10,2023-02-10,INV/2023/0001,900000
CLIENT BETA,2024-12-01,2024-12-31,INV/2024/0099,400000
"""
# Agrees with account 521000 of TB_CSV (opening 2 500 000, closing 5 500 000).
BANK = """Relevé de compte 2024;;;;
Date;Libellé;Débit;Crédit;Solde
;SOLDE INITIAL;;;2 500 000
05/01/2024;VERSEMENT ESPECES;;12 000 000;14 500 000
15/02/2024;CHQ 1 TOTAL ENERGIES;8 900 000;;5 600 000
20/02/2024;SOLDE DE TOUT COMPTE M. NGO;100 000;;5 500 000
;Total des mouvements;9 000 000;12 000 000;
;NOUVEAU SOLDE AU 31/12/2024;;;5 500 000
"""
BANK_SIGNED = """Transaction date,Description,Amount,Balance
2024-03-05,Bank charges,-2500,3497500
2024-03-01,Deposit,500000,3500000
"""
INVENTORY = """Référence;Désignation;Famille;Unité;Quantité;Prix unitaire;Valeur
A001;Ciment 50 kg;Matériaux;sac;100;5 000;500 000
A002;Fer à béton;Matériaux;barre;40;7 500;
A003;TOTAL Quartz 5L;Lubrifiants;bidon;10;20 000;200 000
;Total;;;;;1 000 000
"""
INVENTORY_EN = """Product,Quantity On Hand,Cost
Widget,10,1500
Gadget,3,20000
"""


def read(text, filename, kind):
    headers, rows = R.read_table(text.encode("utf-8"), filename)
    mapping = R.guess_mapping(headers, kind)
    records, errors = R.convert_rows(rows, mapping, kind)
    return {headers[i]: key for i, key in mapping.items()}, records, errors


@tagged("post_install", "-at_install", "verifiscale")
class TestFileReaders(BaseCase):
    """Readers of the new kinds on small files, French and English headers."""

    def test_fec(self):
        mapping, records, errors = read(FEC, "fec.txt", "fec")
        self.assertFalse(errors)
        self.assertEqual(
            mapping,
            {
                "JournalCode": "journal",
                "JournalLib": "journal_name",
                "EcritureNum": "entry_ref",
                "EcritureDate": "date",
                "CompteNum": "account_code",
                "CompteLib": "account_name",
                "CompAuxLib": "partner",
                "EcritureLib": "label",
                "Debit": "debit",
                "Credit": "credit",
            },
        )
        self.assertEqual(R.missing_required(dict(enumerate(mapping.values())), "fec"), [])
        self.assertEqual(len(records), 6, "the two opening entries are left out")
        self.assertEqual(records[0]["date"], D(2024, 1, 5))
        self.assertEqual(records[0]["partner"], "CLIENT ALPHA")
        self.assertEqual(records[0]["debit"], 1_192_500)
        self.assertEqual(records[3]["label"], "TOTAL ENERGIES F2", "not read as a total row")
        self.assertNotIn("journal_name", records[0])
        totals = R.compute_totals(records, "fec")
        self.assertEqual((totals["debit"], totals["credit"]), (1_311_750, 1_311_750))
        self.assertTrue(totals["balanced"])

    def test_fec_amount_and_direction(self):
        mapping, records, errors = read(FEC_SIGNED, "fec.txt", "fec")
        self.assertFalse(errors)
        self.assertEqual(mapping["Montant"], "amount")
        self.assertEqual(mapping["Sens"], "direction")
        self.assertEqual([r["debit"] for r in records], [1_192_500, 0, 0])
        self.assertEqual([r["credit"] for r in records], [0, 1_000_000, 192_500])
        self.assertTrue(R.compute_totals(records, "fec")["balanced"])

    def test_compact_dates(self):
        self.assertEqual(R.parse_date("20241231"), D(2024, 12, 31))
        self.assertEqual(R.parse_date(20241231), D(2024, 12, 31))
        self.assertEqual(R.parse_date(45657), D(2024, 12, 31), "Excel serial dates still work")
        with self.assertRaises(ValueError):
            R.parse_date("123456")

    def test_journals(self):
        mapping, records, errors = read(JOURNAL_SALES, "ventes.csv", "journal")
        self.assertFalse(errors, "the total row is skipped, not an error")
        self.assertEqual(mapping["Code journal"], "journal")
        self.assertEqual(len(records), 3)
        self.assertTrue(R.compute_totals(records, "journal")["balanced"])
        mapping, records, errors = read(JOURNAL_PURCHASES, "purchases.csv", "journal")
        self.assertFalse(errors)
        self.assertEqual(
            mapping,
            {
                "Entry date": "date",
                "Journal": "journal",
                "Entry": "entry_ref",
                "Account": "account_code",
                "Label": "label",
                "Debit": "debit",
                "Credit": "credit",
            },
        )
        self.assertEqual(records[1]["credit"], 500_000)

    def test_subledger(self):
        mapping, records, errors = read(SUBLEDGER_AP, "aux_frs.csv", "sub_ledger_ap")
        self.assertFalse(errors)
        self.assertEqual(
            mapping,
            {
                "Code tiers": "partner_code",
                "Nom du tiers": "partner_name",
                "Date": "date",
                "Journal": "journal",
                "N° pièce": "entry_ref",
                "Libellé": "label",
                "Échéance": "due_date",
                "Lettrage": "matching",
                "Débit": "debit",
                "Crédit": "credit",
            },
        )
        self.assertEqual(len(records), 4, "the total row is skipped, TOTAL ENERGIES is kept")
        self.assertEqual({r["side"] for r in records}, {"ap"})
        self.assertEqual([r["line_type"] for r in records], ["opening", "entry", "entry", "entry"])
        self.assertEqual(records[1]["due_date"], D(2024, 2, 4))
        self.assertEqual(records[3]["partner_name"], "TOTAL ENERGIES CAMEROUN")
        totals = R.compute_totals(records, "sub_ledger_ap")
        self.assertEqual((totals["debit"], totals["credit"]), (4_000_000, 6_200_000))

    def test_subledger_grouped_by_partner(self):
        """The partner is printed once above its lines, with its totals."""
        _mapping, records, errors = read(SUBLEDGER_GROUPED, "aux_clients.csv", "sub_ledger_ar")
        self.assertFalse(errors)
        self.assertEqual(len(records), 3, "partner total rows are dropped, lines inherit")
        self.assertEqual(
            [(r["account_code"], r["partner_name"]) for r in records],
            [("411001", "CLIENT ALPHA"), ("411001", "CLIENT ALPHA"), ("411002", "CLIENT BETA")],
        )
        self.assertEqual(sum(r["debit"] - r["credit"] for r in records), 800_000)

    def test_subledger_signed_balances(self):
        """One row per partner with a balance printed positive for amounts owed."""
        mapping, records, errors = read(SUBLEDGER_BALANCES, "suppliers.csv", "sub_ledger_ap")
        self.assertFalse(errors)
        self.assertEqual(mapping, {"Supplier": "partner_name", "Balance": "balance"})
        self.assertEqual(
            [(r["partner_name"], r["debit"], r["credit"]) for r in records],
            [("SOFAMAC", 0, 2_500_000), ("TOTAL ENERGIES", 300_000, 0)],
        )
        self.assertIn("balance", R.missing_required({0: "partner_name"}, "sub_ledger_ap"))
        self.assertIn("partner_name", R.missing_required({1: "debit"}, "sub_ledger_ar"))

    def test_aging(self):
        mapping, records, errors = read(AGING_AP, "balance_agee.csv", "ap_aging")
        self.assertFalse(errors)
        self.assertEqual(
            mapping,
            {
                "Code fournisseur": "partner_code",
                "Fournisseur": "partner_name",
                "Total": "balance",
                "Non échu": "not_due",
                "1-30 jours": "due_1_30",
                "31-60 jours": "due_31_60",
                "61-90 jours": "due_61_90",
                "> 90 jours": "due_over_90",
            },
        )
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]["due_over_90"], 1_000_000)
        self.assertEqual(records[1]["balance"], -300_000, "a supplier in debit stays negative")
        totals = R.compute_totals(records, "ap_aging")
        self.assertEqual((totals["debit"], totals["credit"]), (1_900_000, 1_000_000))

        mapping, records, errors = read(AGING_AR, "aged_receivable.csv", "ar_aging")
        self.assertFalse(errors)
        self.assertEqual(mapping["91-120"], "due_over_90")
        self.assertEqual(mapping["Older"], "due_older")
        self.assertEqual(mapping["Customer"], "partner_name")
        self.assertEqual(len(records), 3, "the Aged Receivable total row is skipped")
        self.assertEqual({r["side"] for r in records}, {"ar"})
        self.assertEqual(sum(r["balance"] for r in records), 10_000_000)

    def test_aging_open_items(self):
        """One row per open invoice under its partner; no bucket, but dates."""
        mapping, records, errors = read(AGING_ITEMS, "aged.csv", "ar_aging")
        self.assertFalse(errors)
        self.assertEqual(mapping["Due Date"], "due_date")
        self.assertEqual(mapping["Invoice"], "document_ref")
        self.assertEqual(
            [(r["partner_name"], r["document_ref"], r["balance"]) for r in records],
            [("CLIENT ALPHA", "INV/2023/0001", 900_000), ("CLIENT BETA", "INV/2024/0099", 400_000)],
        )
        self.assertEqual(records[0]["due_date"], D(2023, 2, 10))

    def test_aging_sign_convention(self):
        """Payables printed negative (debit − credit) are turned positive."""
        text = "Fournisseur;Solde\nSOFAMAC;-2 500 000\nCIMENCAM;300 000\n"
        _mapping, records, _errors = read(text, "frs.csv", "ap_aging")
        self.assertEqual([r["balance"] for r in records], [2_500_000, -300_000])

    def test_bank_statement(self):
        mapping, records, errors = read(BANK, "releve.csv", "bank_statement")
        self.assertFalse(errors)
        self.assertEqual(
            mapping,
            {
                "Date": "date",
                "Libellé": "label",
                "Débit": "debit",
                "Crédit": "credit",
                "Solde": "balance",
            },
        )
        self.assertEqual(
            [r["line_type"] for r in records],
            ["opening", "movement", "movement", "movement", "closing"],
        )
        opening, closing = records[0], records[-1]
        self.assertEqual((opening["balance"], opening["date"]), (2_500_000, D(2024, 1, 5)))
        self.assertEqual((closing["balance"], closing["date"]), (5_500_000, D(2024, 12, 31)))
        self.assertEqual(records[3]["label"], "SOLDE DE TOUT COMPTE M. NGO", "a payment")
        totals = R.compute_totals(records, "bank_statement")
        self.assertEqual((totals["debit"], totals["credit"]), (9_000_000, 12_000_000))

    def test_bank_statement_signed_amount(self):
        """A signed amount (positive: money received), latest line first, and a
        running balance from which the opening and closing rows are derived."""
        mapping, records, errors = read(BANK_SIGNED, "statement.csv", "bank_statement")
        self.assertFalse(errors)
        self.assertEqual(
            mapping,
            {
                "Transaction date": "date",
                "Description": "label",
                "Amount": "amount",
                "Balance": "balance",
            },
        )
        by_type = {r["line_type"]: r for r in records if r["line_type"] != "movement"}
        self.assertEqual(by_type["opening"]["balance"], 3_000_000)
        self.assertEqual(by_type["opening"]["date"], D(2024, 3, 1))
        self.assertEqual(by_type["closing"]["balance"], 3_497_500)
        charges = next(r for r in records if r["label"] == "Bank charges")
        self.assertEqual((charges["debit"], charges["credit"]), (2_500, 0))
        self.assertIn("debit", R.missing_required({0: "date"}, "bank_statement"))

    def test_inventory(self):
        mapping, records, errors = read(INVENTORY, "inventaire.csv", "inventory_listing")
        self.assertFalse(errors)
        self.assertEqual(
            mapping,
            {
                "Référence": "item_code",
                "Désignation": "item_name",
                "Famille": "category",
                "Unité": "unit",
                "Quantité": "quantity",
                "Prix unitaire": "unit_cost",
                "Valeur": "value",
            },
        )
        self.assertEqual(len(records), 3, "the total row is skipped, TOTAL Quartz is kept")
        self.assertEqual(records[1]["value"], 300_000, "quantity × unit cost when no value")
        self.assertEqual(R.compute_totals(records, "inventory_listing")["debit"], 1_000_000)

        mapping, records, errors = read(INVENTORY_EN, "stock.csv", "inventory_listing")
        self.assertFalse(errors)
        self.assertEqual(
            mapping, {"Product": "item_name", "Quantity On Hand": "quantity", "Cost": "unit_cost"}
        )
        self.assertEqual([r["value"] for r in records], [15_000, 60_000])
        missing = R.missing_required({0: "item_name", 1: "quantity"}, "inventory_listing")
        self.assertIn("value", missing)


@tagged("post_install", "-at_install", "verifiscale")
class TestFileImport(VeriFiscaleCase):
    """Each new kind goes through the import wizard as a restricted auditor and
    its lines reach the engine."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.case = cls._case(cls.taxpayer_a, auditor_ids=[(6, 0, cls.auditor_a.ids)])

    def _import(self, kind, content, filename, **vals):
        if isinstance(content, str):
            content = base64.b64encode(content.encode("utf-8"))
        wizard = (
            self.env["verifiscale.import.wizard"]
            .with_user(self.auditor_a)
            .with_company(self.company_a)
            .create(
                {
                    "case_id": self.case.id,
                    "kind": kind,
                    "fiscal_year": 2024,
                    "file": content,
                    "filename": filename,
                    **vals,
                }
            )
        )
        wizard.action_read_file()
        self.assertEqual(wizard.step, "mapping")
        self.assertFalse(wizard.problems)
        self.assertTrue(wizard.preview)
        dataset = (
            self.env["verifiscale.dataset"]
            .with_user(self.auditor_a)
            .browse(wizard.action_confirm()["res_id"])
        )
        self.assertEqual(dataset.state, "done")
        self.assertTrue(dataset.has_lines)
        return dataset

    def _data(self):
        return controls_runner.build_case_data(self.case.with_user(self.auditor_a))

    def _assert_isolated(self, lines):
        """Other auditors (another company, or outside the case) see no line."""
        self.assertTrue(lines)
        self.assertEqual(lines.mapped("company_id"), self.company_a)
        self.assertEqual(lines.mapped("case_id"), self.case)
        for user in (self.auditor_a2, self.auditor_b):
            self.assertFalse(
                self.env[lines._name].with_user(user).search([("id", "in", lines.ids)])
            )

    def test_fec_only_runs_ledger_controls(self):
        """A case with a FEC and no general ledger runs the ledger controls."""
        dataset = self._import("fec", FEC, "fec_2024.txt")
        self.assertEqual(dataset.line_count, 6)
        self.assertTrue(dataset.balanced)
        self.assertEqual(dataset.total_debit, 1_311_750)
        lines = dataset.gl_line_ids
        self.assertEqual(len(lines), 6)
        self.assertEqual(lines[0].journal, "VT")
        self.assertEqual(str(lines[0].date), "2024-01-05")
        self._assert_isolated(lines)
        action = dataset.action_view_lines()
        self.assertEqual(action["res_model"], "verifiscale.gl.line")

        data = self._data()
        self.assertEqual(data.entries_source, {2024: "fec"})
        self.assertEqual(len(data.gl[2024]), 6)
        findings, skipped = core.run(data, categories=["A"])
        self.assertNotIn("A1", skipped, "the entries control ran on the FEC lines")
        unbalanced = [f for f in findings if f["code"] == "A1"]
        self.assertEqual(len(unbalanced), 1)
        self.assertIn("2 unbalanced", unbalanced[0]["evidence"])
        self.assertIn("A13-1", skipped, "no trial balance: TB controls are skipped")

    def test_one_entries_source_per_year(self):
        """With a general ledger and a FEC the controls read the ledger only;
        the FEC is reconciled with it."""
        fec = self._import("fec", FEC, "fec_2024.txt")
        gl = self._import("gl", _gl_xlsx(GL_ROWS), "grand_livre.xlsx")
        self.assertEqual((fec.state, gl.state), ("done", "done"), "kinds do not replace each other")
        data = self._data()
        self.assertEqual(data.entries_source, {2024: "gl"})
        self.assertEqual(len(data.gl[2024]), 4, "ledger lines only, no double loading")
        self.assertEqual(set(data.entries_other[2024]), {"fec"})
        self.assertEqual(data.entries_other[2024]["fec"]["411100"], 1_311_750)
        case = self.case.with_user(self.auditor_a)
        recs = self.env["verifiscale.reconciliation"].with_user(self.auditor_a)._run_for_case(case)
        sources = recs.filtered(lambda r: r.kind == "entries_sources")
        self.assertEqual(sources.state, "differences")
        self.assertIn("General ledger", sources.label_a)
        line = sources.line_ids.filtered(lambda ln: ln.label.startswith("411100"))
        self.assertEqual((line.value_a, line.value_b), (0, 1_311_750))

    def test_journals_add_up(self):
        """One file per journal: both are kept; the same file name replaces."""
        sales = self._import("journal", JOURNAL_SALES, "journal_ventes.csv")
        purchases = self._import("journal", JOURNAL_PURCHASES, "journal_achats.csv")
        self.assertEqual((sales.state, purchases.state), ("done", "done"))
        data = self._data()
        self.assertEqual(data.entries_source, {2024: "journal"})
        self.assertEqual(len(data.gl[2024]), 5)
        self.assertEqual({r["journal"] for r in data.gl[2024]}, {"VT", "ACH"})
        again = self._import("journal", JOURNAL_SALES, "journal_ventes.csv")
        self.assertEqual((sales.state, purchases.state, again.state), ("replaced", "done", "done"))
        self.assertEqual(len(self._data().gl[2024]), 5)
        # A FEC takes over the journals.
        self._import("fec", FEC, "fec_2024.txt")
        data = self._data()
        self.assertEqual(data.entries_source, {2024: "fec"})
        self.assertEqual(len(data.gl[2024]), 6)

    def test_subledger(self):
        dataset = self._import("sub_ledger_ap", SUBLEDGER_AP, "auxiliaire_fournisseurs.csv")
        self.assertEqual(dataset.line_count, 4)
        self.assertEqual((dataset.total_debit, dataset.total_credit), (4_000_000, 6_200_000))
        lines = dataset.subledger_line_ids
        self.assertEqual(len(lines), 4)
        self.assertEqual(set(lines.mapped("side")), {"ap"})
        opening = lines.filtered(lambda line: line.line_type == "opening")
        self.assertEqual((opening.partner_code, opening.credit), ("F001", 1_000_000))
        self._assert_isolated(lines)
        rows = self._data().subledgers[2024]
        self.assertEqual(len(rows), 4)
        advance = next(r for r in rows if r["partner_code"] == "F002")
        self.assertEqual(advance["partner_name"], "TOTAL ENERGIES CAMEROUN")
        self.assertEqual((advance["debit"], advance["date"]), (300_000, D(2024, 3, 10)))
        self.assertIsNone(advance["due_date"])
        self.assertEqual(advance["matching"], "")

    def test_aging(self):
        dataset = self._import("ar_aging", AGING_AR, "aged_receivable.csv")
        self.assertEqual(dataset.line_count, 3)
        self.assertEqual((dataset.total_debit, dataset.total_credit), (10_000_000, 1_500_000))
        lines = dataset.aging_line_ids
        self.assertEqual(set(lines.mapped("side")), {"ar"})
        alpha = lines.filtered(lambda line: line.partner_name == "CLIENT ALPHA")
        self.assertEqual((alpha.due_over_90, alpha.due_older), (500_000, 1_000_000))
        self._assert_isolated(lines)
        rows = self._data().aging[2024]
        self.assertEqual(sum(r["balance"] for r in rows), 10_000_000)
        self.assertEqual({r["side"] for r in rows}, {"ar"})

    def test_bank_statement(self):
        dataset = self._import("bank_statement", BANK, "releve_2024.csv", account_code="521")
        self.assertEqual(dataset.account_code, "521")
        self.assertEqual(dataset.line_count, 5)
        self.assertEqual((dataset.total_debit, dataset.total_credit), (9_000_000, 12_000_000))
        lines = dataset.bank_line_ids
        self.assertEqual(set(lines.mapped("account_code")), {"521"})
        closing = lines.filtered(lambda line: line.line_type == "closing")
        self.assertEqual((closing.balance, str(closing.date)), (5_500_000, "2024-12-31"))
        self._assert_isolated(lines)
        rows = self._data().bank[2024]
        self.assertEqual(len(rows), 5)
        self.assertEqual(sum(r["credit"] for r in rows), 12_000_000)
        # One statement per month or per account: files add up, same name replaces.
        other = self._import("bank_statement", BANK_SIGNED, "releve_bicec.csv", account_code="522")
        self.assertEqual((dataset.state, other.state), ("done", "done"))
        self.assertEqual(len(self._data().bank[2024]), 9)
        again = self._import("bank_statement", BANK, "releve_2024.csv", account_code="521")
        self.assertEqual((dataset.state, other.state, again.state), ("replaced", "done", "done"))

    def test_inventory(self):
        dataset = self._import("inventory_listing", INVENTORY, "inventaire_2024.csv")
        self.assertEqual(dataset.line_count, 3)
        self.assertEqual(dataset.total_debit, 1_000_000)
        lines = dataset.inventory_line_ids
        iron = lines.filtered(lambda line: line.item_code == "A002")
        self.assertEqual((iron.quantity, iron.unit_cost, iron.value), (40, 7_500, 300_000))
        self._assert_isolated(lines)
        rows = self._data().inventory[2024]
        self.assertEqual(sum(r["value"] for r in rows), 1_000_000)
        self.assertEqual(rows[0]["account_code"], "")

    def test_reconciliations_and_checks(self):
        """The files are reconciled with the trial balance and checked."""
        self._import("tb", TB_CSV, "balance.csv")
        self._import("sub_ledger_ap", SUBLEDGER_AP, "auxiliaire_fournisseurs.csv")
        self._import("ar_aging", AGING_AR, "aged_receivable.csv")
        self._import("bank_statement", BANK, "releve_2024.csv", account_code="521")
        self._import("inventory_listing", INVENTORY, "inventaire_2024.csv")
        case = self.case.with_user(self.auditor_a)
        recs = self.env["verifiscale.reconciliation"].with_user(self.auditor_a)._run_for_case(case)
        states = {r.kind: r.state for r in recs}
        self.assertEqual(states["ap_subledger"], "ok")
        self.assertEqual(states["ar_aging"], "ok")
        self.assertEqual(states["bank_statement"], "ok")
        self.assertEqual(states["inventory_listing"], "differences", "no stock in the books")
        self.assertNotIn("ar_subledger", states)
        self.assertNotIn("ap_aging", states)
        self.assertNotIn("entries_sources", states)
        suppliers = recs.filtered(lambda r: r.kind == "ap_subledger").line_ids
        self.assertEqual((suppliers.value_a, suppliers.value_b), (2_200_000, 2_200_000))

        Run = self.env["verifiscale.control.run"].with_user(self.auditor_a)
        run = Run._execute(case, ["A", "G"])
        found = {f.code: f for f in run.finding_ids}
        advance = f"TOTAL ENERGIES CAMEROUN: {core.fmt(300_000)}"
        self.assertIn(advance, found["A-X5"].evidence)
        self.assertEqual(found["A-X5"].base, 300_000)
        self.assertIn("CLIENT GAMMA", found["A-X6"].evidence)
        self.assertEqual(found["G-X4"].base, 1_000_000)
        self.assertEqual(found["G-X5"].base, 1_500_000)
        self.assertNotIn("G-X1", found)
        self.assertNotIn("G-X2", found)
        self.assertIn("G-X3", run.skipped, "no ledger: bank receipts cannot be checked")
        summary = (
            self.env["verifiscale.control.run.wizard"]
            .with_user(self.auditor_a)
            .create({"case_id": case.id})
            .dataset_summary
        )
        self.assertIn("Bank statement", summary)


def sub(side, partner, debit=0.0, credit=0.0, date=None, line_type="entry", account=""):
    return {
        "side": side,
        "line_type": line_type,
        "partner_code": "",
        "partner_name": partner,
        "account_code": account,
        "date": D.fromisoformat(date) if date else None,
        "journal": "",
        "entry_ref": "",
        "label": "",
        "due_date": None,
        "matching": "",
        "debit": debit,
        "credit": credit,
    }


def aged(side, partner, balance, over_90=0.0, older=0.0, due_date=None, account=""):
    return {
        "side": side,
        "partner_code": "",
        "partner_name": partner,
        "account_code": account,
        "document_ref": "",
        "document_date": None,
        "due_date": D.fromisoformat(due_date) if due_date else None,
        "balance": balance,
        "not_due": balance - over_90 - older if over_90 or older else 0.0,
        "due_1_30": 0.0,
        "due_31_60": 0.0,
        "due_61_90": 0.0,
        "due_over_90": over_90,
        "due_older": older,
    }


def stmt(date, debit=0.0, credit=0.0, balance=0.0, line_type="movement", account="521"):
    return {
        "account_code": account,
        "line_type": line_type,
        "date": D.fromisoformat(date),
        "value_date": None,
        "entry_ref": "",
        "label": "",
        "debit": debit,
        "credit": credit,
        "balance": balance,
    }


def item(name, value, account=""):
    return {
        "item_code": "",
        "item_name": name,
        "account_code": account,
        "category": "",
        "location": "",
        "unit": "",
        "quantity": 1.0,
        "unit_cost": value,
        "value": value,
    }


PARTNER_TB = [
    tb_line("401100", cc=2_200_000, oc=1_000_000),
    tb_line("408100", cc=300_000),
    tb_line("411100", cd=10_000_000, od=8_000_000),
    tb_line("418100", cd=700_000),
    tb_line("521000", cd=5_500_000, od=2_500_000),
]
STATEMENT = [
    stmt("2024-01-01", balance=2_500_000, line_type="opening"),
    stmt("2024-01-05", credit=12_000_000),
    stmt("2024-02-15", debit=9_000_000),
    stmt("2024-12-31", balance=5_500_000, line_type="closing"),
]
BANK_GL = [
    gl_line("2024-01-05", "521000", debit=12_000_000),
    gl_line("2024-01-05", "411100", credit=12_000_000),
    gl_line("2024-02-15", "521000", credit=9_000_000),
    gl_line("2024-02-15", "401100", debit=9_000_000),
]
FILE_CODES = {"A-X5", "A-X6", "G-X1", "G-X2", "G-X3", "G-X4", "G-X5"}


@tagged("post_install", "-at_install", "verifiscale")
class TestFileEngine(EngineCase):
    """Reconciliations and checks of the new files, without a database."""

    def files(self, tb=None, gl=None, **containers):
        data = self.data(tb=PARTNER_TB if tb is None else tb, gl=gl)
        for name, lines in containers.items():
            getattr(data, name)[2024] = lines
        return data

    def lines(self, data, kind):
        outcome = reconciliations.reconcile(data, kind, 2024)
        return None if outcome is None else outcome[2]

    def diffs(self, data, kind):
        return {
            ln["key"]: ln["value_a"] - ln["value_b"]
            for ln in self.lines(data, kind)
            if ln["value_a"] != ln["value_b"]
        }

    def found(self, data):
        findings, skipped = core.run(data, codes=FILE_CODES)
        by_code = {}
        for f in findings:
            by_code.setdefault(f["code"], []).append(f)
        return by_code, set(skipped)

    def test_registered(self):
        self.assertLessEqual(FILE_CODES, set(core.REGISTRY))
        for code in FILE_CODES:
            self.assertIn("Not in the 143-control catalogue", core.REGISTRY[code].func.__doc__)

    def test_silent_without_files(self):
        """Without the files nothing is reconciled or reported."""
        data = self.files(gl=BANK_GL)
        found, skipped = self.found(data)
        self.assertEqual(found, {})
        self.assertEqual(skipped, FILE_CODES)
        for kind in ("entries_sources", "ap_subledger", "ar_subledger", "ap_aging", "ar_aging"):
            self.assertIsNone(self.lines(data, kind), kind)
        self.assertIsNone(self.lines(data, "bank_statement"))
        self.assertIsNone(self.lines(data, "inventory_listing"))
        # A file of the other side does not create an empty reconciliation.
        data = self.files(subledgers=[sub("ap", "SOFAMAC", credit=2_200_000)])
        self.assertIsNone(self.lines(data, "ar_subledger"))

    def test_entries_sources(self):
        data = self.files(gl=BANK_GL)
        data.entries_source[2024] = "gl"
        data.entries_other[2024] = {"fec": {"521000": 3_000_000, "411100": -11_000_000}}
        self.assertEqual(
            self.diffs(data, "entries_sources"),
            {"fec-411100": -1_000_000, "fec-401100": 9_000_000},
        )
        label_a, _label_b, _lines = reconciliations.reconcile(data, "entries_sources", 2024)
        self.assertEqual(label_a, "General ledger (used by the controls)")

    def test_subledger_balances(self):
        """Balances per partner against the accounts 40, 408 left out."""
        ledger = [sub("ap", "SOFAMAC", credit=2_500_000), sub("ap", "TOTAL", debit=300_000)]
        data = self.files(subledgers=ledger)
        self.assertEqual(
            self.lines(data, "ap_subledger"),
            [
                {
                    "key": "ap-40",
                    "label": "Suppliers 40 (408 left out)",
                    "value_a": 2_200_000,
                    "value_b": 2_200_000,
                }
            ],
        )
        found, skipped = self.found(data)
        self.assertEqual(set(found), {"A-X5"})
        self.assertEqual(found["A-X5"][0]["base"], 300_000)
        self.assertIn("1 supplier(s) with a debit balance", found["A-X5"][0]["evidence"])
        self.assertNotIn("G-X1", skipped)
        # A missing supplier invoice: the sub-ledger no longer agrees.
        ledger[0]["credit"] = 2_300_000
        self.assertEqual(self.diffs(data, "ap_subledger"), {"ap-40": -200_000})
        found, _skipped = self.found(data)
        self.assertEqual(found["G-X1"][0]["base"], 200_000)
        self.assertEqual(found["G-X1"][0]["account_code"], "40")

    def test_subledger_movements_only(self):
        """Entries without opening balances: TB opening + movements; no
        partner balance, so A-X5 does not read them."""
        ledger = [
            sub("ap", "SOFAMAC", credit=5_200_000, date="2024-01-05"),
            sub("ap", "SOFAMAC", debit=3_700_000, date="2024-02-15"),
            sub("ap", "TOTAL", debit=300_000, date="2024-03-10"),
        ]
        data = self.files(subledgers=ledger)
        (line,) = self.lines(data, "ap_subledger")
        self.assertEqual((line["value_a"], line["value_b"]), (2_200_000, 2_200_000))
        self.assertIn("TB opening + movements", line["label"])
        found, _skipped = self.found(data)
        self.assertEqual(found, {})
        # With the opening balance carried forward the lines are balances.
        ledger.append(
            sub("ap", "SOFAMAC", credit=1_000_000, date="2024-01-01", line_type="opening")
        )
        (line,) = self.lines(data, "ap_subledger")
        self.assertEqual(
            (line["value_a"], line["label"]), (2_200_000, "Suppliers 40 (408 left out)")
        )
        found, _skipped = self.found(data)
        self.assertEqual(set(found), {"A-X5"})

    def test_subledger_by_account(self):
        """With accounts in the file each collective account is compared."""
        tb = [*PARTNER_TB, tb_line("409100", cd=300_000)]
        ledger = [
            sub("ap", "SOFAMAC", credit=2_200_000, account="401100"),
            sub("ap", "TOTAL", debit=300_000, account="409100"),
        ]
        data = self.files(tb=tb, subledgers=ledger)
        self.assertEqual(
            [(ln["key"], ln["value_a"], ln["value_b"]) for ln in self.lines(data, "ap_subledger")],
            [("ap-401", 2_200_000, 2_200_000), ("ap-409", -300_000, -300_000)],
        )
        found, _skipped = self.found(data)
        self.assertEqual(found, {}, "an advance booked in 409 is on the right side")

    def test_customers(self):
        ledger = [sub("ar", "ALPHA", debit=10_500_000), sub("ar", "GAMMA", credit=500_000)]
        data = self.files(subledgers=ledger)
        (line,) = self.lines(data, "ar_subledger")
        self.assertEqual(line["label"], "Customers 41 (418 left out)")
        self.assertEqual((line["value_a"], line["value_b"]), (10_000_000, 10_000_000))
        found, _skipped = self.found(data)
        self.assertIn("1 customer(s) with a credit balance", found["A-X5"][0]["evidence"])
        # The aged balance of the same side takes over the per-partner check.
        data.aging[2024] = [aged("ar", "ALPHA", 10_500_000), aged("ar", "GAMMA", -500_000)]
        found, _skipped = self.found(data)
        self.assertEqual(set(found), {"A-X6"})
        self.assertEqual(found["A-X6"][0]["base"], 500_000)

    def test_aging(self):
        aging = [
            aged("ap", "SOFAMAC", 1_500_000, over_90=1_000_000),
            aged("ap", "CIMENCAM", 700_000),
            aged("ar", "ALPHA", 10_000_000),
        ]
        data = self.files(aging=aging)
        self.assertEqual(self.diffs(data, "ap_aging"), {})
        self.assertEqual(self.diffs(data, "ar_aging"), {})
        found, _skipped = self.found(data)
        self.assertEqual(set(found), {"G-X5"})
        (old,) = found["G-X5"]
        self.assertEqual(
            (old["base"], old["account_code"], old["severity"]), (1_000_000, "40", "low")
        )
        self.assertIn("overdue by more than 90 days", old["evidence"])
        self.assertIn("45% of the aged balance", old["evidence"])
        # Receivables missing from the aged balance.
        aging[2]["balance"] = 9_000_000
        self.assertEqual(self.diffs(data, "ar_aging"), {"ar-41": -1_000_000})
        found, _skipped = self.found(data)
        self.assertEqual(found["G-X2"][0]["base"], 1_000_000)

    def test_old_items_by_date(self):
        """No bucket in the file: items due more than 360 days before closing."""
        aging = [
            aged("ar", "ALPHA", 900_000, due_date="2023-02-10"),
            aged("ar", "BETA", 400_000, due_date="2024-12-31"),
        ]
        found, _skipped = self.found(self.files(aging=aging))
        (old,) = found["G-X5"]
        self.assertEqual(old["base"], 900_000)
        self.assertIn("more than 360 days before closing", old["evidence"])
        self.assertIn("recovery steps", old["evidence"])

    def test_bank_statement(self):
        data = self.files(gl=BANK_GL, bank=list(STATEMENT))
        self.assertEqual(
            [ln["key"] for ln in self.lines(data, "bank_statement")],
            ["521-2024-01-in", "521-2024-02-out", "521-2024-closing", "521-2024-continuity"],
        )
        self.assertEqual(self.diffs(data, "bank_statement"), {})
        found, skipped = self.found(data)
        self.assertEqual(found, {})
        self.assertNotIn("G-X3", skipped)
        # A receipt on the statement that is not in the books.
        data.bank[2024] = [
            *STATEMENT[:3],
            stmt("2024-03-03", credit=1_000_000),
            stmt("2024-12-31", balance=6_500_000, line_type="closing"),
        ]
        self.assertEqual(
            self.diffs(data, "bank_statement"),
            {"521-2024-03-in": 1_000_000, "521-2024-closing": 1_000_000},
        )
        found, _skipped = self.found(data)
        (receipts,) = found["G-X3"]
        self.assertEqual((receipts["base"], receipts["account_code"]), (1_000_000, "521"))
        self.assertIn(f"03/2024: {core.fmt(1_000_000)}", receipts["evidence"])
        self.assertEqual(receipts["severity"], "high")

    def test_bank_statement_gaps(self):
        """Statements that do not add up: a page or a month is missing."""
        rows = [*STATEMENT[:3], stmt("2024-12-31", balance=6_000_000, line_type="closing")]
        data = self.files(gl=BANK_GL, bank=rows)
        self.assertEqual(
            self.diffs(data, "bank_statement"),
            {"521-2024-closing": 500_000, "521-2024-continuity": 500_000},
        )
        # Books ahead of the statements are a timing matter, not a finding.
        found, _skipped = self.found(data)
        self.assertEqual(found, {})
        # Without a closing row the balance is the opening plus the movements.
        position = reconciliations.bank_position(STATEMENT[:3], 2024)
        self.assertEqual((position["closing"], position["expected"]), (5_500_000, None))

    def test_bank_statement_accounts(self):
        """Statements are compared with their own ledger account, or with all
        the bank accounts together when one has no ledger account."""
        tb = [*PARTNER_TB, tb_line("522000", cd=400_000)]
        other = [
            stmt("2024-06-01", balance=0, line_type="opening", account="522"),
            stmt("2024-06-02", credit=400_000, account="522"),
        ]
        data = self.files(tb=tb, bank=[*STATEMENT, *other])
        closing = {
            ln["key"]: (ln["value_a"], ln["value_b"])
            for ln in self.lines(data, "bank_statement")
            if ln["key"].endswith("closing")
        }
        self.assertEqual(
            closing,
            {"521-2024-closing": (5_500_000, 5_500_000), "522-2024-closing": (400_000, 400_000)},
        )
        mixed = [*STATEMENT, stmt("2024-06-02", account="")]
        self.assertEqual(set(reconciliations.bank_groups(mixed)), {"52"})

    def test_inventory_listing(self):
        tb = [
            tb_line("311000", cd=700_000),
            tb_line("321000", cd=300_000),
            tb_line("391000", cc=50_000),
        ]
        listing = [item("Ciment", 600_000), item("Fer", 400_000)]
        data = self.files(tb=tb, inventory=listing)
        self.assertEqual(
            self.lines(data, "inventory_listing"),
            [
                {
                    "key": "stock-3",
                    "label": "Stocks 3 (39 left out)",
                    "value_a": 1_000_000,
                    "value_b": 1_000_000,
                }
            ],
        )
        found, skipped = self.found(data)
        self.assertEqual(found, {})
        self.assertNotIn("G-X4", skipped)
        # More stock counted than booked: closing stock and profit understated.
        listing.append(item("Lubrifiants", 200_000))
        found, _skipped = self.found(data)
        (gap,) = found["G-X4"]
        self.assertEqual(gap["base"], 200_000)
        self.assertEqual(gap["impact"], round(200_000 * rates.get_rates(2024)["is_rate"]))
        self.assertIn("understated", gap["evidence"])
        # Less stock counted than booked: a shortage, no estimated tax.
        data.inventory[2024] = [item("Ciment", 600_000)]
        found, _skipped = self.found(data)
        (gap,) = found["G-X4"]
        self.assertEqual((gap["base"], gap["impact"]), (400_000, 0))
        self.assertIn("shortage", gap["evidence"])

    def test_inventory_listing_by_account(self):
        tb = [tb_line("311000", cd=700_000), tb_line("321000", cd=300_000)]
        listing = [item("Marchandises", 650_000, account="311000"), item("Fer", 300_000)]
        data = self.files(tb=tb, inventory=listing)
        lines = self.lines(data, "inventory_listing")
        self.assertEqual(
            [(ln["key"], ln["value_a"], ln["value_b"]) for ln in lines],
            [("stock-3", 300_000, 300_000), ("stock-31", 650_000, 700_000)],
        )
