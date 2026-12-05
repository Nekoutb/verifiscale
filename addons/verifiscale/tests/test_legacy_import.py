import base64
import copy
import hashlib
import io
import json
import zipfile

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import VeriFiscaleCase

ORG, ORG_OTHER = "org-1", "org-2"
BRIGADE = "brg-1"
U_AUDITOR, U_NEW, U_GONE = "usr-1", "usr-2", "usr-3"
T_OK, T_BAD, T_OTHER = "tax-1", "tax-2", "tax-3"
C_OK, C_BAD, C_OTHER = "case-1", "case-2", "case-3"
D_TB_OLD, D_TB, D_GL, D_GL_ERR, D_DOC, D_BANK = (f"ds-{i}" for i in range(1, 7))
TB_FILE = b"compte;libelle;debit;credit\n7011;Ventes;0;100000000\n"
GL_FILE = b"date;journal;piece;compte;libelle;debit;credit\n"
DOC_FILE = b"%PDF-1.4 bail commercial"


def _tb(dataset, code, name, debit=0, credit=0):
    return {
        "dataset_id": dataset,
        "account_code": code,
        "account_name": name,
        "opening_debit": "0",
        "opening_credit": "0",
        "period_debit": str(debit),
        "period_credit": str(credit),
        "closing_debit": str(debit),
        "closing_credit": str(credit),
    }


def _gl(piece, number, code, label, debit=0, credit=0, day="2024-03-15", journal="BQ"):
    return {
        "dataset_id": D_GL,
        "entry_date": day,
        "journal_code": journal,
        "piece_number": piece,
        "line_number": number,
        "account_code": code,
        "account_name": label,
        "libelle": label,
        "debit": str(debit),
        "credit": str(credit),
        "lettrage": None,
    }


def _dataset(legacy_id, kind, filename, status="PARSED", year=2024, **extra):
    return {
        "id": legacy_id,
        "audit_case_id": C_OK,
        "kind": kind,
        "status": status,
        "period_year": year,
        "original_filename": filename,
        "storage_key": None,
        "content_hash": None,
        "uploaded_at": f"2026-01-0{legacy_id[-1]}T10:00:00",
        **extra,
    }


def legacy_tables():
    """A small but complete data set, as ``scripts/legacy_export.py`` writes it."""
    return {
        "organizations": [{"id": ORG, "name": "DGI Test"}, {"id": ORG_OTHER, "name": "Other Org"}],
        "brigades": [{"id": BRIGADE, "name": "DGE", "code": "DGE"}],
        "users": [
            {
                "id": U_AUDITOR,
                "organization_id": ORG,
                "email": "B.Etoundi@dgi.example",
                "full_name": "Bertrand Etoundi",
                "role": "AUDITEUR",
                "brigade_id": BRIGADE,
                "is_active": True,
                "is_superadmin": False,
            },
            {
                "id": U_NEW,
                "organization_id": ORG,
                "email": "new.colleague@dgi.example",
                "full_name": "Sandrine Ngono",
                "role": "SUPERVISEUR",
                "brigade_id": None,
                "is_active": True,
                "is_superadmin": False,
            },
            {
                "id": U_GONE,
                "organization_id": ORG,
                "email": "gone@dgi.example",
                "full_name": "Ancien Agent",
                "role": "AUDITEUR",
                "brigade_id": None,
                "is_active": False,
                "is_superadmin": False,
            },
        ],
        "taxpayers": [
            {
                "id": T_OK,
                "organization_id": ORG,
                "niu": "m021712345678p",
                "raison_sociale": "SCNS SA",
                "regime": "REEL",
                "sector": "Agro-industrie",
                "sector_code": None,
                "rccm": "RC/DLA/2017/B/123",
                "capital_social": "50000000.00",
                "contact_phone": "+237 600 000 000",
                "contact_email": "daf@scns.example",
                "address": "Bonanjo, Douala",
                "tax_center": "DGE",
                "legal_form": "SA",
            },
            {
                "id": T_BAD,
                "organization_id": ORG,
                "niu": "BAD-NIU",
                "raison_sociale": "ETS SANS NIU",
                "regime": "INCONNU",
            },
            {
                "id": T_OTHER,
                "organization_id": ORG_OTHER,
                "niu": "P081498765432K",
                "raison_sociale": "CLIENT DU CABINET",
                "regime": "SIMPLIFIE",
            },
        ],
        "audit_cases": [
            {
                "id": C_OK,
                "organization_id": ORG,
                "reference": "2026-DGE-001",
                "taxpayer_id": T_OK,
                "audit_type": "VGC",
                "status": "EN_COURS",
                "risk_level": "ELEVE",
                "fiscal_year": 2024,
                "starting_year": 2023,
                "number_of_years": 2,
                "brigade_id": BRIGADE,
                "assignee_id": U_AUDITOR,
                "avis_verification_date": "2026-01-10",
                "debut_intervention_date": "2026-02-01",
                "period_start": "2023-01-01",
                "period_end": "2024-12-31",
            },
            {
                "id": C_BAD,
                "organization_id": ORG,
                "reference": "2026-DGE-002",
                "taxpayer_id": T_BAD,
                "audit_type": "CP",
                "status": "PLANIFICATION",
                "fiscal_year": 2024,
            },
            {
                "id": C_OTHER,
                "organization_id": ORG_OTHER,
                "reference": "CAB-2025-001",
                "taxpayer_id": T_OTHER,
                "audit_type": "CT",
                "status": "CLOS",
                "fiscal_year": 2024,
            },
        ],
        "datasets": [
            _dataset(D_TB_OLD, "TRIAL_BALANCE", "tb_v1.csv"),
            _dataset(
                D_TB,
                "TRIAL_BALANCE",
                "tb_v2.csv",
                storage_key="orgs/1/tb_v2.csv",
                content_hash=hashlib.sha256(TB_FILE).hexdigest(),
            ),
            _dataset(D_GL, "GENERAL_LEDGER", "gl_2024.csv", storage_key="orgs/1/gl_2024.csv"),
            _dataset(
                D_GL_ERR,
                "GENERAL_LEDGER",
                "gl_2023.csv",
                status="PARSE_ERROR",
                year=2023,
                parse_error="bad header",
            ),
            _dataset(D_DOC, "CONTRACT", "bail.pdf", status="UPLOADED", storage_key="orgs/1/b.pdf"),
            _dataset(D_BANK, "BANK_STATEMENT", "releve.csv", bank_account_code="5211"),
        ],
        "trial_balance_lines": [
            _tb(D_TB_OLD, "7011", "Ventes", credit=1),
            _tb(D_TB, "4111", "Clients", debit=87000000),
            _tb(D_TB, "5711", "Caisse", debit=10000000),
            _tb(D_TB, "6582", "Dons", debit=3000000),
            _tb(D_TB, "7011", "Ventes", credit=100000000),
        ],
        "gl_lines": [
            _gl("D001", 1, "6582", "Don Fondation Espoir", debit=2000000),
            _gl("D001", 2, "5211", "Don Fondation Espoir", credit=2000000),
            _gl("D002", 1, "6582", "Don Association Inconnue", debit=1000000),
            _gl("D002", 2, "5211", "Don Association Inconnue", credit=1000000),
            _gl("CA01", 1, "6222", "Loyer entrepôt", debit=500000, journal="CA"),
            _gl("CA01", 2, "5711", "Loyer entrepôt", credit=500000, journal="CA"),
        ],
        "monthly_returns": [
            {
                "id": "ret-1",
                "audit_case_id": C_OK,
                "tax_type": "TVA",
                "period_year": 2024,
                "period_month": 1,
                "period_quarter": None,
                "status": "PAID",
                "base_amount": "10000000",
                "declared_amount": "1925000",
                "credit_reporte": "0",
                "filing_date": "2024-02-14",
            },
            {
                "id": "ret-2",
                "audit_case_id": C_OK,
                "tax_type": "TVA",
                "period_year": 2024,
                "period_month": 2,
                "period_quarter": None,
                "status": "PENDING",
            },
            {
                "id": "ret-3",
                "audit_case_id": C_OK,
                "tax_type": "ACOMPTE_IS",
                "period_year": 2024,
                "period_month": None,
                "period_quarter": 2,
                "status": "FILED",
                "declared_amount": "500000",
                "filing_date": "2024-07-10",
            },
        ],
        "payment_proofs": [
            {
                "id": "proof-1",
                "monthly_return_id": "ret-1",
                "payment_date": "2024-02-14",
                "amount_paid": "1925000",
                "reference": "QUIT-001",
                "method": "VIREMENT",
            }
        ],
        "invoices": [
            {
                "id": "inv-1",
                "audit_case_id": C_OK,
                "status": "PARSED",
                "supplier_name": "FOURNISSEUR SARL",
                "supplier_niu": "M011200000001A",
                "invoice_number": "F-001",
                "invoice_date": "2024-03-05",
                "base_ht_xaf": "1000000",
                "tva_xaf": "192500",
                "ttc_xaf": "1192500",
                "currency": "XAF",
            },
            {"id": "inv-2", "audit_case_id": C_OK, "status": "OCR_ERROR"},
        ],
        "registre_organismes_agrees": [
            {"id": "don-1", "nom": "Fondation Legacy", "statut": "AGREE", "agrement_num": "A-1"}
        ],
        "registre_assureurs_agrees": [
            {"id": "ins-1", "nom": "Assureur Legacy", "statut": "AGREE", "agrement_asac": "AS-1"}
        ],
        "donation_evidence": [
            {
                "id": "ev-1",
                "audit_case_id": C_OK,
                "piece_number": "D001",
                "line_number": 1,
                "verdict": "ELIGIBLE",
                "verdict_source": "MANUAL_OVERRIDE",
                "verdict_reason": "Convention signée vue",
                "verdict_by": U_AUDITOR,
                "verdict_at": "2026-03-01T09:00:00",
            },
            {
                "id": "ev-2",
                "audit_case_id": C_OK,
                "piece_number": "D999",
                "line_number": 1,
                "verdict": "NON_ELIGIBLE",
                "verdict_source": "MANUAL_OVERRIDE",
                "verdict_reason": "Pièce absente",
                "verdict_by": U_AUDITOR,
            },
        ],
        "cash_payment_assessment": [
            {
                "id": "cash-1",
                "audit_case_id": C_OK,
                "piece_number": "CA01",
                "line_number": 1,
                "decision_source": "MANUAL",
                "current_year_decision": "NO",
                "decision_reason": "Charge de 2023",
                "excluded": False,
                "updated_by": U_AUDITOR,
            }
        ],
    }


def build_archive(tables, files=None):
    """The zip of ``scripts/legacy_export.py``: one JSON row per line, files apart."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        index = {}
        for number, (key, content) in enumerate((files or {}).items()):
            member = f"files/{number:06d}_{key.rsplit('/', 1)[-1]}"
            archive.writestr(member, content)
            index[key] = {
                "member": member,
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        for name, rows in tables.items():
            body = ",\n".join(json.dumps(row) for row in rows)
            archive.writestr(f"tables/{name}.json", f"[\n{body}\n]\n")
        archive.writestr("files.json", json.dumps({"files": index, "missing": []}))
        manifest = {
            "format": "verifiscale-legacy-export",
            "version": 1,
            "exported_at": "2026-12-01T08:00:00+00:00",
            "database": "verifiscale",
            "alembic_version": "0024_multitenant_uniques",
            "tables": {
                **{name: len(rows) for name, rows in tables.items()},
                "control_runs": 3,
                "control_findings": 41,
                "audit_logs": 7,
            },
            "files": {"included": len(index), "missing": 0, "too_large": 0},
            "notes": [],
        }
        archive.writestr("manifest.json", json.dumps(manifest))
    return base64.b64encode(buffer.getvalue())


@tagged("post_install", "-at_install", "verifiscale")
class TestLegacyImport(VeriFiscaleCase):
    """Migration of the legacy app's data, run as a VeriFiscale administrator."""

    FILES = {"orgs/1/tb_v2.csv": TB_FILE, "orgs/1/gl_2024.csv": GL_FILE, "orgs/1/b.pdf": DOC_FILE}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.auditor_a.email = "b.etoundi@dgi.example"

    def _run(self, tables=None, user=None, only_first=True, files=None, **options):
        """Upload, read and import the archive; returns the wizard."""
        Wizard = self.env["verifiscale.legacy.import.wizard"].with_user(user or self.admin_a)
        wizard = Wizard.create(
            {
                "archive": build_archive(
                    tables or legacy_tables(), self.FILES if files is None else files
                ),
                "archive_name": "legacy.zip",
                **options,
            }
        )
        wizard.action_analyse()
        if only_first:
            wizard.org_ids.filtered(lambda line: line.legacy_ref != ORG).do_import = False
        wizard.action_import()
        return wizard

    def _counts(self, wizard):
        """Result table as {label: (created, updated, skipped)}."""
        counts = {}
        for line in wizard.result_text.split("\n\n")[0].splitlines()[1:]:
            label, created, updated, skipped = line.rsplit(None, 3)
            counts[label] = (int(created), int(updated), int(skipped))
        return counts

    def _case(self, reference="2026-DGE-001"):
        return self.env["verifiscale.audit.case"].search([("name", "=", reference)])

    def test_only_admin_imports(self):
        Wizard = self.env["verifiscale.legacy.import.wizard"]
        for user in (self.auditor_a, self.chief_a):
            with self.assertRaises(AccessError):
                Wizard.with_user(user).create({"archive": build_archive(legacy_tables())})

    def test_rejects_other_files(self):
        Wizard = self.env["verifiscale.legacy.import.wizard"].with_user(self.admin_a)
        with self.assertRaises(UserError):
            Wizard.create({"archive": base64.b64encode(b"not a zip")}).action_analyse()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"format": "something-else"}))
        with self.assertRaises(UserError):
            Wizard.create({"archive": base64.b64encode(buffer.getvalue())}).action_analyse()

    def test_analyse_lists_organisations(self):
        Wizard = self.env["verifiscale.legacy.import.wizard"].with_user(self.admin_a)
        wizard = Wizard.create({"archive": build_archive(legacy_tables())})
        wizard.action_analyse()
        self.assertEqual(wizard.step, "mapping")
        self.assertEqual(wizard.org_ids.mapped("name"), ["DGI Test", "Other Org"])
        first = wizard.org_ids[0]
        self.assertEqual((first.taxpayer_count, first.case_count, first.user_count), (2, 2, 3))
        self.assertEqual(wizard.org_ids.company_id, self.company_a)
        self.assertFalse(self._case(), "nothing is imported before the mapping is confirmed")

    def test_wizard_form(self):
        """The three steps through the form view, as the administrator sees them."""
        Wizard = self.env["verifiscale.legacy.import.wizard"].with_user(self.admin_a)
        with Form(Wizard) as form:
            form.archive = build_archive(legacy_tables(), self.FILES)
        wizard = form.record
        wizard.action_analyse()
        with Form(wizard) as form:
            self.assertIn("3 audit cases", form.info)
            with form.org_ids.edit(1) as line:
                line.do_import = False
            form.create_users = False
        wizard.action_import()
        self.assertEqual(wizard.step, "done")
        self.assertIn("Not mapped", wizard.result)
        self.assertTrue(self._case())
        self.assertFalse(self._case("CAB-2025-001"))

    def test_import_taxpayers_cases_and_brigade(self):
        wizard = self._run()
        self.assertEqual(wizard.step, "done")
        taxpayer = self.env["verifiscale.taxpayer"].search([("legacy_ref", "=", T_OK)])
        self.assertEqual(taxpayer.company_id, self.company_a)
        self.assertEqual(taxpayer.niu, "M021712345678P")
        self.assertEqual((taxpayer.name, taxpayer.regime), ("SCNS SA", "reel"))
        self.assertEqual(taxpayer.capital, 50000000)
        self.assertEqual(taxpayer.street, "Bonanjo, Douala")
        case = self._case()
        self.assertEqual(case.legacy_ref, C_OK)
        self.assertEqual(case.taxpayer_id, taxpayer)
        self.assertEqual(
            (case.state, case.case_type, case.risk_level), ("fieldwork", "vgc", "high")
        )
        self.assertEqual((case.year_from, case.year_to), (2023, 2024))
        self.assertEqual(str(case.date_notice), "2026-01-10")
        self.assertEqual(str(case.date_fieldwork_start), "2026-02-01")
        self.assertEqual(case.auditor_ids, self.auditor_a, "auditor matched by email")
        brigade = case.brigade_id
        self.assertEqual((brigade.name, brigade.company_id), ("DGE", self.company_a))
        self.assertIn(self.auditor_a, brigade.member_ids)
        # What cannot be mapped is listed, never imported half-way.
        self.assertFalse(self.env["verifiscale.taxpayer"].search([("legacy_ref", "=", T_BAD)]))
        self.assertFalse(self._case("2026-DGE-002"))
        self.assertIn("BAD-NIU", wizard.result_text)
        self.assertIn("2026-DGE-002: its taxpayer was not imported", wizard.result_text)
        self.assertIn("3 control runs and 41 findings", wizard.result_text)
        # The organisation left out is not imported.
        self.assertFalse(self._case("CAB-2025-001"))
        self.assertIn("Other Org", wizard.result_text)
        log = self.env["verifiscale.audit.log"].search(
            [("event", "=", "import"), ("res_model", "=", "verifiscale.legacy.import.org")]
        )
        self.assertEqual(len(log), 1)
        self.assertEqual((log.user_id, log.company_id), (self.admin_a, self.company_a))

    def test_import_datasets_and_lines(self):
        self._run()
        case = self._case()
        datasets = {ds.legacy_ref: ds for ds in case.dataset_ids}
        self.assertEqual(len(datasets), 6)
        tb = datasets[D_TB]
        self.assertEqual(
            (tb.kind, tb.state, tb.fiscal_year, tb.line_count), ("tb", "done", 2024, 4)
        )
        self.assertTrue(tb.balanced)
        self.assertEqual(base64.b64decode(tb.file), TB_FILE)
        sales = tb.tb_line_ids.filtered(lambda line: line.account_code == "7011")
        self.assertEqual(sales.closing_credit, 100000000)
        self.assertEqual(datasets[D_TB_OLD].state, "replaced")
        self.assertFalse(datasets[D_TB_OLD].tb_line_ids)
        gl = datasets[D_GL]
        self.assertEqual((gl.kind, gl.state, gl.line_count), ("gl", "done", 6))
        donation = gl.gl_line_ids.filtered(lambda line: line.entry_ref == "D001" and line.debit)
        self.assertEqual((donation.account_code, donation.debit), ("6582", 2000000))
        self.assertEqual(str(donation.date), "2024-03-15")
        failed = datasets[D_GL_ERR]
        self.assertEqual((failed.state, failed.error_message), ("failed", "bad header"))
        document = datasets[D_DOC]
        self.assertEqual((document.kind, document.state), ("contract", "done"))
        self.assertEqual(base64.b64decode(document.file), DOC_FILE)
        bank = datasets[D_BANK]
        self.assertEqual(
            (bank.kind, bank.state, bank.account_code), ("bank_statement", "failed", "5211")
        )

    def test_import_returns_proofs_invoices_registries(self):
        wizard = self._run()
        case = self._case()
        returns = {ret.legacy_ref: ret for ret in case.tax_return_ids}
        self.assertEqual(set(returns), {"ret-1", "ret-3"}, "the empty period is not imported")
        vat = returns["ret-1"]
        self.assertEqual((vat.tax_type, str(vat.period)), ("tva", "2024-01-01"))
        self.assertEqual((vat.base, vat.tax_due), (10000000, 1925000))
        self.assertEqual(str(vat.date_filed), "2024-02-14")
        instalment = returns["ret-3"]
        self.assertEqual(
            (instalment.tax_type, str(instalment.period)), ("is_instalment", "2024-06-01")
        )
        proof = case.payment_proof_ids
        self.assertEqual(
            (proof.return_id, proof.amount, proof.reference), (vat, 1925000, "QUIT-001")
        )
        self.assertEqual(vat.tax_paid, 1925000)
        invoice = case.supplier_invoice_ids
        self.assertEqual(len(invoice), 1, "the invoice the legacy app could not read is left out")
        self.assertEqual(
            (invoice.supplier_name, invoice.amount_total), ("FOURNISSEUR SARL", 1192500)
        )
        donee = self.env["verifiscale.donee"].search([("name", "=", "Fondation Legacy")])
        self.assertTrue(donee.approved)
        self.assertEqual(donee.approval_ref, "A-1")
        self.assertTrue(self.env["verifiscale.insurer"].search([("name", "=", "Assureur Legacy")]))
        counts = self._counts(wizard)
        self.assertEqual(counts["Tax returns"], (2, 0, 1))
        self.assertEqual(counts["Supplier invoices"], (1, 0, 1))

    def test_auditor_verdicts_survive(self):
        wizard = self._run()
        case = self._case()
        Line = self.env["verifiscale.is.analysis.line"]
        donations = Line.search([("case_id", "=", case.id), ("kind", "=", "donations")])
        self.assertEqual(len(donations), 2)
        kept = donations.filtered(lambda line: line.amount == 2000000)
        self.assertEqual(kept.computed_verdict, "add_back")
        self.assertTrue(kept.override)
        self.assertEqual((kept.final_verdict, kept.final_add_back), ("ok", 0))
        self.assertTrue(kept.override_reason.startswith("[Legacy] Convention signée vue"))
        self.assertIn("b.etoundi@dgi.example", kept.override_reason.lower())
        self.assertEqual(kept.overridden_by, self.auditor_a)
        other = donations - kept
        self.assertFalse(other.override)
        self.assertEqual((other.final_verdict, other.final_add_back), ("add_back", 1000000))
        cash = Line.search([("case_id", "=", case.id), ("kind", "=", "cash_payments")])
        self.assertEqual((cash.computed_verdict, cash.final_verdict), ("add_back", "ok"))
        self.assertIn("Charge de 2023", cash.override_reason)
        # A verdict on an entry that is not in the ledger is listed with its reason.
        self.assertIn("entry D999 line 1", wizard.result_text)
        self.assertIn("Pièce absente", wizard.result_text)
        # The overrides survive a recompute, and a new import.
        case.is_analysis_ids.with_user(self.admin_a).action_recompute()
        self.assertEqual((kept.override, kept.final_verdict), (True, "ok"))
        again = self._run()
        self.assertEqual((kept.override, kept.final_verdict), (True, "ok"))
        self.assertEqual(self._counts(again)["IS verdicts (donations)"], (0, 0, 1))

    def test_odoo_override_is_kept(self):
        """A verdict changed in Odoo after the migration wins over the archive."""
        self._run()
        line = self.env["verifiscale.is.analysis.line"].search(
            [("case_id", "=", self._case().id), ("kind", "=", "donations"), ("override", "=", True)]
        )
        line.with_user(self.admin_a).write(
            {"override_verdict": "add_back", "override_add_back": 500000, "override_reason": "Vu"}
        )
        wizard = self._run()
        self.assertEqual((line.final_verdict, line.final_add_back), ("add_back", 500000))
        self.assertIn("already overridden in Odoo", wizard.result_text)

    def test_second_run_creates_nothing(self):
        models = (
            "verifiscale.taxpayer",
            "verifiscale.audit.case",
            "verifiscale.brigade",
            "verifiscale.dataset",
            "verifiscale.tb.line",
            "verifiscale.gl.line",
            "verifiscale.tax.return",
            "verifiscale.payment.proof",
            "verifiscale.supplier.invoice",
            "verifiscale.donee",
            "verifiscale.insurer",
            "verifiscale.is.analysis.line",
        )
        self._run()
        before = {model: self.env[model].search_count([]) for model in models}
        wizard = self._run()
        self.assertEqual({model: self.env[model].search_count([]) for model in models}, before)
        for label, (created, updated, _skipped) in self._counts(wizard).items():
            self.assertEqual((created, updated), (0, 0), label)

    def test_second_run_updates_or_skips(self):
        self._run()
        tables = legacy_tables()
        tables["taxpayers"][0]["raison_sociale"] = "SCNS SA (new name)"
        tables["audit_cases"][0]["status"] = "CONTRADICTOIRE"
        tables["monthly_returns"][0]["declared_amount"] = "2000000"
        taxpayer = self.env["verifiscale.taxpayer"].search([("legacy_ref", "=", T_OK)])
        vat = self.env["verifiscale.tax.return"].search([("legacy_ref", "=", "ret-1")])
        self._run(copy.deepcopy(tables), update_existing=False)
        self.assertEqual(
            (taxpayer.name, self._case().state, vat.tax_due), ("SCNS SA", "fieldwork", 1925000)
        )
        wizard = self._run(tables)
        self.assertEqual(taxpayer.name, "SCNS SA (new name)")
        self.assertEqual(self._case().state, "contradictory")
        self.assertEqual(vat.tax_due, 2000000)
        counts = self._counts(wizard)
        self.assertEqual(counts["Taxpayers"], (0, 1, 1))
        self.assertEqual(counts["Tax returns"], (0, 1, 2))

    def test_unmatched_users_are_listed_not_created(self):
        wizard = self._run()
        Users = self.env["res.users"].with_context(active_test=False)
        self.assertFalse(
            Users.search([("login", "in", ("new.colleague@dgi.example", "gone@dgi.example"))])
        )
        self.assertIn("Sandrine Ngono <new.colleague@dgi.example>", wizard.result_text)
        self.assertIn("Ancien Agent <gone@dgi.example>", wizard.result_text)
        self.assertEqual(self._counts(wizard)["Users"], (0, 0, 1))

    def test_unmatched_users_invited_on_request(self):
        wizard = self._run(create_users=True)
        Users = self.env["res.users"].with_context(active_test=False)
        user = Users.search([("login", "=", "new.colleague@dgi.example")])
        self.assertEqual(user.company_ids, self.company_a)
        self.assertTrue(user.has_group("verifiscale.group_verifiscale_supervisor"))
        self.assertFalse(user.has_group("verifiscale.group_verifiscale_admin"))
        self.assertFalse(user.has_group("base.group_system"))
        self.env.cr.execute("SELECT password FROM res_users WHERE id = %s", [user.id])
        self.assertFalse(self.env.cr.fetchone()[0], "no password is set")
        self.assertFalse(Users.search([("login", "=", "gone@dgi.example")]), "inactive: never")
        self.assertEqual(self._counts(wizard)["Users"], (1, 0, 1))
        self.assertTrue(
            self.env["verifiscale.audit.log"].search(
                [("event", "=", "invite"), ("res_id", "=", user.id)]
            )
        )

    def test_company_isolation(self):
        self._run()
        case = self._case()
        self.assertEqual(case.company_id, self.company_a)
        self.assertEqual(case.dataset_ids.company_id, self.company_a)
        Case = self.env["verifiscale.audit.case"]
        self.assertFalse(Case.with_user(self.auditor_b).search([("legacy_ref", "!=", False)]))
        self.assertFalse(
            self.env["verifiscale.gl.line"]
            .with_user(self.auditor_b)
            .search([("case_id", "=", case.id)])
        )
        # An administrator of company A cannot import into company B.
        Wizard = self.env["verifiscale.legacy.import.wizard"].with_user(self.admin_a)
        wizard = Wizard.create({"archive": build_archive(legacy_tables())})
        wizard.action_analyse()
        wizard.org_ids.sudo().company_id = self.company_b
        with self.assertRaises(AccessError):
            wizard.action_import()

    def test_two_organisations_two_companies(self):
        self.admin_a.sudo().company_ids = [(4, self.company_b.id)]
        Wizard = self.env["verifiscale.legacy.import.wizard"].with_user(self.admin_a)
        wizard = Wizard.create({"archive": build_archive(legacy_tables(), self.FILES)})
        wizard.action_analyse()
        wizard.org_ids.filtered(
            lambda line: line.legacy_ref == ORG_OTHER
        ).company_id = self.company_b
        wizard.action_import()
        other = self._case("CAB-2025-001")
        self.assertEqual(
            (other.company_id, other.state, other.case_type), (self.company_b, "closed", "ct")
        )
        self.assertEqual(other.taxpayer_id.company_id, self.company_b)
        self.assertEqual(self._case().company_id, self.company_a)
        logs = self.env["verifiscale.audit.log"].search(
            [("event", "=", "import"), ("res_model", "=", "verifiscale.legacy.import.org")]
        )
        self.assertEqual(logs.company_id, self.company_a | self.company_b)

    def test_archive_without_files(self):
        wizard = self._run(files={})
        dataset = self.env["verifiscale.dataset"].search([("legacy_ref", "=", D_TB)])
        self.assertEqual((dataset.state, dataset.line_count), ("done", 4))
        self.assertFalse(dataset.file)
        self.assertIn("holds no uploaded file", wizard.result_text)
