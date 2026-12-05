from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..engine import core
from ..services import controls_runner
from .verifiscale_control import CATEGORY_SELECTION, SEVERITY_ORDER, SEVERITY_SELECTION


class VerifiscaleControlRun(models.Model):
    """One execution of the controls on a case. Runs are kept to compare over time."""

    _name = "verifiscale.control.run"
    _description = "Control Run"
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="case_id.company_id", store=True, index=True)
    categories = fields.Char(required=True, help="Categories run, e.g. A,B,C")
    user_id = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    date = fields.Datetime(default=fields.Datetime.now, readonly=True)
    finding_ids = fields.One2many("verifiscale.control.finding", "run_id")
    finding_count = fields.Integer(compute="_compute_totals", store=True)
    total_impact = fields.Float(
        "Impact (XAF)", compute="_compute_totals", store=True, digits=(16, 0)
    )
    skipped = fields.Char("Skipped (no data)", readonly=True)
    is_latest = fields.Boolean(compute="_compute_is_latest")

    @api.depends("case_id.name", "date")
    def _compute_name(self):
        for run in self:
            run.name = f"{run.case_id.name or ''} · {fields.Datetime.to_string(run.date) or ''}"

    @api.depends("finding_ids.impact")
    def _compute_totals(self):
        for run in self:
            run.finding_count = len(run.finding_ids)
            run.total_impact = sum(run.finding_ids.mapped("impact"))

    @api.depends("case_id.control_run_ids")
    def _compute_is_latest(self):
        for run in self:
            run.is_latest = run == run.case_id.control_run_ids[:1]

    @api.model
    def _execute(self, case, categories):
        """Run the engine on ``case`` and store the run and its findings."""
        case.check_access("write")
        if not case.lpf_procedure:
            # the company does not follow the LPF procedure: no H controls
            categories = [c for c in categories if c != "H"]
        if not categories:
            raise UserError(self.env._("Choose at least one category."))
        results, skipped = controls_runner.run_controls(case, categories)
        controls = {
            c.code: c
            for c in self.env["verifiscale.control"].with_context(active_test=False).search([])
        }
        run = self.create(
            {
                "case_id": case.id,
                "categories": ",".join(sorted(categories)),
                "skipped": ", ".join(skipped) or False,
            }
        )
        vals = []
        for res in results:
            engine = core.REGISTRY[res["code"]]
            ctl = controls.get(core.base_code(res["code"]))
            vals.append(
                {
                    "run_id": run.id,
                    "case_id": case.id,
                    "control_id": ctl.id if ctl else False,
                    "code": res["code"],
                    "category": res["code"][0],
                    "name": engine.title,
                    "legal_ref": engine.legal_ref,
                    "severity": res["severity"],
                    "evidence": res["evidence"],
                    "impact": res["impact"],
                    "base": res["base"],
                    "account_code": res["account_code"] or False,
                    "fiscal_year": res["fiscal_year"] or False,
                }
            )
        self.env["verifiscale.control.finding"].create(vals)
        self.env["verifiscale.audit.log"]._record(
            "run",
            case,
            self.env._(
                "Categories %(cats)s: %(count)s finding(s), impact %(impact)s XAF",
                cats=run.categories,
                count=run.finding_count,
                impact=f"{run.total_impact:,.0f}",
            ),
        )
        return run

    def action_view_findings(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "verifiscale.action_verifiscale_finding"
        )
        action["domain"] = [("run_id", "=", self.id)]
        action["context"] = {"search_default_group_severity": 1}
        return action


class VerifiscaleControlFinding(models.Model):
    _name = "verifiscale.control.finding"
    _description = "Finding"
    _inherit = ["mail.thread"]
    _order = "severity_rank desc, code, id"
    _check_company_auto = True

    run_id = fields.Many2one("verifiscale.control.run", index=True, ondelete="cascade")
    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="case_id.company_id", store=True, index=True)
    taxpayer_id = fields.Many2one(related="case_id.taxpayer_id", store=True)
    control_id = fields.Many2one("verifiscale.control", ondelete="set null")
    code = fields.Char(required=True, index=True)
    category = fields.Selection(CATEGORY_SELECTION, required=True)
    name = fields.Char("Title", required=True)
    legal_ref = fields.Char("Legal Reference")
    severity = fields.Selection(SEVERITY_SELECTION, required=True, tracking=True)
    severity_rank = fields.Integer(compute="_compute_severity_rank", store=True)
    evidence = fields.Text()
    account_code = fields.Char()
    fiscal_year = fields.Integer(aggregator=False, index=True)
    base = fields.Float("Base (XAF)", digits=(16, 0))
    impact = fields.Float("Impact (XAF)", digits=(16, 0), tracking=True)
    source = fields.Selection(
        [("control", "Control run"), ("invoice", "Invoice check")],
        default="control",
        required=True,
    )
    verdict = fields.Selection(
        [("pending", "To review"), ("confirmed", "Confirmed"), ("dismissed", "Dismissed")],
        default="pending",
        required=True,
        index=True,
        tracking=True,
    )
    verdict_reason = fields.Text(tracking=True)
    verdict_user_id = fields.Many2one("res.users", readonly=True, tracking=True)
    validated = fields.Boolean(readonly=True, tracking=True)
    validated_by = fields.Many2one("res.users", readonly=True, tracking=True)

    @api.depends("severity")
    def _compute_severity_rank(self):
        for rec in self:
            rec.severity_rank = SEVERITY_ORDER.get(rec.severity, 0)

    @api.depends("code", "name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = f"{rec.code} {rec.name}"

    def write(self, vals):
        if vals.get("validated") and not self.env.context.get("verifiscale_validate"):
            raise AccessError(self.env._("Use the Validate button to validate verdicts."))
        return super().write(vals)

    def _set_verdict(self, verdict, reason):
        if verdict == "dismissed" and not reason:
            raise UserError(self.env._("Give a reason to dismiss a finding."))
        self.write(
            {
                "verdict": verdict,
                "verdict_reason": reason,
                "verdict_user_id": self.env.uid,
                "validated": False,
                "validated_by": False,
            }
        )
        self.env["verifiscale.audit.log"]._record(
            "override", self, f"{verdict}: {reason or ''}".strip()
        )

    def action_confirm(self):
        self._set_verdict("confirmed", self.verdict_reason)

    def action_dismiss(self):
        for rec in self:
            rec._set_verdict("dismissed", rec.verdict_reason)

    def action_reset(self):
        self._set_verdict("pending", False)

    def action_validate(self):
        """Supervisor validation of the auditor's verdict (spec A4, confirmed)."""
        if not self.env.user.has_group("verifiscale.group_verifiscale_supervisor"):
            raise AccessError(self.env._("Only a supervisor can validate verdicts."))
        if any(rec.verdict == "pending" for rec in self):
            raise UserError(self.env._("Set a verdict before validating."))
        self.with_context(verifiscale_validate=True).write(
            {"validated": True, "validated_by": self.env.uid}
        )
        self.env["verifiscale.audit.log"]._record("validate", self)
