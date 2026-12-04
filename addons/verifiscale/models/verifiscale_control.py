import json

from odoo import api, fields, models
from odoo.tools import file_open

from ..engine import core

SEVERITY_SELECTION = [
    ("info", "Info"),
    ("low", "Low"),
    ("medium", "Medium"),
    ("high", "High"),
    ("critical", "Critical"),
]
SEVERITY_ORDER = {key: i for i, (key, _label) in enumerate(SEVERITY_SELECTION)}
CATEGORY_SELECTION = [(key, f"{key} - {label}") for key, label in core.CATEGORIES.items()]
# Catalogue severities (current VerifiScale app) → ours
CATALOGUE_SEVERITY = {"BLOCKING": "critical", "HIGH": "high", "MEDIUM": "medium", "LOW": "low"}
CATALOGUE_FILE = "verifiscale/data/controls_catalog.json"


def load_catalogue():
    """The 143 catalogue entries, as dicts, in catalogue order."""
    with file_open(CATALOGUE_FILE, "rb") as f:
        catalogue = json.load(f)
    return [ctl for cat in catalogue["categories"] for ctl in cat["controls"]]


def _describe(ctl):
    doc = " ".join((ctl.func.__doc__ or "").split())
    return f"{ctl.code} {ctl.title}" + (f": {doc}" if doc else ".")


class VerifiscaleControl(models.Model):
    """Control catalogue, shared by all companies.

    One record per entry of the VerifiScale catalogue (data/controls_catalog.json,
    143 entries), synchronised on install and upgrade. ``implemented`` is set
    when at least one engine control carries the code (``A13`` is implemented
    by ``A13-1``, ``A13-2``...). Engine-only checks (``A-X1``...) have no record.
    """

    _name = "verifiscale.control"
    _description = "Control"
    _order = "sequence, id"
    _rec_names_search = ["code", "name", "catalogue_title"]

    sequence = fields.Integer(default=1000)
    code = fields.Char(required=True, index=True)
    name = fields.Char("Title", required=True, translate=True)
    catalogue_title = fields.Char(help="Title of the control in the VerifiScale catalogue.")
    category = fields.Selection(CATEGORY_SELECTION, required=True)
    legal_ref = fields.Char("Legal Reference")
    severity = fields.Selection(SEVERITY_SELECTION, required=True, default="medium")
    description = fields.Text(translate=True)
    automated = fields.Boolean(help="The catalogue plans an automated check.")
    data_needed = fields.Char(help="Data the check needs, per the catalogue.")
    implemented = fields.Boolean(readonly=True)
    engine_codes = fields.Char(
        "Engine Checks", readonly=True, help="Engine controls implementing this entry."
    )
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint("UNIQUE(code)", "A control with this code already exists.")

    @api.depends("code", "name")
    def _compute_display_name(self):
        for ctl in self:
            ctl.display_name = f"{ctl.code} {ctl.name}"

    @api.model
    def _sync_catalogue(self):
        """Create or update one record per catalogue entry, flagged from the engine."""
        engine = {}
        for code, ctl in sorted(core.REGISTRY.items()):
            engine.setdefault(core.base_code(code), []).append(ctl)
        existing = {c.code: c for c in self.with_context(active_test=False).search([])}
        seen = set()
        for seq, entry in enumerate(load_catalogue(), start=1):
            code = entry["code"]
            seen.add(code)
            impl = engine.get(code, [])
            exact = next((c for c in impl if c.code == code), None)
            vals = {
                "sequence": seq,
                "code": code,
                "name": exact.title if exact else entry["title"],
                "catalogue_title": entry["title"],
                "category": code[0],
                "legal_ref": entry.get("legal_ref") or False,
                "severity": CATALOGUE_SEVERITY.get(entry.get("severity"), "medium"),
                "automated": bool(entry.get("automated")),
                "data_needed": ", ".join(entry.get("data") or []) or False,
                "implemented": bool(impl),
                "engine_codes": ", ".join(c.code for c in impl) or False,
                "description": "\n\n".join(_describe(c) for c in impl) or False,
                "active": True,
            }
            if code in existing:
                existing[code].write(vals)
            else:
                self.create(vals)
        # Records of the former numbering (A01...) are not catalogue entries.
        stale = self.browse([c.id for code, c in existing.items() if code not in seen])
        stale.write({"implemented": False, "engine_codes": False, "active": False})
