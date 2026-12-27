import base64
import csv
import io

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from ..services import gl_reader

CASE_TYPES = [
    ("vgc", "VGC - General accounting audit"),
    ("vp", "VP - Targeted audit"),
    ("csp", "CSP - Desk audit"),
    ("ci", "CI - Unannounced check"),
    ("ct", "CT - Thematic audit"),
    ("ef", "EF - Tax investigation"),
]

# Status flow: (from_state, to_state, group required). Role split (spec A4,
# Q6, Q7) confirmed by the user on 2026-12-04.
STATES = [
    ("planning", "Planning"),
    ("fieldwork", "Fieldwork"),
    ("contradictory", "Contradictory"),
    ("report", "Report"),
    ("notified", "Notified"),
    ("closed", "Closed"),
]
TRANSITIONS = {
    "action_start_fieldwork": ("planning", "fieldwork", "verifiscale.group_verifiscale_auditor"),
    "action_to_contradictory": (
        "fieldwork",
        "contradictory",
        "verifiscale.group_verifiscale_brigade_chief",
    ),
    "action_to_report": ("contradictory", "report", "verifiscale.group_verifiscale_brigade_chief"),
    "action_notify": ("report", "notified", "verifiscale.group_verifiscale_brigade_chief"),
    "action_close": ("notified", "closed", "verifiscale.group_verifiscale_brigade_chief"),
}

# Assigning a case (auditors, brigade) is reserved to brigade chiefs and admins
# (story 16). Confirmed with the role split on 2026-12-04.
ASSIGNMENT_FIELDS = {"auditor_ids", "brigade_id"}

# The LPF procedure dates, in the order they must occur (same steps as the
# current VerifiScale app: avis, début et fin d'intervention, notification de
# redressement, réponse du contribuable, notification définitive).
LPF_DATES = [
    "date_notice",
    "date_fieldwork_start",
    "date_fieldwork_end",
    "date_reassessment",
    "date_taxpayer_reply",
    "date_final_notice",
]


class VerifiscaleAuditCase(models.Model):
    _name = "verifiscale.audit.case"
    _description = "Audit Case"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(
        "Reference", required=True, readonly=True, copy=False, default="/", index=True
    )
    taxpayer_id = fields.Many2one(
        "verifiscale.taxpayer",
        required=True,
        tracking=True,
        index=True,
        check_company=True,
        ondelete="restrict",
    )
    taxpayer_niu = fields.Char(related="taxpayer_id.niu", string="NIU")
    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company
    )
    case_type = fields.Selection(CASE_TYPES, string="Case Type", required=True, tracking=True)
    state = fields.Selection(
        STATES,
        default="planning",
        required=True,
        readonly=True,
        tracking=True,
        copy=False,
        index=True,
        group_expand=True,
    )
    risk_level = fields.Selection(
        [("low", "Low"), ("medium", "Medium"), ("high", "High")],
        string="Risk Level",
        tracking=True,
    )
    year_from = fields.Integer(
        "From Fiscal Year",
        required=True,
        default=lambda self: fields.Date.today().year - 1,
        aggregator=False,
    )
    year_to = fields.Integer(
        "To Fiscal Year",
        required=True,
        default=lambda self: fields.Date.today().year - 1,
        aggregator=False,
    )
    fiscal_years = fields.Char(compute="_compute_fiscal_years")
    lpf_procedure = fields.Boolean(related="company_id.verifiscale_lpf_procedure")
    brigade_id = fields.Many2one(
        "verifiscale.brigade", string="Team", tracking=True, check_company=True, index=True
    )
    auditor_ids = fields.Many2many(
        "res.users",
        "verifiscale_case_auditor_rel",
        "case_id",
        "user_id",
        string="Auditors",
        check_company=True,
        domain="[('share', '=', False)]",
    )
    # LPF procedure (see LPF_DATES for the required order)
    date_notice = fields.Date(
        "Audit Notice", tracking=True, help="Avis de vérification sent to the taxpayer."
    )
    date_fieldwork_start = fields.Date("Fieldwork Start", tracking=True)
    date_fieldwork_end = fields.Date("Fieldwork End", tracking=True)
    date_reassessment = fields.Date(
        "Reassessment Notice", tracking=True, help="Notification de redressement."
    )
    date_taxpayer_reply = fields.Date(
        "Taxpayer Reply", tracking=True, help="Réponse du contribuable to the reassessment."
    )
    date_final_notice = fields.Date("Final Notice", tracking=True, help="Notification définitive.")
    can_assign = fields.Boolean(compute="_compute_can_assign")
    lpf_progress = fields.Integer("LPF Steps Done", compute="_compute_lpf_progress")
    notes = fields.Html()
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app
    dataset_ids = fields.One2many("verifiscale.dataset", "case_id", string="Datasets")
    dataset_count = fields.Integer(compute="_compute_dataset_count")
    gl_available = fields.Boolean(compute="_compute_gl_available")
    control_run_ids = fields.One2many("verifiscale.control.run", "case_id", string="Control Runs")
    finding_ids = fields.One2many("verifiscale.control.finding", "case_id", string="All Findings")
    is_analysis_ids = fields.One2many("verifiscale.is.analysis", "case_id", string="IS Analyses")
    tax_return_ids = fields.One2many("verifiscale.tax.return", "case_id", string="Returns")
    payment_proof_ids = fields.One2many(
        "verifiscale.payment.proof", "case_id", string="Payment Proofs"
    )
    reconciliation_ids = fields.One2many(
        "verifiscale.reconciliation", "case_id", string="Reconciliations"
    )
    supplier_invoice_ids = fields.One2many(
        "verifiscale.supplier.invoice", "case_id", string="Supplier Invoices"
    )
    invoice_issue_count = fields.Integer(compute="_compute_invoice_issue_count")
    is_add_back_total = fields.Float(
        "IS Add-backs", compute="_compute_is_add_back_total", digits=(16, 0)
    )
    current_finding_ids = fields.Many2many(
        "verifiscale.control.finding",
        compute="_compute_current_findings",
        string="Findings",
        help="Findings of the latest control run plus invoice checks.",
    )
    finding_count = fields.Integer(compute="_compute_current_findings")
    total_impact = fields.Float("Impact (XAF)", compute="_compute_current_findings", digits=(16, 0))

    # ------------------------------------------------------------------ computes
    @api.depends_context("uid")
    def _compute_can_assign(self):
        can = self.env.user.has_group("verifiscale.group_verifiscale_brigade_chief")
        for case in self:
            case.can_assign = can

    @api.depends("control_run_ids", "finding_ids.impact", "finding_ids.verdict")
    def _compute_current_findings(self):
        for case in self:
            latest = case.control_run_ids[:1]
            findings = case.finding_ids.filtered(
                lambda f, run=latest: f.source != "control" or f.run_id == run
            )
            case.current_finding_ids = findings
            case.finding_count = len(findings)
            case.total_impact = sum(
                findings.filtered(lambda f: f.verdict != "dismissed").mapped("impact")
            )

    @api.depends("is_analysis_ids.total_add_back")
    def _compute_is_add_back_total(self):
        for case in self:
            case.is_add_back_total = sum(case.is_analysis_ids.mapped("total_add_back"))

    @api.depends("supplier_invoice_ids.check_state")
    def _compute_invoice_issue_count(self):
        for case in self:
            case.invoice_issue_count = len(
                case.supplier_invoice_ids.filtered(lambda i: i.check_state == "issues")
            )

    def _is_add_backs_by_year(self):
        """IS add-backs per fiscal year (from the IS analyses), used by control C01."""
        self.ensure_one()
        totals = {}
        for analysis in self.is_analysis_ids:
            totals[analysis.fiscal_year] = (
                totals.get(analysis.fiscal_year, 0.0) + analysis.total_add_back
            )
        return totals

    @api.depends("company_id")
    def _compute_gl_available(self):
        for case in self:
            case.gl_available = gl_reader.gl_allowed(self.env, case.company_id)

    @api.depends("dataset_ids.state")
    def _compute_dataset_count(self):
        for case in self:
            case.dataset_count = len(case.dataset_ids.filtered(lambda d: d.state != "replaced"))

    @api.depends("year_from", "year_to")
    def _compute_fiscal_years(self):
        for case in self:
            if case.year_from == case.year_to:
                case.fiscal_years = str(case.year_from or "")
            else:
                case.fiscal_years = f"{case.year_from}–{case.year_to}"

    @api.depends(*LPF_DATES)
    def _compute_lpf_progress(self):
        for case in self:
            case.lpf_progress = sum(1 for f in LPF_DATES if case[f])

    @api.depends("name", "taxpayer_id.name")
    def _compute_display_name(self):
        for case in self:
            case.display_name = (
                f"{case.name} - {case.taxpayer_id.name}" if case.taxpayer_id else case.name
            )

    # --------------------------------------------------------------- constraints
    @api.constrains("year_from", "year_to")
    def _check_years(self):
        for case in self:
            if case.year_from > case.year_to:
                raise ValidationError(
                    self.env._("The first fiscal year must not be after the last one.")
                )
            if not 1990 <= case.year_from <= 2100:
                raise ValidationError(self.env._("Enter a valid fiscal year."))

    @api.constrains(*LPF_DATES)
    def _check_lpf_order(self):
        labels = {f: self._fields[f].get_description(self.env)["string"] for f in LPF_DATES}
        for case in self:
            filled = [(f, case[f]) for f in LPF_DATES if case[f]]
            for (f1, d1), (f2, d2) in zip(filled, filled[1:], strict=False):
                if d2 < d1:
                    raise ValidationError(
                        self.env._(
                            "%(later)s cannot be before %(earlier)s.",
                            later=labels[f2],
                            earlier=labels[f1],
                        )
                    )

    # ---------------------------------------------------------------------- CRUD
    @api.model
    def _next_reference(self, company):
        """CAS-YYYY-NNNN, numbered per company and restarting each year."""
        Sequence = self.env["ir.sequence"].sudo()
        code = "verifiscale.audit.case"
        sequence = Sequence.search([("code", "=", code), ("company_id", "=", company.id)], limit=1)
        if not sequence:
            sequence = Sequence.create(
                {
                    "name": f"Audit case reference ({company.name})",
                    "code": code,
                    "company_id": company.id,
                    "prefix": "CAS-%(range_year)s-",
                    "padding": 4,
                    "use_date_range": True,
                }
            )
        return sequence.with_company(company).next_by_id()

    @api.model_create_multi
    def create(self, vals_list):
        user = self.env.user
        is_auditor = user.has_group("verifiscale.group_verifiscale_auditor")
        for vals in vals_list:
            company = self.env["res.company"].browse(vals.get("company_id") or self.env.company.id)
            if vals.get("name", "/") == "/":
                vals["name"] = self._next_reference(company)
        cases = super().create(vals_list)
        if is_auditor:
            # The creator is assigned unless auditors were chosen explicitly.
            cases.filtered(lambda c: not c.auditor_ids).with_context(
                verifiscale_self_assign=True
            ).auditor_ids = [(4, user.id)]
        self.env["verifiscale.audit.log"]._record("create", cases)
        return cases

    def write(self, vals):
        if "state" in vals and not self.env.context.get("verifiscale_state_change"):
            raise UserError(self.env._("Use the status buttons to change a case's status."))
        if (
            ASSIGNMENT_FIELDS & set(vals)
            and not self.env.context.get("verifiscale_self_assign")
            and not self.env.su
            and not self.env.user.has_group("verifiscale.group_verifiscale_brigade_chief")
        ):
            raise AccessError(self.env._("Only a team lead can assign or reassign a case."))
        return super().write(vals)

    def unlink(self):
        self.env["verifiscale.audit.log"]._record("delete", self)
        return super().unlink()

    # ------------------------------------------------------------- status flow
    def _change_state(self, method):
        from_state, to_state, group = TRANSITIONS[method]
        if not self.env.user.has_group(group):
            raise AccessError(self.env._("You are not allowed to perform this status change."))
        for case in self:
            if case.state != from_state:
                raise UserError(
                    self.env._(
                        "Case %(case)s must be in status %(state)s for this action.",
                        case=case.name,
                        state=dict(STATES)[from_state],
                    )
                )
        self._apply_state(to_state)
        return True

    def _apply_state(self, to_state):
        old = {case: dict(STATES)[case.state] for case in self}
        self.with_context(verifiscale_state_change=True).write({"state": to_state})
        new_label = dict(STATES)[to_state]
        for case in self:
            self.env["verifiscale.audit.log"]._record("state", case, f"{old[case]} → {new_label}")

    def action_start_fieldwork(self):
        return self._change_state("action_start_fieldwork")

    def action_to_contradictory(self):
        return self._change_state("action_to_contradictory")

    def action_to_report(self):
        return self._change_state("action_to_report")

    def action_notify(self):
        return self._change_state("action_notify")

    def action_close(self):
        return self._change_state("action_close")

    def action_import_file(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "verifiscale.action_verifiscale_import_wizard"
        )
        action["context"] = {"default_case_id": self.id, "default_fiscal_year": self.year_to}
        return action

    def action_run_controls(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "verifiscale.control.run.wizard",
            "view_mode": "form",
            "target": "new",
            "name": self.env._("Run Controls"),
            "context": {"default_case_id": self.id},
        }

    def action_compute_is_analyses(self):
        self.ensure_one()
        analyses = self.env["verifiscale.is.analysis"]._compute_for_case(self)
        if not analyses:
            raise UserError(
                self.env._(
                    "Nothing to analyse: import a general ledger, trial balance or "
                    "fixed-asset register first."
                )
            )
        return True

    def action_run_reconciliations(self):
        self.ensure_one()
        if not self.env["verifiscale.reconciliation"]._run_for_case(self):
            raise UserError(
                self.env._("Nothing to reconcile: import a trial balance or a ledger first.")
            )
        return True

    def action_view_findings(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "verifiscale.action_verifiscale_finding"
        )
        action["domain"] = [("id", "in", self.current_finding_ids.ids)]
        action["context"] = {"search_default_group_severity": 1}
        return action

    def action_pull_gl(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "verifiscale.action_verifiscale_gl_pull_wizard"
        )
        action["context"] = {"default_case_id": self.id, "default_fiscal_year": self.year_to}
        return action

    def action_reset_to_planning(self):
        if not self.env.user.has_group("verifiscale.group_verifiscale_admin"):
            raise AccessError(self.env._("Only a VeriFiscale administrator can reopen a case."))
        self._apply_state("planning")
        return True

    # ------------------------------------------------------------------ exports
    def _report_findings(self):
        """Findings shown in the report: current ones, not dismissed, worst first."""
        self.ensure_one()
        return self.current_finding_ids.filtered(lambda f: f.verdict != "dismissed").sorted(
            lambda f: (-f.severity_rank, f.category, f.code, -f.impact)
        )

    def _report_summary(self):
        """Count and impact per severity, worst first, for the report."""
        self.ensure_one()
        labels = dict(self.env["verifiscale.control.finding"]._fields["severity"].selection)
        rows = {}
        for finding in self._report_findings():
            row = rows.setdefault(
                finding.severity,
                {"label": labels.get(finding.severity), "count": 0, "impact": 0.0},
            )
            row["count"] += 1
            row["impact"] += finding.impact
        return list(rows.values())

    def action_print_report(self):
        """Consolidated findings report (PDF). Logged as an export."""
        self.ensure_one()
        self.check_access("read")
        self.env["verifiscale.audit.log"]._record("export", self, "Findings report (PDF)")
        return self.env.ref("verifiscale.action_report_verifiscale_case").report_action(self)

    def _donations_csv(self):
        self.ensure_one()
        lines = self.is_analysis_ids.filtered(lambda a: a.kind == "donations").line_ids
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";")
        writer.writerow(
            [
                "Fiscal year",
                "Date",
                "Account",
                "Donee",
                "Label",
                "Amount",
                "Verdict",
                "Add-back",
                "Note",
                "Override reason",
            ]
        )
        verdicts = dict(lines._fields["final_verdict"].selection)
        for line in lines.sorted(lambda ln: (ln.fiscal_year, ln.date or fields.Date.today())):
            writer.writerow(
                [
                    line.fiscal_year,
                    line.date or "",
                    line.account_code or "",
                    line.partner or "",
                    line.label or "",
                    f"{line.amount:.0f}",
                    verdicts.get(line.final_verdict, ""),
                    f"{line.final_add_back:.0f}",
                    line.note or "",
                    line.override_reason or "",
                ]
            )
        # BOM so that Excel opens the accents correctly.
        return "﻿" + out.getvalue(), len(lines)

    def action_export_donations(self):
        """Donations CSV from the IS donations analysis. Logged as an export."""
        self.ensure_one()
        self.check_access("read")
        content, count = self._donations_csv()
        if not count:
            raise UserError(self.env._("No donations to export: compute the IS analyses first."))
        filename = f"{self.name}_donations.csv".replace("/", "-")
        attachment = self.env["ir.attachment"].create(
            {
                "name": filename,
                "datas": base64.b64encode(content.encode("utf-8")),
                "mimetype": "text/csv",
                "res_model": self._name,
                "res_id": self.id,
            }
        )
        self.env["verifiscale.audit.log"]._record("export", self, f"Donations CSV ({count} lines)")
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
        }
