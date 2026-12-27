from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..engine import is_analyses
from ..services import controls_runner

VERDICTS = [("ok", "Deductible"), ("add_back", "Add back"), ("review", "To review")]


class VerifiscaleIsAnalysis(models.Model):
    """One IS analysis (kind × fiscal year) of a case, with its lines."""

    _name = "verifiscale.is.analysis"
    _description = "IS Analysis"
    _order = "fiscal_year desc, kind"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    case_id = fields.Many2one(
        "verifiscale.audit.case", required=True, index=True, ondelete="cascade", check_company=True
    )
    company_id = fields.Many2one(related="case_id.company_id", store=True, index=True)
    kind = fields.Selection(is_analyses.KINDS, required=True)
    fiscal_year = fields.Integer(aggregator=False, required=True)
    line_ids = fields.One2many("verifiscale.is.analysis.line", "analysis_id")
    line_count = fields.Integer(compute="_compute_totals", store=True)
    total_amount = fields.Float("Amount", compute="_compute_totals", store=True, digits=(16, 0))
    total_add_back = fields.Float(
        "Amount to Add Back", compute="_compute_totals", store=True, digits=(16, 0)
    )
    review_count = fields.Integer("To Review", compute="_compute_totals", store=True)
    override_count = fields.Integer("Overrides", compute="_compute_totals", store=True)
    computed_on = fields.Datetime(readonly=True)

    _case_kind_year_uniq = models.Constraint(
        "UNIQUE(case_id, kind, fiscal_year)", "This analysis already exists for the case and year."
    )

    @api.depends("kind", "fiscal_year")
    def _compute_name(self):
        labels = dict(is_analyses.KINDS)
        for rec in self:
            rec.name = f"{labels.get(rec.kind, '')} {rec.fiscal_year or ''}"

    @api.depends(
        "line_ids.amount", "line_ids.final_add_back", "line_ids.final_verdict", "line_ids.override"
    )
    def _compute_totals(self):
        for rec in self:
            rec.line_count = len(rec.line_ids)
            rec.total_amount = sum(rec.line_ids.mapped("amount"))
            rec.total_add_back = sum(rec.line_ids.mapped("final_add_back"))
            rec.review_count = len(
                rec.line_ids.filtered(lambda line: line.final_verdict == "review")
            )
            rec.override_count = len(rec.line_ids.filtered("override"))

    @api.model
    def _compute_for_case(self, case, kinds=None):
        """(Re)compute the analyses of ``case``. Overrides are kept for lines
        whose key is unchanged; other lines are replaced."""
        case.check_access("write")
        data = controls_runner.build_case_data(case, add_backs={})
        controls_runner.add_registries(self.env, data)
        analyses = self.browse()
        for year in data.years:
            for kind, _label in is_analyses.KINDS:
                if kinds and kind not in kinds:
                    continue
                proposed = is_analyses.analyse(data, kind, year)
                analysis = self.search(
                    [("case_id", "=", case.id), ("kind", "=", kind), ("fiscal_year", "=", year)]
                )
                if not proposed and not analysis:
                    continue
                if not analysis:
                    analysis = self.create({"case_id": case.id, "kind": kind, "fiscal_year": year})
                analysis._apply_lines(proposed)
                analyses |= analysis
        return analyses

    def _apply_lines(self, proposed):
        self.ensure_one()
        Line = self.env["verifiscale.is.analysis.line"]
        existing = {line.key: line for line in self.line_ids}
        keep = Line.browse()
        to_create = []
        for vals in proposed:
            values = {
                "date": vals["date"] or False,
                "account_code": vals["account_code"],
                "label": vals["label"],
                "partner": vals["partner"],
                "amount": vals["amount"],
                "computed_verdict": vals["verdict"],
                "computed_add_back": vals["add_back"],
                "note": vals["note"],
            }
            line = existing.pop(vals["key"], None)
            if line and line not in keep:
                line.with_context(verifiscale_recompute=True).write(values)
                keep |= line
            else:
                to_create.append({**values, "analysis_id": self.id, "key": vals["key"]})
        stale = Line.browse([line.id for line in existing.values()])
        stale.with_context(verifiscale_recompute=True).unlink()
        Line.create(to_create)
        self.computed_on = fields.Datetime.now()

    def action_recompute(self):
        for rec in self:
            self._compute_for_case(rec.case_id, kinds=[rec.kind])
        return True


class VerifiscaleIsAnalysisLine(models.Model):
    _name = "verifiscale.is.analysis.line"
    _description = "IS Analysis Line"
    _order = "date, id"
    _check_company_auto = True

    analysis_id = fields.Many2one(
        "verifiscale.is.analysis", required=True, index=True, ondelete="cascade"
    )
    case_id = fields.Many2one(related="analysis_id.case_id", store=True, index=True)
    company_id = fields.Many2one(related="analysis_id.company_id", store=True, index=True)
    kind = fields.Selection(related="analysis_id.kind", store=True)
    fiscal_year = fields.Integer(aggregator=False, related="analysis_id.fiscal_year", store=True)
    key = fields.Char(required=True, index=True, readonly=True)
    date = fields.Date(readonly=True)
    account_code = fields.Char(readonly=True)
    label = fields.Char(readonly=True)
    partner = fields.Char(readonly=True)
    amount = fields.Float(readonly=True, digits=(16, 0))
    computed_verdict = fields.Selection(VERDICTS, string="Proposed Verdict", readonly=True)
    computed_add_back = fields.Float("Proposed Add-back", readonly=True, digits=(16, 0))
    note = fields.Char(readonly=True)
    override = fields.Boolean()
    override_verdict = fields.Selection(VERDICTS, string="Auditor Verdict")
    override_add_back = fields.Float("Auditor Add-back", digits=(16, 0))
    override_reason = fields.Char("Reason")
    overridden_by = fields.Many2one("res.users", readonly=True)
    final_verdict = fields.Selection(
        VERDICTS, string="Verdict", compute="_compute_final", store=True
    )
    final_add_back = fields.Float("Add-back", compute="_compute_final", store=True, digits=(16, 0))

    @api.depends(
        "override", "override_verdict", "override_add_back", "computed_verdict", "computed_add_back"
    )
    def _compute_final(self):
        for line in self:
            if line.override:
                line.final_verdict = line.override_verdict or line.computed_verdict
                if line.final_verdict == "ok":
                    line.final_add_back = 0.0
                else:
                    line.final_add_back = line.override_add_back
            else:
                line.final_verdict = line.computed_verdict
                line.final_add_back = line.computed_add_back

    @api.onchange("override")
    def _onchange_override(self):
        if self.override and not self.override_verdict:
            self.override_verdict = self.computed_verdict
            self.override_add_back = self.computed_add_back

    @api.onchange("override_verdict")
    def _onchange_override_verdict(self):
        if self.override_verdict == "add_back" and not self.override_add_back:
            self.override_add_back = self.amount
        elif self.override_verdict == "ok":
            self.override_add_back = 0.0

    @api.constrains("override", "override_reason", "override_add_back", "amount")
    def _check_override(self):
        for line in self:
            if line.override and not (line.override_reason or "").strip():
                raise ValidationError(self.env._("Give a reason for each override."))
            if line.override and line.override_add_back < 0:
                raise ValidationError(self.env._("The add-back cannot be negative."))

    OVERRIDE_FIELDS = ("override", "override_verdict", "override_add_back", "override_reason")

    def write(self, vals):
        if self.env.context.get("verifiscale_recompute"):
            return super().write(vals)
        protected = set(vals) - set(self.OVERRIDE_FIELDS)
        if protected:
            raise UserError(self.env._("Only the auditor verdict fields can be changed."))
        if set(vals) & set(self.OVERRIDE_FIELDS):
            vals = {**vals, "overridden_by": self.env.uid if vals.get("override", True) else False}
        res = super(VerifiscaleIsAnalysisLine, self.with_context(verifiscale_recompute=True)).write(
            vals
        )
        for line in self:
            description = f"{line.analysis_id.name} / {line.label}: " + (
                f"{line.final_verdict}, {line.final_add_back:,.0f} ({line.override_reason})"
                if line.override
                else "override removed"
            )
            self.env["verifiscale.audit.log"]._record("override", line.case_id, description)
        return res

    def unlink(self):
        if not self.env.context.get("verifiscale_recompute") and not self.env.user.has_group(
            "verifiscale.group_verifiscale_admin"
        ):
            raise UserError(self.env._("Lines are removed by recomputing the analysis."))
        return super().unlink()
