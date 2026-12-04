from odoo import api, fields, models

from ..engine import core

SEVERITY_SELECTION = [
    ("info", "Info"),
    ("low", "Low"),
    ("medium", "Medium"),
    ("high", "High"),
    ("critical", "Critical"),
]
SEVERITY_ORDER = {key: i for i, (key, _label) in enumerate(SEVERITY_SELECTION)}
CATEGORY_SELECTION = [
    ("A", "A - SYSCOHADA integrity"),
    ("B", "B - Valuation and SIG"),
    ("C", "C - Corporate income tax (IS)"),
    ("D", "D - VAT (TVA)"),
    ("E", "E"),
    ("G", "G"),
    ("H", "H - LPF procedure"),
    ("I", "I"),
]


class VerifiscaleControl(models.Model):
    """Control catalogue, shared by all companies.

    Implemented controls are synchronised from the engine registry on install
    and upgrade; catalogue entries not built yet can be added with
    ``implemented = False`` (spec: 143 entries).
    """

    _name = "verifiscale.control"
    _description = "Control"
    _order = "code"
    _rec_names_search = ["code", "name"]

    code = fields.Char(required=True, index=True)
    name = fields.Char("Title", required=True, translate=True)
    category = fields.Selection(CATEGORY_SELECTION, required=True)
    legal_ref = fields.Char("Legal Reference")
    severity = fields.Selection(SEVERITY_SELECTION, required=True, default="medium")
    description = fields.Text(translate=True)
    implemented = fields.Boolean(readonly=True)
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint("UNIQUE(code)", "A control with this code already exists.")

    @api.depends("code", "name")
    def _compute_display_name(self):
        for ctl in self:
            ctl.display_name = f"{ctl.code} {ctl.name}"

    @api.model
    def _sync_catalogue(self):
        """Create or update one record per control registered in the engine."""
        existing = {c.code: c for c in self.with_context(active_test=False).search([])}
        for code, ctl in core.REGISTRY.items():
            vals = {
                "code": code,
                "name": ctl.title,
                "category": ctl.category,
                "legal_ref": ctl.legal_ref,
                "severity": ctl.severity,
                "description": (ctl.func.__doc__ or "").strip() or False,
                "implemented": True,
            }
            if code in existing:
                existing[code].write(vals)
            else:
                self.create(vals)
        stale = [c for code, c in existing.items() if code not in core.REGISTRY and c.implemented]
        for ctl in stale:
            ctl.implemented = False
