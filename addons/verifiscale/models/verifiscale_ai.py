import base64

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.modules import module

from ..services import ai_reader


class VerifiscaleAIMixin(models.AbstractModel):
    """Optional AI pre-filling. Without AI the same records are filled by hand."""

    _name = "verifiscale.ai.mixin"
    _description = "VeriFiscale AI Reading"

    ai_available = fields.Boolean(compute="_compute_ai_available")

    @api.depends_context("uid")
    def _compute_ai_available(self):
        available = ai_reader.available(self.env)
        for rec in self:
            rec.ai_available = available

    def _ai_call(self, func, *args, description="", log_records=None):
        """Call an ai_reader task, turn its errors into user errors and log it."""
        log_records = self if log_records is None else log_records
        try:
            result = func(self.env, *args)
        except ai_reader.AIError as exc:
            self._ai_log_failure(log_records, f"{description}: failed ({exc})")
            raise UserError(str(exc)) from exc
        self.env["verifiscale.audit.log"]._record("ai", log_records, description)
        return result

    def _ai_log_failure(self, records, description):
        """The user error rolls the request back: log the failure on its own cursor.

        Under tests the records only exist in the test transaction, so log there.
        """
        if module.current_test:
            self.env["verifiscale.audit.log"]._record("ai", records, description)
            return
        with self.env.registry.cursor() as cr:
            env = self.env(cr=cr)
            env["verifiscale.audit.log"]._record("ai", records.with_env(env), description)

    def _ai_file(self):
        self.ensure_one()
        rec = self.with_context(bin_size=False)
        if not rec.file:
            raise UserError(self.env._("Attach the document first."))
        return base64.b64decode(rec.file), rec.filename or ""

    def _ai_values(self, answer, spec):
        """Keep the non-empty answers, converted by ``spec`` {field: kind}."""
        vals = {}
        for name, kind in spec.items():
            value = answer.get(name)
            if kind == "date":
                value = ai_reader.clean_date(value)
            elif kind == "number":
                value = float(value or 0.0)
            elif kind == "selection":
                options = dict(self._fields[name]._description_selection(self.env))
                value = value if value in options else False
            else:
                value = (value or "").strip()
            if value:
                vals[name] = value
        return vals
