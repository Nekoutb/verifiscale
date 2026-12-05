"""Import the data of the legacy VerifiScale app (FastAPI + PostgreSQL).

Input: the archive written by ``scripts/legacy_export.py`` (zip: one JSON file
per table of the old database, plus the uploaded files). The import can be run
again: every imported record keeps the old identifier in ``legacy_ref`` and is
updated or skipped on the next run. See docs/DEPLOYMENT.md.
"""

import base64
import datetime
import hashlib
import io
import json
import logging
import os
import zipfile
from collections import defaultdict

from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import email_normalize

from ..engine.is_analyses import normalise_name
from ..models.verifiscale_audit_case import CASE_TYPES, LPF_DATES
from ..models.verifiscale_dataset import DATASET_KINDS, LINE_KINDS
from ..models.verifiscale_taxpayer import NIU_PATTERN
from ..services import import_readers

_logger = logging.getLogger(__name__)

ARCHIVE_FORMAT = "verifiscale-legacy-export"
ARCHIVE_VERSION = 1
# Overrides written by this import start with this mark: a later run may
# refresh them, and never touches an override made in Odoo.
LEGACY_MARK = "[Legacy] "

STATE_MAP = {
    "PLANIFICATION": "planning",
    "EN_COURS": "fieldwork",
    "CONTRADICTOIRE": "contradictory",
    "RAPPORT": "report",
    "NOTIFIE": "notified",
    "CLOS": "closed",
}
RISK_MAP = {"FAIBLE": "low", "MOYEN": "medium", "ELEVE": "high"}
REGIME_MAP = {
    "REEL": "reel",
    "SIMPLIFIE": "simplifie",
    "LIBERATOIRE": "liberatoire",
    "INCONNU": "other",
}
SECTOR_LABELS = {
    "PETROLE_AMONT": "Pétrole amont",
    "MINES": "Mines",
    "FORET_BOIS": "Forêt et bois",
    "BANQUE": "Banque",
    "ASSURANCES": "Assurances",
}
# Old DatasetKind -> Odoo kind. The other keys are the same, lower-cased.
KIND_MAP = {
    "TRIAL_BALANCE": "tb",
    "GENERAL_LEDGER": "gl",
    "FIXED_ASSETS_REGISTER": "fa",
    "ACCOUNTS_PAYABLE_AGING": "ap_aging",
    "ACCOUNTS_RECEIVABLE_AGING": "ar_aging",
}
ROLE_MAP = {
    "AUDITEUR": "auditor",
    "SUPERVISEUR": "supervisor",
    "CHEF_BRIGADE": "brigade_chief",
    "ADMIN": "admin",
}
TAX_TYPE_MAP = {
    "TVA": "tva",
    "IRPP_SALAIRES": "irpp",
    "CNPS": "cnps",
    "TSR": "tsr",
    "PRECOMPTE_LOYERS": "rent_withholding",
    "PRECOMPTE_ACHATS": "withholding",
    "IRCM": "ircm",
    "DROIT_TIMBRE": "stamp",
    "CFC": "cfc",
    "FNE": "fne",
    "RAV": "rav",
    "ACOMPTE_IS": "is_instalment",
    "IS_ANNUEL": "is",
    "PATENTE": "patente",
    "FONCIER": "foncier",
}
VERDICT_MAP = {"ELIGIBLE": "ok", "NON_ELIGIBLE": "add_back", "A_REINSTRUIRE": "review"}
# First-year depreciation rate by qualification (legacy small-equipment analysis).
QUALIFICATION_RATES = {
    "HAND_TOOL": 100.0,
    "IT": 25.0,
    "REPRO": 33.33,
    "FURNITURE": 10.0,
    "EQUIPMENT": 20.0,
    "OTHER": 20.0,
    "EXCLUDED": 100.0,
}
LEGACY_CASE_DATES = {
    "avis_verification_date": "date_notice",
    "debut_intervention_date": "date_fieldwork_start",
    "fin_intervention_date": "date_fieldwork_end",
    "notification_date": "date_reassessment",
    "reponse_contribuable_date": "date_taxpayer_reply",
}
# Small tables, read whole. The line tables are read one row at a time.
TABLES = (
    "users",
    "brigades",
    "taxpayers",
    "audit_cases",
    "datasets",
    "monthly_returns",
    "payment_proofs",
    "invoices",
    "registre_organismes_agrees",
    "registre_assureurs_agrees",
    "beac_rate_cache",
    "donation_evidence",
    "donation_group",
    "donation_group_line",
    "contrats_assurance",
    "charges_fin_case_params",
    "charges_fin_associe",
    "petit_materiel_line",
    "cash_payment_assessment",
    "ledger_line_review",
)
IS_LABELS = {
    "donations": "IS verdicts (donations)",
    "insurance": "IS verdicts (insurance)",
    "shareholder_interest": "IS verdicts (shareholder interest)",
    "small_equipment": "IS verdicts (small equipment)",
    "cash_payments": "IS verdicts (cash payments)",
}
COUNT_LABELS = [
    "Users",
    "Brigades",
    "Taxpayers",
    "Shareholders",
    "Audit cases",
    "Datasets",
    "Trial balance lines",
    "General ledger lines",
    "Fixed-asset lines",
    "Tax returns",
    "Payment proofs",
    "Supplier invoices",
    "Donees",
    "Approved insurers",
    "BEAC rates",
    *IS_LABELS.values(),
    "Case attachments",
]
EXTRAS_NAME = "legacy_data.json"


def _num(value):
    return float(value or 0.0)


def _date(value):
    return fields.Date.to_date(value[:10]) if value else False


def _engine_key(date, journal, entry_ref, account_code, amount):
    """Key of an IS analysis line, as built by ``engine.is_analyses``."""
    return "|".join(str(x) for x in (date or None, journal, entry_ref, account_code, round(amount)))


class LegacyArchive:
    """Read-only access to the export archive. Nothing is extracted to disk."""

    def __init__(self, content):
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile as exc:
            raise ValueError("not a zip file") from exc
        self.names = set(self.zip.namelist())
        if "manifest.json" not in self.names:
            raise ValueError("no manifest.json")
        try:
            self.manifest = json.loads(self.zip.read("manifest.json"))
            index = json.loads(self.zip.read("files.json")) if "files.json" in self.names else {}
        except ValueError as exc:
            raise ValueError("unreadable manifest") from exc
        if not isinstance(self.manifest, dict) or self.manifest.get("format") != ARCHIVE_FORMAT:
            raise ValueError("not a VerifiScale legacy export")
        self.files = index.get("files") or {}

    def rows(self, table):
        """Rows of a table, read one at a time (the export writes one per line)."""
        member = f"tables/{table}.json"
        if member not in self.names:
            return
        with self.zip.open(member) as handle:
            head = handle.readline()
            if head.strip() != b"[":
                yield from json.loads(head + handle.read())
                return
            for raw in handle:
                raw = raw.strip().rstrip(b",")
                if raw and raw != b"]":
                    yield json.loads(raw)

    def table(self, table):
        return list(self.rows(table))

    def count(self, table):
        return (self.manifest.get("tables") or {}).get(table, 0)

    def file(self, key):
        entry = self.files.get(key or "")
        if not entry or entry.get("member") not in self.names:
            return None
        return self.zip.read(entry["member"])


class ImportReport:
    """Counts per model, the items that could not be mapped, and notes."""

    def __init__(self):
        self.counts = {}
        self.issues = []
        self.notes = []

    def count(self, label, what, number=1):
        row = self.counts.setdefault(label, {"created": 0, "updated": 0, "skipped": 0})
        row[what] += number

    def issue(self, text):
        self.issues.append(text)

    def note(self, text):
        self.notes.append(text)

    def rows(self):
        labels = COUNT_LABELS + sorted(set(self.counts) - set(COUNT_LABELS))
        return [(label, self.counts[label]) for label in labels if label in self.counts]

    def as_text(self):
        lines = [f"{'':36}{'created':>9}{'updated':>9}{'skipped':>9}"]
        for label, row in self.rows():
            lines.append(f"{label:36}{row['created']:>9}{row['updated']:>9}{row['skipped']:>9}")
        lines += ["", "Notes:"] + [f"- {note}" for note in self.notes]
        lines += ["", f"Not mapped ({len(self.issues)}):"]
        lines += [f"- {issue}" for issue in self.issues] or ["- nothing"]
        return "\n".join(lines)

    def as_html(self):
        body = Markup()
        for label, row in self.rows():
            body += Markup(
                '<tr><td>%s</td><td class="text-end">%s</td><td class="text-end">%s</td>'
                '<td class="text-end">%s</td></tr>'
            ) % (label, row["created"], row["updated"], row["skipped"])
        html = (
            Markup(
                '<table class="table table-sm"><thead><tr><th>Model</th>'
                '<th class="text-end">Created</th><th class="text-end">Updated</th>'
                '<th class="text-end">Skipped</th></tr></thead><tbody>%s</tbody></table>'
            )
            % body
        )
        html += Markup("<h4>Notes</h4><ul>%s</ul>") % Markup().join(
            Markup("<li>%s</li>") % escape(note) for note in self.notes
        )
        html += Markup("<h4>Not mapped (%s)</h4><ul>%s</ul>") % (
            len(self.issues),
            Markup().join(Markup("<li>%s</li>") % escape(issue) for issue in self.issues)
            or Markup("<li>Nothing: every item was mapped.</li>"),
        )
        return html


class LegacyImporter:
    """One import run. Acts with the rights of the user who runs the wizard."""

    def __init__(self, wizard, archive):
        self.wizard = wizard
        self.env = wizard.env
        self.archive = archive
        self.report = ImportReport()
        self.update = wizard.update_existing
        self.create_users = wizard.create_users
        # old organisation id ("" when none) -> target company
        self.companies = {
            line.legacy_ref or "": line.company_id for line in wizard.org_ids if line.do_import
        }
        self.tables = {}
        self.user_rows = {}
        self.users = {}  # old user id -> res.users
        self.brigades = {}  # (old brigade id, company id) -> brigade
        self.taxpayers = {}  # old id -> taxpayer
        self.case_rows = {}
        self.cases = {}  # old id -> case
        self.case_legacy = {}  # case id -> old id
        self.dataset_rows = {}
        self.line_targets = {}  # old dataset id -> dataset whose lines are loaded in this run
        self.current_gl = {}  # old dataset id -> old case id (ledgers in use, for the verdicts)
        self.pieces = defaultdict(lambda: defaultdict(list))  # (case, entry) -> dataset -> lines
        self.returns = {}  # old id -> tax return
        self.extras = defaultdict(lambda: defaultdict(list))  # old case id -> section -> rows
        self.files_in_archive = bool(archive.files)

    # ------------------------------------------------------------------ tools
    def _company_of(self, row):
        return self.companies.get(row.get("organization_id") or "")

    def _find(self, model, legacy_id, domain=()):
        return (
            self.env[model]
            .with_context(active_test=False)
            .search([("legacy_ref", "=", legacy_id), *domain], limit=1)
        )

    def _changes(self, record, vals):
        """The values of ``vals`` that differ from ``record``."""
        changes = {}
        for name, value in vals.items():
            field = record._fields[name]
            current = record[name]
            if field.type == "many2one":
                same = current.id == (value or False)
            elif field.type in ("float", "monetary"):
                same = abs((current or 0.0) - (value or 0.0)) < 0.005
            elif field.type == "date":
                same = (current or False) == (fields.Date.to_date(value) or False)
            else:
                same = (current or False) == (value or False)
            if not same:
                changes[name] = value
        return changes

    def _upsert(self, label, model, record, vals, legacy_id, what, create_vals=None):
        """Create or update one record inside a savepoint. Returns (record, created)."""
        Model = self.env[model]
        try:
            with self.env.cr.savepoint():
                if not record:
                    record = Model.create({**vals, **(create_vals or {}), "legacy_ref": legacy_id})
                    self.report.count(label, "created")
                    return record, True
                changes = self._changes(record, {**vals, "legacy_ref": legacy_id})
                if changes and self.update:
                    record.write(changes)
                    self.report.count(label, "updated")
                else:
                    self.report.count(label, "skipped")
                return record, False
        except (UserError, AccessError, ValidationError) as exc:
            self.report.issue(f"{what}: not imported: {exc}")
            return Model.browse(), False

    def _file(self, key, what):
        """Content of an uploaded file, or None (listed when it is missing)."""
        if not key:
            return None
        content = self.archive.file(key)
        if content is None and self.files_in_archive:
            self.report.issue(f"{what}: the file is not in the archive.")
        return content

    def _attach(self, case, name, content, mimetype=None):
        """Attach a file to the case unless the same file is already there."""
        Attachment = self.env["ir.attachment"]
        checksum = hashlib.sha1(content, usedforsecurity=False).hexdigest()
        same = Attachment.search(
            [
                ("res_model", "=", case._name),
                ("res_id", "=", case.id),
                ("name", "=", name),
                ("checksum", "=", checksum),
            ],
            limit=1,
        )
        if same:
            self.report.count("Case attachments", "skipped")
            return same
        self.report.count("Case attachments", "created")
        return Attachment.create(
            {
                "name": name,
                "raw": content,
                "res_model": case._name,
                "res_id": case.id,
                "company_id": case.company_id.id,
                **({"mimetype": mimetype} if mimetype else {}),
            }
        )

    # -------------------------------------------------------------------- run
    def run(self):
        for name in TABLES:
            self.tables[name] = self.archive.table(name)
        self._import_users()
        self._import_taxpayers()
        self._import_cases()
        self._import_brigade_members()
        self._import_datasets()
        self._load_trial_balances()
        self._load_ledgers()
        self._import_returns()
        self._import_proofs()
        self._import_invoices()
        self._import_registries()
        self._import_shareholders()
        self._import_is_verdicts()
        self._attach_extras()
        self._final_notes()
        return self.report

    # ------------------------------------------------------------------ users
    def _match_user(self, email, company):
        """The internal Odoo user with this email in ``company``, or a reason."""
        Users = self.env["res.users"].with_context(active_test=False)
        found = Users.search(["|", ("login", "=ilike", email), ("email", "=ilike", email)])
        found = found.filtered(
            lambda u: email in (email_normalize(u.login or ""), email_normalize(u.email or ""))
        )
        if not found:
            return None, "no Odoo user with this email"
        user = found.filtered(lambda u: email_normalize(u.login or "") == email)[:1] or found[:1]
        if not user.active:
            return None, "the Odoo user is archived"
        if user.share:
            return None, "the Odoo user is a portal user"
        if company not in user.company_ids:
            return None, f"the Odoo user has no access to {company.name}"
        return user, ""

    def _import_users(self):
        for row in self.tables["users"]:
            self.user_rows[row["id"]] = row
            company = self._company_of(row)
            if company is None:
                continue
            email = email_normalize(row.get("email") or "")
            who = f"{row.get('full_name') or ''} <{row.get('email') or ''}>"
            if not email:
                self.report.issue(f"Users: {who}: invalid email, not matched.")
                continue
            user, reason = self._match_user(email, company)
            if user:
                self.users[row["id"]] = user
                self.report.count("Users", "skipped")
                continue
            role = ROLE_MAP.get(row.get("role"))
            invitable = (
                reason.startswith("no Odoo user")
                and row.get("is_active")
                and not row.get("is_superadmin")
                and role
            )
            if self.create_users and invitable:
                user = self._invite(row, email, role, company)
                if user:
                    self.users[row["id"]] = user
                    self.report.count("Users", "created")
                    continue
                reason = "the invitation failed"
            elif not row.get("is_active"):
                reason += "; inactive in the legacy app, never invited"
            elif row.get("is_superadmin"):
                reason += "; platform administrator of the legacy app, never invited"
            self.report.issue(
                f"Users: {who} ({row.get('role')}, {company.name}) not matched: {reason}."
            )

    def _invite(self, row, email, role, company):
        """Create the user through the invitation wizard (same checks, same log)."""
        try:
            with self.env.cr.savepoint():
                self.env["verifiscale.invite.wizard"].with_company(company).create(
                    {"name": row.get("full_name") or email, "email": email, "role": role}
                ).action_invite()
        except (UserError, AccessError, ValidationError) as exc:
            self.report.issue(f"Users: invitation of {email} refused: {exc}")
            return None
        return self._match_user(email, company)[0]

    # --------------------------------------------------------------- brigades
    def _brigade(self, legacy_id, company):
        """The brigade of ``company`` for an old (global) brigade, created on demand."""
        Brigade = self.env["verifiscale.brigade"]
        if not legacy_id:
            return Brigade
        key = (legacy_id, company.id)
        if key in self.brigades:
            return self.brigades[key]
        row = next((r for r in self.tables["brigades"] if r["id"] == legacy_id), None)
        if row is None:
            self.brigades[key] = Brigade
            return Brigade
        domain = [("company_id", "=", company.id)]
        brigade = self._find("verifiscale.brigade", legacy_id, domain) or Brigade.with_context(
            active_test=False
        ).search([("name", "=", row["name"]), *domain], limit=1)
        vals = {"name": row["name"], "code": row.get("code") or False, "company_id": company.id}
        brigade, _created = self._upsert(
            "Brigades", "verifiscale.brigade", brigade, vals, legacy_id, f"Brigades: {row['name']}"
        )
        self.brigades[key] = brigade
        return brigade

    def _import_brigade_members(self):
        """Matched users join the brigade they had; a matched chief becomes its chief."""
        for legacy_id, user in self.users.items():
            row = self.user_rows[legacy_id]
            brigade = self._brigade(row.get("brigade_id"), self._company_of(row))
            if not brigade:
                continue
            vals = {}
            if user not in brigade.member_ids:
                vals["member_ids"] = [(4, user.id)]
            if row.get("role") == "CHEF_BRIGADE" and not brigade.chief_id:
                vals["chief_id"] = user.id
            if not vals:
                continue
            try:
                with self.env.cr.savepoint():
                    brigade.write(vals)
            except (UserError, AccessError, ValidationError) as exc:
                self.report.issue(f"Brigades: {user.login} not added to {brigade.name}: {exc}")

    # -------------------------------------------------------------- taxpayers
    def _import_taxpayers(self):
        Taxpayer = self.env["verifiscale.taxpayer"]
        for row in self.tables["taxpayers"]:
            company = self._company_of(row)
            if company is None:
                continue
            name = row.get("raison_sociale") or "?"
            niu = Taxpayer._normalize_niu(row.get("niu"))
            if not NIU_PATTERN.match(niu):
                self.report.count("Taxpayers", "skipped")
                self.report.issue(
                    f"Taxpayers: {name}: NIU '{row.get('niu')}' is not valid (a letter, 12 "
                    "digits, a letter). Correct it in the legacy app and export again; its "
                    "cases are not imported."
                )
                continue
            sector = " - ".join(
                part
                for part in (SECTOR_LABELS.get(row.get("sector_code")), row.get("sector"))
                if part
            )
            vals = {
                "name": name,
                "niu": niu,
                "company_id": company.id,
                "regime": REGIME_MAP.get(row.get("regime")) or False,
                "sector": sector or False,
                "rccm": row.get("rccm") or False,
                "capital": _num(row.get("capital_social")),
                "phone": row.get("contact_phone") or False,
                "email": row.get("contact_email") or False,
                "street": row.get("address") or False,
            }
            domain = [("company_id", "=", company.id)]
            taxpayer = self._find("verifiscale.taxpayer", row["id"], domain)
            if not taxpayer:
                taxpayer = Taxpayer.with_context(active_test=False).search(
                    [("niu", "=", niu), *domain], limit=1
                )
                if taxpayer.legacy_ref and taxpayer.legacy_ref != row["id"]:
                    # Same NIU in two legacy organisations imported into one company.
                    self.taxpayers[row["id"]] = taxpayer
                    self.report.count("Taxpayers", "skipped")
                    self.report.note(
                        f"Taxpayers: {name} ({niu}) is in two legacy organisations imported "
                        f"into {company.name}: one taxpayer is kept ({taxpayer.name})."
                    )
                    continue
            taxpayer, created = self._upsert(
                "Taxpayers", "verifiscale.taxpayer", taxpayer, vals, row["id"], f"Taxpayers: {name}"
            )
            if not taxpayer:
                continue
            self.taxpayers[row["id"]] = taxpayer
            if created:
                self._taxpayer_note(taxpayer, row)

    def _taxpayer_note(self, taxpayer, row):
        """Fields without a counterpart are kept as a note on the taxpayer."""
        labels = {
            "tax_center": "Tax centre",
            "legal_form": "Legal form",
            "activity_start_date": "Activity start",
            "contact_name": "Contact",
            "fca_active": "Active in the FCA (cached)",
        }
        parts = [
            f"{label}: {row[key]}" for key, label in labels.items() if row.get(key) is not None
        ]
        if parts:
            taxpayer.message_post(
                body=Markup("Imported from the legacy VerifiScale app. %s")
                % escape("; ".join(parts))
            )

    # ------------------------------------------------------------------ cases
    def _case_dates(self, row, reference):
        """LPF dates, dropped as a whole when they are not in order."""
        dates = {new: _date(row.get(old)) for old, new in LEGACY_CASE_DATES.items()}
        filled = [dates[name] for name in LPF_DATES if dates.get(name)]
        if any(later < earlier for earlier, later in zip(filled, filled[1:], strict=False)):
            listing = ", ".join(f"{old}={row[old]}" for old in LEGACY_CASE_DATES if row.get(old))
            self.report.issue(
                f"Audit cases: {reference}: the LPF dates are not in order and were not "
                f"imported ({listing})."
            )
            return dict.fromkeys(dates, False)
        return dates

    def _import_cases(self):
        types = dict(CASE_TYPES)
        for row in self.tables["audit_cases"]:
            self.case_rows[row["id"]] = row
            company = self._company_of(row)
            if company is None:
                continue
            reference = row.get("reference") or "?"
            taxpayer = self.taxpayers.get(row.get("taxpayer_id"))
            if not taxpayer:
                self.report.count("Audit cases", "skipped")
                self.report.issue(f"Audit cases: {reference}: its taxpayer was not imported.")
                continue
            case_type = (row.get("audit_type") or "VGC").lower()
            if case_type not in types:
                self.report.issue(
                    f"Audit cases: {reference}: unknown type {row.get('audit_type')}, set to VGC."
                )
                case_type = "vgc"
            state = STATE_MAP.get(row.get("status"))
            if not state:
                self.report.issue(
                    f"Audit cases: {reference}: unknown status {row.get('status')}, "
                    "set to Planning."
                )
                state = "planning"
            year_from = row.get("starting_year") or row.get("fiscal_year")
            brigade = self._brigade(row.get("brigade_id"), company)
            vals = {
                "taxpayer_id": taxpayer.id,
                "company_id": company.id,
                "case_type": case_type,
                "risk_level": RISK_MAP.get(row.get("risk_level")) or False,
                "year_from": year_from,
                "year_to": year_from + max(row.get("number_of_years") or 1, 1) - 1,
                "brigade_id": brigade.id,
                **self._case_dates(row, reference),
            }
            auditor = self.users.get(row.get("assignee_id"))
            if row.get("assignee_id") and not auditor:
                old = self.user_rows.get(row["assignee_id"], {})
                self.report.issue(
                    f"Audit cases: {reference}: auditor {old.get('email') or '?'} is not an "
                    "Odoo user of the company: assign the case by hand."
                )
            case = self._find(
                "verifiscale.audit.case", row["id"], [("company_id", "=", company.id)]
            )
            create_vals = {"name": reference, "state": state}
            if auditor:
                create_vals["auditor_ids"] = [(6, 0, auditor.ids)]
            case, created = self._upsert(
                "Audit cases",
                "verifiscale.audit.case",
                case,
                vals,
                row["id"],
                f"Audit cases: {reference}",
                create_vals,
            )
            if not case:
                continue
            self.cases[row["id"]] = case
            self.case_legacy[case.id] = row["id"]
            if created and not auditor:
                # create() assigns the creator when no auditor is given: the
                # administrator running the import is not the case's auditor.
                case.auditor_ids = [(3, self.env.uid)]
            elif not created and self.update:
                if case.state != state:
                    case.with_context(verifiscale_state_change=True).write({"state": state})
                if auditor and auditor not in case.auditor_ids:
                    case.auditor_ids = [(4, auditor.id)]
            start, end = _date(row.get("period_start")), _date(row.get("period_end"))
            if start and end and (start.month, start.day, end.month, end.day) != (1, 1, 12, 31):
                self.extras[row["id"]]["case_period"].append(
                    {"period_start": row["period_start"], "period_end": row["period_end"]}
                )
                self.report.issue(
                    f"Audit cases: {reference}: the audited period {start} to {end} is not a "
                    "calendar year; Odoo keeps fiscal years only."
                )

    # --------------------------------------------------------------- datasets
    def _dataset_year(self, row):
        case_row = self.case_rows.get(row.get("audit_case_id"), {})
        return row.get("period_year") or case_row.get("fiscal_year") or 0

    def _datasets_in_use(self):
        """Old ids of the TB and GL datasets in use: the latest file read per
        case, kind and year, as in the legacy app."""
        latest = {}
        for row in self.tables["datasets"]:
            if row.get("kind") not in ("TRIAL_BALANCE", "GENERAL_LEDGER"):
                continue
            if row.get("status") != "PARSED":
                continue
            key = (row["audit_case_id"], row["kind"], self._dataset_year(row))
            if key not in latest or (row.get("uploaded_at") or "") >= (
                latest[key].get("uploaded_at") or ""
            ):
                latest[key] = row
        return {row["id"] for row in latest.values()}

    def _dataset_state(self, row, kind, in_use):
        if kind in ("tb", "gl"):
            if row.get("status") != "PARSED":
                return "failed", row.get("parse_error") or (
                    f"Not read by the legacy app (status {row.get('status')}). "
                    "Import the file again."
                )
            return ("done" if row["id"] in in_use else "replaced"), False
        if kind in LINE_KINDS:
            return "failed", (
                "Imported from the legacy app, which did not store the lines of this kind "
                "of file. Import the file again (Audit > Import a File) to load them."
            )
        return "done", False

    def _import_datasets(self):
        Dataset = self.env["verifiscale.dataset"]
        kinds = dict(DATASET_KINDS)
        in_use = self._datasets_in_use()
        for row in self.tables["datasets"]:
            self.dataset_rows[row["id"]] = row
            case = self.cases.get(row.get("audit_case_id"))
            if not case:
                continue
            filename = row.get("original_filename") or "?"
            what = f"Datasets: {case.name} / {filename}"
            kind = KIND_MAP.get(row.get("kind")) or (row.get("kind") or "").lower()
            if kind not in kinds:
                self.report.count("Datasets", "skipped")
                self.report.issue(f"{what}: unknown kind {row.get('kind')}, not imported.")
                continue
            if kind == "gl" and row["id"] in in_use:
                self.current_gl[row["id"]] = row["audit_case_id"]
            extra = {
                key: row[key]
                for key in ("bank_account_code", "summary_amount", "column_mapping")
                if row.get(key) is not None
            }
            if extra:
                self.extras[row["audit_case_id"]]["datasets"].append(
                    {"filename": filename, "kind": row.get("kind"), **extra}
                )
            existing = self._find("verifiscale.dataset", row["id"], [("case_id", "=", case.id)])
            if existing:
                self._refresh_dataset(existing, row, what)
                continue
            year = self._dataset_year(row) or case.year_to
            if not case.year_from <= year <= case.year_to:
                self.report.issue(
                    f"{what}: fiscal year {year} is outside the case's years "
                    f"({case.fiscal_years}); the controls will not read it."
                )
            content = self._file(row.get("storage_key"), what)
            if content is not None and row.get("content_hash"):
                digest = hashlib.sha256(content).hexdigest()
                if digest != row["content_hash"]:
                    self.report.issue(f"{what}: the file differs from the hash stored (SHA-256).")
            state, error = self._dataset_state(row, kind, in_use)
            vals = {
                "case_id": case.id,
                "kind": kind,
                "fiscal_year": year,
                "source": "upload",
                "filename": filename,
                "state": state,
                "error_message": error,
            }
            if content is not None:
                vals["file"] = base64.b64encode(content)
            if row.get("bank_account_code") and "account_code" in Dataset._fields:
                vals["account_code"] = row["bank_account_code"]
            dataset, _created = self._upsert(
                "Datasets", "verifiscale.dataset", Dataset, vals, row["id"], what
            )
            if not dataset:
                continue
            if state == "done" and kind in ("tb", "gl"):
                self.line_targets[row["id"]] = dataset
            elif kind == "fa":
                self._read_fixed_assets(dataset, content, what)
            elif state == "failed":
                self.report.issue(f"{what}: {error}")
        if not self.files_in_archive and self.tables["datasets"]:
            self.report.issue(
                "Datasets: the archive holds no uploaded file (export run without storage "
                "settings). Datasets are imported without their file."
            )

    def _refresh_dataset(self, dataset, row, what):
        """A dataset imported before keeps its lines (they are never loaded
        twice); only a file that was missing is added."""
        result = "skipped"
        if row.get("storage_key") and not dataset.with_context(bin_size=True).file:
            content = self._file(row["storage_key"], what)
            if content is not None and self.update:
                dataset.file = base64.b64encode(content)
                result = "updated"
        self.report.count("Datasets", result)
        if dataset.state == "failed":
            self.report.issue(f"{what}: {dataset.error_message}")

    def _read_fixed_assets(self, dataset, content, what):
        """The legacy app read the register from the file each time. Load the
        lines only when every required column is recognised and every row reads."""
        problem = "the file is not in the archive"
        if content is not None:
            try:
                headers, rows = import_readers.read_table(content, dataset.filename)
                mapping = import_readers.guess_mapping(headers, "fa")
                missing = import_readers.missing_required(mapping, "fa")
                records, errors = (
                    ([], []) if missing else import_readers.convert_rows(rows, mapping, "fa")
                )
            except (import_readers.ReadError, ValueError) as exc:
                problem = str(exc)
            else:
                if missing:
                    problem = "columns not recognised: " + ", ".join(missing)
                elif errors or not records:
                    problem = f"{len(errors)} rows could not be read"
                else:
                    dataset.mapping = json.dumps({str(k): v for k, v in mapping.items()})
                    dataset._load_records(records)
                    self.report.count("Fixed-asset lines", "created", len(records))
                    columns = ", ".join(f"{headers[i]} = {mapping[i]}" for i in sorted(mapping))
                    self.report.note(
                        f"{what}: {len(records)} assets read from the file with guessed "
                        f"columns ({columns}). Check the dataset."
                    )
                    return
        self.report.issue(
            f"{what}: fixed-asset lines not loaded ({problem}). Import the file again "
            "(Audit > Import a File)."
        )

    # ------------------------------------------------------------------ lines
    def _load(self, dataset, records, label):
        dataset._load_records(records)
        if not dataset.balanced:
            dataset.balance_ack = True
            self.report.note(
                f"Datasets: {dataset.case_id.name} / {dataset.filename} is not balanced "
                f"(difference {dataset.difference:,.0f}); the legacy app had accepted it."
            )
        if not records:
            self.report.issue(
                f"Datasets: {dataset.case_id.name} / {dataset.filename}: no line in the archive."
            )
        self.report.count(label, "created", len(records))

    def _load_trial_balances(self):
        records = defaultdict(list)
        for row in self.archive.rows("trial_balance_lines"):
            dataset = self.line_targets.get(row.get("dataset_id"))
            if dataset and dataset.kind == "tb":
                records[row["dataset_id"]].append(
                    {
                        "account_code": import_readers.clean_code(row.get("account_code")),
                        "account_name": row.get("account_name") or "",
                        "opening_debit": _num(row.get("opening_debit")),
                        "opening_credit": _num(row.get("opening_credit")),
                        "period_debit": _num(row.get("period_debit")),
                        "period_credit": _num(row.get("period_credit")),
                        "closing_debit": _num(row.get("closing_debit")),
                        "closing_credit": _num(row.get("closing_credit")),
                    }
                )
        for legacy_id, dataset in self.line_targets.items():
            if dataset.kind == "tb":
                self._load(dataset, records.get(legacy_id, []), "Trial balance lines")

    def _needed_entries(self):
        """(old case id, entry reference) of every entry a legacy verdict refers to."""
        needed = set()
        groups = {row["id"]: row for row in self.tables["donation_group"]}
        for table in ("donation_evidence", "petit_materiel_line", "cash_payment_assessment"):
            for row in self.tables[table]:
                needed.add((row.get("audit_case_id"), row.get("piece_number")))
        for row in self.tables["donation_group_line"]:
            group = groups.get(row.get("group_id"))
            if group:
                needed.add((group.get("audit_case_id"), row.get("piece_number")))
        return needed

    def _load_ledgers(self):
        """Read the ledger lines once: load those of the new datasets (one
        dataset in memory at a time) and keep the entries the verdicts refer to."""
        needed = self._needed_entries()
        loaded = set()
        current_id, records, outside = None, [], 0

        def flush():
            nonlocal records, outside
            if current_id is None:
                return
            dataset = self.line_targets[current_id]
            self._load(dataset, records, "General ledger lines")
            if outside:
                self.report.issue(
                    f"Datasets: {dataset.case_id.name} / {dataset.filename}: {outside} of "
                    f"{len(records)} lines are dated outside fiscal year {dataset.fiscal_year}."
                )
            loaded.add(current_id)
            records, outside = [], 0

        for row in self.archive.rows("gl_lines"):
            legacy_id = row.get("dataset_id")
            case_id = self.current_gl.get(legacy_id)
            if case_id is None:
                continue
            record = {
                "date": _date(row.get("entry_date")) or None,
                "journal": (row.get("journal_code") or "").strip(),
                "entry_ref": (row.get("piece_number") or "").strip(),
                "account_code": import_readers.clean_code(row.get("account_code")),
                "account_name": row.get("account_name") or "",
                "label": row.get("libelle") or "",
                "partner": "",
                "debit": _num(row.get("debit")),
                "credit": _num(row.get("credit")),
            }
            if (case_id, row.get("piece_number")) in needed:
                self.pieces[(case_id, row["piece_number"])][legacy_id].append(
                    {**record, "line_number": row.get("line_number")}
                )
            dataset = self.line_targets.get(legacy_id)
            if not dataset or dataset.kind != "gl":
                continue
            if legacy_id != current_id:
                flush()
                if legacy_id in loaded:
                    raise UserError(
                        self.env._(
                            "The archive is not in the order written by the export script "
                            "(the ledger lines of one dataset are split)."
                        )
                    )
                current_id = legacy_id
            if record["date"] and record["date"].year != dataset.fiscal_year:
                outside += 1
            records.append(record)
        flush()
        for legacy_id, dataset in self.line_targets.items():
            if dataset.kind == "gl" and legacy_id not in loaded:
                self._load(dataset, [], "General ledger lines")

    # ---------------------------------------------- returns, proofs, invoices
    def _source_file(self, dataset_id):
        row = self.dataset_rows.get(dataset_id)
        content = self.archive.file(row.get("storage_key")) if row else None
        if content is None:
            return {}
        return {"file": base64.b64encode(content), "filename": row.get("original_filename")}

    def _import_returns(self):
        with_proof = {row.get("monthly_return_id") for row in self.tables["payment_proofs"]}
        placeholders = 0
        for row in self.tables["monthly_returns"]:
            case = self.cases.get(row.get("audit_case_id"))
            if not case:
                continue
            year = row.get("period_year")
            quarter = row.get("period_quarter")
            # A quarter is dated on its last month, so that the filing date is
            # compared with the 15th of the month after the quarter.
            month = row.get("period_month") or (quarter * 3 if quarter else 1)
            what = f"Tax returns: {case.name} / {row.get('tax_type')} {month:02d}/{year}"
            if (
                row.get("status") == "PENDING"
                and not row.get("filing_date")
                and not _num(row.get("declared_amount"))
                and row["id"] not in with_proof
            ):
                placeholders += 1
                self.report.count("Tax returns", "skipped")
                continue
            tax_type = TAX_TYPE_MAP.get(row.get("tax_type"))
            if not tax_type:
                self.report.issue(f"{what}: unknown tax type, imported as Other.")
                tax_type = "other"
            vals = {
                "case_id": case.id,
                "tax_type": tax_type,
                "document_kind": {"is": "annual", "patente": "notice", "foncier": "notice"}.get(
                    tax_type, "monthly"
                ),
                "period": datetime.date(year, month, 1),
                "base": _num(row.get("base_amount")),
                "tax_due": _num(row.get("declared_amount")),
                "vat_credit_forward": _num(row.get("credit_reporte")) if tax_type == "tva" else 0.0,
                "date_filed": _date(row.get("filing_date")),
                "source": "ai" if row.get("extracted_data") else "manual",
            }
            record = self._find("verifiscale.tax.return", row["id"], [("case_id", "=", case.id)])
            record, _created = self._upsert(
                "Tax returns",
                "verifiscale.tax.return",
                record,
                vals,
                row["id"],
                what,
                self._source_file(row.get("source_dataset_id")),
            )
            if not record:
                continue
            self.returns[row["id"]] = record
            if row.get("status") in ("AMENDED", "LITIGATION") or row.get("notes"):
                self.extras[row["audit_case_id"]]["tax_returns"].append(
                    {
                        "tax_type": row.get("tax_type"),
                        "period": f"{year}-{month:02d}",
                        "status": row.get("status"),
                        "notes": row.get("notes"),
                    }
                )
                self.report.issue(
                    f"{what}: status {row.get('status')} and notes have no field in Odoo "
                    f"(kept in the case attachment {EXTRAS_NAME})."
                )
        if placeholders:
            self.report.note(
                f"Tax returns: {placeholders} empty periods (status PENDING, nothing filed) "
                "were not imported: Odoo reads a missing return from its absence."
            )

    def _import_proofs(self):
        for row in self.tables["payment_proofs"]:
            tax_return = self.returns.get(row.get("monthly_return_id"))
            if not tax_return:
                continue
            case = tax_return.case_id
            what = (
                f"Payment proofs: {case.name} / {row.get('reference') or row.get('payment_date')}"
            )
            vals = {
                "case_id": case.id,
                "return_id": tax_return.id,
                "tax_type": tax_return.tax_type,
                "date": _date(row.get("payment_date")),
                "amount": _num(row.get("amount_paid")),
                "reference": row.get("reference") or False,
            }
            record = self._find("verifiscale.payment.proof", row["id"], [("case_id", "=", case.id)])
            self._upsert(
                "Payment proofs",
                "verifiscale.payment.proof",
                record,
                vals,
                row["id"],
                what,
                self._source_file(row.get("source_dataset_id")),
            )
            extra = {key: row[key] for key in ("method", "bank", "notes") if row.get(key)}
            if extra:
                self.extras[self.case_legacy[case.id]]["payment_proofs"].append(
                    {"reference": row.get("reference"), **extra}
                )

    def _import_invoices(self):
        unread = 0
        for row in self.tables["invoices"]:
            case = self.cases.get(row.get("audit_case_id"))
            if not case:
                continue
            if row.get("status") != "PARSED":
                unread += 1
                self.report.count("Supplier invoices", "skipped")
                continue
            what = (
                f"Supplier invoices: {case.name} / {row.get('supplier_name') or '?'} "
                f"{row.get('invoice_number') or ''}"
            )
            vals = {
                "case_id": case.id,
                "supplier_name": row.get("supplier_name") or False,
                "supplier_niu": row.get("supplier_niu") or False,
                "supplier_address": row.get("supplier_address") or False,
                "supplier_rccm": row.get("supplier_rccm") or False,
                "customer_name": row.get("customer_name") or False,
                "customer_niu": row.get("customer_niu") or False,
                "invoice_number": row.get("invoice_number") or False,
                "invoice_date": _date(row.get("invoice_date")),
                "description": row.get("description") or False,
                "amount_untaxed": _num(row.get("base_ht_xaf")),
                "amount_vat": _num(row.get("tva_xaf")),
                "amount_total": _num(row.get("ttc_xaf")),
                "source": "ai",
            }
            record = self._find(
                "verifiscale.supplier.invoice", row["id"], [("case_id", "=", case.id)]
            )
            self._upsert(
                "Supplier invoices",
                "verifiscale.supplier.invoice",
                record,
                vals,
                row["id"],
                what,
                self._source_file(row.get("dataset_id")),
            )
            if row.get("currency") not in (None, "", "XAF"):
                self.report.issue(
                    f"{what}: currency {row['currency']} has no field in Odoo (amounts in XAF)."
                )
        if unread:
            self.report.note(
                f"Supplier invoices: {unread} invoices that the legacy app could not read "
                "were not imported; their files are imported as datasets of kind Supplier "
                "invoice."
            )

    # ------------------------------------------------------------- registries
    def _import_registries(self):
        """Donees, approved insurers and BEAC rates are shared by all companies."""
        Donee = self.env["verifiscale.donee"].with_context(active_test=False)
        for row in self.tables["registre_organismes_agrees"]:
            name = (row.get("nom") or "").strip()
            record = self._find("verifiscale.donee", row["id"]) or Donee.search(
                [("name", "=", name)], limit=1
            )
            vals = {
                "name": name,
                "niu": row.get("niu") or False,
                "approved": row.get("statut") == "AGREE",
                "approval_ref": row.get("agrement_num") or False,
            }
            self._upsert("Donees", "verifiscale.donee", record, vals, row["id"], f"Donees: {name}")
        Insurer = self.env["verifiscale.insurer"].with_context(active_test=False)
        for row in self.tables["registre_assureurs_agrees"]:
            name = (row.get("nom") or "").strip()
            record = self._find("verifiscale.insurer", row["id"]) or Insurer.search(
                [("name", "=", name)], limit=1
            )
            vals = {
                "name": name,
                "niu": row.get("niu") or False,
                "approval_ref": row.get("agrement_asac") or False,
                # The registry lists approved insurers: the others are kept archived.
                "active": row.get("statut") == "AGREE",
            }
            self._upsert(
                "Approved insurers",
                "verifiscale.insurer",
                record,
                vals,
                row["id"],
                f"Approved insurers: {name}",
            )
        Rate = self.env["verifiscale.beac.rate"]
        for row in self.tables["beac_rate_cache"]:
            day = _date(row.get("fetched_at"))
            if not day or row.get("tiao_pct") is None:
                continue
            if Rate.search_count([("date", "=", day)]):
                self.report.count("BEAC rates", "skipped")
                continue
            Rate.create({"date": day, "rate": _num(row["tiao_pct"]), "source": "cron"})
            self.report.count("BEAC rates", "created")

    def _import_shareholders(self):
        """Lending shareholders of the legacy financial-charges analysis become
        shareholders of the taxpayer (when that model is installed)."""
        if "verifiscale.taxpayer.shareholder" not in self.env:
            return
        Shareholder = self.env["verifiscale.taxpayer.shareholder"]
        for row in self.tables["charges_fin_associe"]:
            case = self.cases.get(row.get("audit_case_id"))
            name = (row.get("nom") or "").strip()
            percentage = _num(row.get("pct_detention"))
            if not case or not name or not 0 < percentage <= 100:
                continue
            taxpayer = case.taxpayer_id
            if Shareholder.search_count([("taxpayer_id", "=", taxpayer.id), ("name", "=", name)]):
                self.report.count("Shareholders", "skipped")
                continue
            try:
                with self.env.cr.savepoint():
                    Shareholder.create(
                        {
                            "taxpayer_id": taxpayer.id,
                            "name": name,
                            "percentage": percentage,
                            "niu": row.get("niu") or False,
                        }
                    )
                self.report.count("Shareholders", "created")
            except (UserError, AccessError, ValidationError) as exc:
                self.report.issue(f"Shareholders: {taxpayer.name} / {name} not imported: {exc}")

    # ------------------------------------------------------------ IS verdicts
    def _who(self, row, *keys):
        """Legacy author of a verdict: (matched Odoo user or None, email)."""
        legacy_id = next((row.get(key) for key in keys if row.get(key)), None)
        old = self.user_rows.get(legacy_id) or {}
        return self.users.get(legacy_id), old.get("email") or ""

    def _reason(self, text, author="", when=None):
        parts = [text.strip() if text else "Decision of the auditor in the legacy app"]
        if author:
            parts.append(f"(by {author}{' on ' + when[:10] if when else ''})")
        return LEGACY_MARK + " ".join(parts)

    def _donation_decisions(self):
        """One decision per ledger line, with the precedence of the legacy app:
        the auditor's own verdict, then the verdict of the line's group, then the
        latest verdict read from a supporting document."""
        by_line = defaultdict(list)
        for row in self.tables["donation_evidence"]:
            key = (row.get("audit_case_id"), row.get("piece_number"), row.get("line_number"))
            by_line[key].append(row)
        groups = {row["id"]: row for row in self.tables["donation_group"]}
        group_of = {}
        for row in self.tables["donation_group_line"]:
            group = groups.get(row.get("group_id"))
            if group:
                key = (group.get("audit_case_id"), row.get("piece_number"), row.get("line_number"))
                group_of[key] = group
        decisions = defaultdict(list)
        for key in sorted(set(by_line) | set(group_of), key=str):
            rows = by_line.get(key, [])
            manual = [r for r in rows if r.get("verdict_source") == "MANUAL_OVERRIDE"]
            documents = [r for r in rows if r.get("verdict_source") == "DOC_EXTRACTED"]
            group = group_of.get(key)
            if manual:
                row = max(manual, key=lambda r: r.get("verdict_at") or r.get("uploaded_at") or "")
                user, author = self._who(row, "verdict_by", "uploaded_by")
                verdict, reason = row.get("verdict"), row.get("verdict_reason")
                when = row.get("verdict_at")
            elif group and group.get("group_verdict"):
                user, author = self._who(group, "created_by")
                verdict = group["group_verdict"]
                reason = group.get("group_verdict_reason") or f"Verdict of group {group['name']}"
                when = group.get("updated_at")
            elif documents:
                row = max(documents, key=lambda r: r.get("uploaded_at") or "")
                user, author = self._who(row, "verdict_by", "uploaded_by")
                verdict = row.get("verdict")
                reason = row.get("verdict_reason") or "Verdict read from the supporting documents"
                when = row.get("uploaded_at")
            else:
                continue  # automatic verdict: computed again in Odoo
            decisions[key[0]].append(
                {
                    "piece": key[1],
                    "line": key[2],
                    "verdict": VERDICT_MAP.get(verdict, "review"),
                    "reason": self._reason(reason, author, when),
                    "user": user,
                }
            )
        return decisions

    def _equipment_decisions(self):
        """Add-back as a share of the cost: all of it, two thirds, or the cost
        less the first-year depreciation (the three bases of the legacy app)."""
        decisions = defaultdict(list)
        for row in self.tables["petit_materiel_line"]:
            qualification = row.get("qualification")
            basis = row.get("reintegration_basis") or "DIFFERENTIAL"
            rate = row.get("depreciation_rate_pct")
            rate = _num(rate) if rate is not None else QUALIFICATION_RATES.get(qualification)
            user, author = self._who(row, "updated_by")
            detail = f"qualification {qualification or 'not set'}, basis {basis}"
            if row.get("excluded") or qualification == "EXCLUDED":
                share, detail = 0.0, "excluded from the control"
            elif basis == "TOTAL":
                share = 1.0
            elif basis == "THIRD":
                share = 2.0 / 3.0
            elif rate is None:
                share = None  # differential basis without a rate: left to review
            else:
                share = max(1.0 - rate / 100.0, 0.0)
                detail += f", first-year rate {rate:g} %"
            reason = " - ".join(part for part in (row.get("verdict_reason"), detail) if part)
            decisions[row.get("audit_case_id")].append(
                {
                    "piece": row.get("piece_number"),
                    "line": row.get("line_number"),
                    "share": share,
                    "reason": self._reason(reason, author, row.get("updated_at")),
                    "user": user,
                }
            )
        return decisions

    def _apply(self, case, kind, key, verdict, add_back, reason, user):
        """Write a legacy verdict as an override on the analysis lines with this key."""
        label = IS_LABELS[kind]
        add_back = float(round(add_back)) if verdict == "add_back" else 0.0
        lines = self.env["verifiscale.is.analysis.line"].search(
            [("case_id", "=", case.id), ("kind", "=", kind), ("key", "=", key)]
        )
        for line in lines:
            if line.override and not (line.override_reason or "").startswith(LEGACY_MARK):
                self.report.count(label, "skipped")
                self.report.issue(
                    f"{label}: {case.name} / {line.label}: already overridden in Odoo, kept."
                )
                continue
            same = (
                line.override
                and line.override_verdict == verdict
                and abs(line.override_add_back - add_back) < 0.5
                and line.override_reason == reason
            )
            if same or (line.override and not self.update):
                self.report.count(label, "skipped")
                continue
            self.report.count(label, "updated" if line.override else "created")
            line.write(
                {
                    "override": True,
                    "override_verdict": verdict,
                    "override_add_back": add_back,
                    "override_reason": reason,
                }
            )
            if user:
                line.with_context(verifiscale_recompute=True).write({"overridden_by": user.id})
        return bool(lines)

    def _apply_line_decisions(self, legacy_case, case, kind, decisions):
        for decision in decisions:
            mapped = False
            entry = self.pieces.get((legacy_case, decision["piece"]), {})
            for lines in entry.values():
                for ln in lines:
                    if ln["line_number"] != decision["line"]:
                        continue
                    amount = ln["debit"] - ln["credit"]
                    key = _engine_key(
                        ln["date"], ln["journal"], ln["entry_ref"], ln["account_code"], amount
                    )
                    if "share" not in decision:
                        verdict, add_back = decision["verdict"], amount
                    elif decision["share"] is None:
                        verdict, add_back = "review", 0.0
                    else:
                        add_back = amount * decision["share"]
                        verdict = "add_back" if round(add_back) > 0 else "ok"
                    mapped |= self._apply(
                        case, kind, key, verdict, add_back, decision["reason"], decision["user"]
                    )
            if not mapped:
                self.report.issue(
                    f"{IS_LABELS[kind]}: {case.name} / entry {decision['piece']} line "
                    f"{decision['line']}: no line of the Odoo analysis matches; verdict not "
                    f"applied: {decision['reason']}"
                )

    def _apply_cash_decisions(self, legacy_case, case, rows):
        """The legacy app judged each expense line of a cash-paid entry; Odoo
        has one line per cash payment. The expense lines of an entry are summed."""
        by_entry = defaultdict(list)
        for row in rows:
            by_entry[row.get("piece_number")].append(row)
        for piece, entry_rows in by_entry.items():
            mapped = False
            for lines in self.pieces.get((legacy_case, piece), {}).values():
                by_number = {ln["line_number"]: ln for ln in lines}
                cash = [
                    ln for ln in lines if ln["account_code"].startswith("57") and ln["credit"] > 0
                ]
                total_cash = sum(ln["credit"] for ln in cash)
                add_back, unknown, parts, user = 0.0, False, [], None
                for row in entry_rows:
                    expense = by_number.get(row.get("line_number"))
                    if not expense:
                        continue
                    user = user or self._who(row, "updated_by")[0]
                    number, text = row.get("line_number"), row.get("decision_reason") or ""
                    if row.get("excluded"):
                        kind = row.get("exclusion_kind") or "OTHER"
                        parts.append(f"line {number} excluded ({kind}) {text}")
                    elif row.get("current_year_decision") == "YES":
                        add_back += expense["debit"]
                        parts.append(f"line {number} charge of the year {text}")
                    elif row.get("current_year_decision") == "NO":
                        parts.append(f"line {number} not a charge of the year {text}")
                    else:
                        unknown = True
                        parts.append(f"line {number} undecided {text}")
                if not parts or not total_cash:
                    continue
                verdict = "add_back" if add_back > 0 else ("review" if unknown else "ok")
                reason = self._reason("; ".join(part.strip() for part in parts))
                for ln in cash:
                    key = _engine_key(
                        ln["date"], ln["journal"], ln["entry_ref"], ln["account_code"], ln["credit"]
                    )
                    share = min(add_back, total_cash) * ln["credit"] / total_cash
                    mapped |= self._apply(case, "cash_payments", key, verdict, share, reason, user)
            if not mapped:
                self.report.issue(
                    f"{IS_LABELS['cash_payments']}: {case.name} / entry {piece}: no cash "
                    f"payment of the Odoo analysis matches; {len(entry_rows)} legacy decisions "
                    "not applied."
                )

    def _apply_matched(self, case, kind, rows, matcher, describe):
        """Verdicts set per contract or per shareholder go to the analysis lines
        that ``matcher`` recognises (by name, policy number or account)."""
        lines = self.env["verifiscale.is.analysis.line"].search(
            [("case_id", "=", case.id), ("kind", "=", kind)]
        )
        for row in rows:
            user, author = self._who(row, "verdict_by")
            verdict = VERDICT_MAP.get(row.get("verdict"), "review")
            reason = self._reason(row.get("verdict_reason"), author, row.get("verdict_at"))
            matched = lines.filtered(lambda line, row=row: matcher(row, line))
            for line in matched:
                self._apply(case, kind, line.key, verdict, line.amount, reason, user)
            if not matched:
                self.report.issue(
                    f"{IS_LABELS[kind]}: {case.name} / {describe(row)}: no line of the Odoo "
                    f"analysis names it; verdict {row.get('verdict')} not applied: {reason}"
                )

    @staticmethod
    def _contract_matches(row, line):
        account = (row.get("compte_syscohada") or "").strip()
        if account and not (line.account_code or "").startswith(account):
            return False
        start, end = _date(row.get("date_debut")), _date(row.get("date_fin"))
        if start and end and not start.year <= line.fiscal_year <= end.year:
            return False
        insurer = normalise_name(row.get("assureur_nom"))
        policy = (row.get("numero_police") or "").strip().lower()
        text = normalise_name(f"{line.partner or ''} {line.label or ''}")
        return bool(insurer and insurer in text) or bool(
            policy and policy in (line.label or "").lower()
        )

    def _import_is_verdicts(self):
        """Compute the analyses that have legacy verdicts, then write the verdicts
        as overrides: an override survives every later recompute."""
        donations = self._donation_decisions()
        equipment = self._equipment_decisions()
        cash, contracts, lenders, all_lenders = (defaultdict(list) for _i in range(4))
        for row in self.tables["cash_payment_assessment"]:
            if row.get("decision_source") == "MANUAL" or row.get("excluded"):
                cash[row.get("audit_case_id")].append(row)
        for row in self.tables["contrats_assurance"]:
            self.extras[row.get("audit_case_id")]["insurance_contracts"].append(
                {k: v for k, v in row.items() if k not in ("extracted", "storage_path")}
            )
            if row.get("verdict_source") == "MANUAL_OVERRIDE":
                contracts[row.get("audit_case_id")].append(row)
        for row in self.tables["charges_fin_associe"]:
            self.extras[row.get("audit_case_id")]["shareholder_loans"].append(row)
            all_lenders[row.get("audit_case_id")].append(row)
            if row.get("verdict_source") == "MANUAL_OVERRIDE":
                lenders[row.get("audit_case_id")].append(row)
        for row in self.tables["charges_fin_case_params"]:
            self.extras[row.get("audit_case_id")]["financial_charges_parameters"].append(row)
        for row in self.tables["ledger_line_review"]:
            self.extras[row.get("audit_case_id")]["ledger_line_reviews"].append(row)
        sources = {
            "donations": donations,
            "small_equipment": equipment,
            "cash_payments": cash,
            "insurance": contracts,
            "shareholder_interest": lenders,
        }
        Analysis = self.env["verifiscale.is.analysis"]
        for legacy_case, case in self.cases.items():
            kinds = [kind for kind, source in sources.items() if source.get(legacy_case)]
            if not kinds:
                continue
            try:
                with self.env.cr.savepoint():
                    Analysis._compute_for_case(case, kinds=kinds)
            except (UserError, AccessError, ValidationError) as exc:
                self.report.issue(
                    f"IS analyses: {case.name}: not computed, legacy verdicts not applied: {exc}"
                )
                continue
            for kind in ("donations", "small_equipment"):
                self._apply_line_decisions(legacy_case, case, kind, sources[kind][legacy_case])
            if cash[legacy_case]:
                self._apply_cash_decisions(legacy_case, case, cash[legacy_case])
            self._apply_matched(
                case,
                "insurance",
                contracts[legacy_case],
                self._contract_matches,
                lambda row: f"contract {row.get('numero_police') or '?'} "
                f"({row.get('assureur_nom') or '?'})",
            )
            single = len(all_lenders[legacy_case]) == 1

            def lender_matches(row, line, single=single):
                name = normalise_name(row.get("nom"))
                text = normalise_name(f"{line.partner or ''} {line.label or ''}")
                account = (row.get("compte_gl") or "").strip()
                return bool(name and name in text) or bool(
                    single and account and (line.account_code or "").startswith(account)
                )

            self._apply_matched(
                case,
                "shareholder_interest",
                lenders[legacy_case],
                lender_matches,
                lambda row: f"shareholder {row.get('nom') or '?'}",
            )
        reviews = len(self.tables["ledger_line_review"])
        if reviews:
            self.report.issue(
                f"Ledger line reviews: {reviews} review flags on shareholder and sundry "
                "accounts have no line-level counterpart in Odoo (kept in the case attachment "
                f"{EXTRAS_NAME})."
            )

    # ----------------------------------------------------------- attachments
    def _attach_extras(self):
        """Supporting documents of the legacy analyses, and the data without an
        Odoo field, are attached to the case."""
        documents = (
            ("donation_evidence", "storage_path", "filename"),
            ("contrats_assurance", "storage_path", "filename"),
            ("charges_fin_associe", "convention_storage_path", "convention_filename"),
        )
        for table, key_field, name_field in documents:
            for row in self.tables[table]:
                case = self.cases.get(row.get("audit_case_id"))
                if not case or not row.get(key_field):
                    continue
                name = row.get(name_field) or "document"
                content = self._file(row[key_field], f"Case attachments: {case.name} / {name}")
                if content is not None:
                    self._attach(case, name, content)
        for legacy_case, sections in self.extras.items():
            case = self.cases.get(legacy_case)
            if not case or not sections:
                continue
            content = json.dumps(
                sections, indent=1, sort_keys=True, ensure_ascii=False, default=str
            ).encode()
            existing = self.env["ir.attachment"].search(
                [
                    ("res_model", "=", case._name),
                    ("res_id", "=", case.id),
                    ("name", "=", EXTRAS_NAME),
                ],
                limit=1,
            )
            if not existing:
                self._attach(case, EXTRAS_NAME, content, "application/json")
            elif existing.raw == content:
                self.report.count("Case attachments", "skipped")
            else:
                existing.raw = content
                self.report.count("Case attachments", "updated")

    def _final_notes(self):
        count = self.archive.count
        self.report.note(
            "Users: 'skipped' counts the legacy users matched by email to an existing Odoo "
            "user; 'created' counts the invitations sent. Passwords are not migrated."
        )
        self.report.note(
            f"Not imported: {count('control_runs')} control runs and "
            f"{count('control_findings')} findings of the legacy app. Run the controls again "
            "in Odoo (Audit > Run Controls)."
        )
        self.report.note(
            f"Not imported: {count('audit_logs')} entries of the legacy audit trail. They stay "
            "in the archive: keep it for the legal retention period."
        )
        self.report.note(
            "Not imported: reconciliation cache, AI reading cache of donation labels and "
            "pending invitations (recomputed or obsolete)."
        )
        skipped = [line.name for line in self.wizard.org_ids if not line.do_import]
        if skipped:
            self.report.note("Organisations left out on request: " + ", ".join(skipped) + ".")


class VerifiscaleLegacyImportWizard(models.TransientModel):
    """Import the archive of the legacy VerifiScale app (administrators only)."""

    _name = "verifiscale.legacy.import.wizard"
    _description = "Import Data from the Legacy VerifiScale App"

    archive = fields.Binary("Archive (.zip)", required=True, attachment=True)
    archive_name = fields.Char()
    step = fields.Selection(
        [("upload", "Archive"), ("mapping", "Companies"), ("done", "Result")],
        default="upload",
        required=True,
    )
    info = fields.Text("Archive Content", readonly=True)
    org_ids = fields.One2many("verifiscale.legacy.import.org", "wizard_id", string="Organisations")
    update_existing = fields.Boolean(
        "Update Records Already Imported",
        default=True,
        help="On a new run, records imported before take the values of the archive. "
        "Untick to only add what is missing.",
    )
    create_users = fields.Boolean(
        "Invite the Users Not Found",
        help="Legacy users without an Odoo account are invited by email, with their role "
        "and the target company only. Untick to get the list without creating anyone.",
    )
    result = fields.Html(readonly=True)
    result_text = fields.Text(readonly=True)

    @api.model
    def _check_admin(self):
        if not self.env.user.has_group("verifiscale.group_verifiscale_admin"):
            raise AccessError(
                self.env._("Only a VeriFiscale administrator can import legacy data.")
            )

    def _open_archive(self):
        self.ensure_one()
        content = base64.b64decode(self.with_context(bin_size=False).archive or b"")
        try:
            archive = LegacyArchive(content)
        except ValueError as exc:
            raise UserError(
                self.env._(
                    "This file is not an archive written by scripts/legacy_export.py (%(reason)s).",
                    reason=exc,
                )
            ) from exc
        if archive.manifest.get("version", 0) > ARCHIVE_VERSION:
            raise UserError(
                self.env._(
                    "This archive was written by a newer export script. Upgrade VeriFiscale first."
                )
            )
        return archive

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
            "name": self.env._("Import Legacy Data"),
        }

    def action_analyse(self):
        """Step 1 -> 2: list the organisations of the archive, to map to companies."""
        self.ensure_one()
        self._check_admin()
        archive = self._open_archive()
        counts = defaultdict(lambda: defaultdict(int))
        for table in ("taxpayers", "audit_cases", "users"):
            for row in archive.rows(table):
                counts[row.get("organization_id") or ""][table] += 1
        organisations = [
            (row["id"], row.get("name") or "?") for row in archive.rows("organizations")
        ]
        if counts.get(""):
            organisations.append(("", self.env._("(No organisation)")))
        lines = [
            (
                0,
                0,
                {
                    "legacy_ref": legacy_id or False,
                    "name": name,
                    "taxpayer_count": counts[legacy_id]["taxpayers"],
                    "case_count": counts[legacy_id]["audit_cases"],
                    "user_count": counts[legacy_id]["users"],
                    "do_import": bool(
                        counts[legacy_id]["taxpayers"] or counts[legacy_id]["audit_cases"]
                    ),
                    "company_id": self.env.company.id,
                },
            )
            for legacy_id, name in organisations
        ]
        manifest = archive.manifest
        files = manifest.get("files") or {}
        content = ", ".join(
            f"{archive.count(table)} {label}"
            for table, label in (
                ("taxpayers", "taxpayers"),
                ("audit_cases", "audit cases"),
                ("datasets", "datasets"),
                ("trial_balance_lines", "trial balance lines"),
                ("gl_lines", "ledger lines"),
                ("monthly_returns", "returns"),
                ("invoices", "invoices"),
            )
        )
        info = [
            f"Exported on {manifest.get('exported_at', '?')} from database "
            f"{manifest.get('database', '?')} (schema {manifest.get('alembic_version') or '?'}).",
            f"Content: {content}.",
            f"Uploaded files: {files.get('included', len(archive.files))} in the archive, "
            f"{files.get('missing', 0)} missing, {files.get('too_large', 0)} left out (size).",
            *(manifest.get("notes") or []),
        ]
        self.write({"org_ids": [(5, 0, 0), *lines], "step": "mapping", "info": "\n".join(info)})
        return self._reopen()

    def action_back(self):
        self.ensure_one()
        self.step = "upload"
        return self._reopen()

    def action_import(self):
        """Step 2 -> 3: import everything in one transaction and show the result."""
        self.ensure_one()
        self._check_admin()
        lines = self.org_ids.filtered("do_import")
        if not lines:
            raise UserError(self.env._("Select at least one organisation to import."))
        for line in lines:
            if not line.company_id:
                raise UserError(
                    self.env._("Choose the target company of %(name)s.", name=line.name)
                )
            if line.company_id not in self.env.user.company_ids:
                raise AccessError(
                    self.env._(
                        "You have no access to the company %(name)s.", name=line.company_id.name
                    )
                )
        # Every target company is active for the run, whatever the company switcher shows.
        targets = lines.company_id
        company_ids = targets.ids + [
            cid for cid in self.env.companies.ids if cid not in targets.ids
        ]
        wizard = self.with_context(allowed_company_ids=company_ids)
        report = LegacyImporter(wizard, wizard._open_archive()).run()
        created = ", ".join(
            f"{row['created']} {label.lower()}" for label, row in report.rows() if row["created"]
        )
        for company in targets:
            company_lines = lines.filtered(lambda ln, c=company: ln.company_id == c)
            self.env["verifiscale.audit.log"]._record(
                "import",
                company_lines[:1],
                f"Legacy import of {self.archive_name or 'archive'} "
                f"(organisations: {', '.join(company_lines.mapped('name'))}). "
                f"Created in all: {created or 'nothing'}. Not mapped: {len(report.issues)} items.",
            )
        _logger.info(
            "VeriFiscale legacy import by %s: %s items not mapped",
            self.env.user.login,
            len(report.issues),
        )
        self.write({"step": "done", "result": report.as_html(), "result_text": report.as_text()})
        return self._reopen()

    @api.model
    def _import_from_path(self, path, company=None, create_users=False, update_existing=True):
        """Run the import from ``odoo shell``, for an archive too large for the
        browser (see docs/DEPLOYMENT.md). Every organisation with data goes to
        ``company`` (default: the current company). Returns the wizard."""
        with open(path, "rb") as handle:
            content = handle.read()
        wizard = self.create(
            {
                "archive": base64.b64encode(content),
                "archive_name": os.path.basename(path),
                "create_users": create_users,
                "update_existing": update_existing,
            }
        )
        wizard.action_analyse()
        if company:
            wizard.org_ids.company_id = company
        wizard.action_import()
        return wizard


class VerifiscaleLegacyImportOrg(models.TransientModel):
    """One organisation of the legacy app and the company it is imported into."""

    _name = "verifiscale.legacy.import.org"
    _description = "Legacy Organisation to Import"

    wizard_id = fields.Many2one(
        "verifiscale.legacy.import.wizard", required=True, ondelete="cascade"
    )
    legacy_ref = fields.Char(readonly=True)
    name = fields.Char("Organisation", readonly=True)
    taxpayer_count = fields.Integer("Taxpayers", readonly=True)
    case_count = fields.Integer("Cases", readonly=True)
    user_count = fields.Integer("Users", readonly=True)
    do_import = fields.Boolean("Import", default=True)
    company_id = fields.Many2one("res.company", string="Target Company")
