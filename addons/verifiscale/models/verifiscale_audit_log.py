from odoo import api, fields, models
from odoo.exceptions import UserError


class VerifiscaleAuditLog(models.Model):
    """Append-only audit trail (spec weakness 2).

    Entries are written by the server through :meth:`_record` (with sudo), never
    directly by users: no group has create rights, and ``write``/``unlink`` always
    raise, even for the superuser.
    """

    _name = "verifiscale.audit.log"
    _description = "VeriFiscale Audit Log"
    _order = "id desc"
    _rec_name = "event"

    date = fields.Datetime(default=fields.Datetime.now, required=True, readonly=True, index=True)
    user_id = fields.Many2one(
        "res.users",
        string="User",
        required=True,
        readonly=True,
        ondelete="restrict",
        default=lambda self: self.env.user,
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        readonly=True,
        index=True,
        ondelete="cascade",
        default=lambda self: self.env.company,
    )
    event = fields.Selection(
        [
            ("create", "Created"),
            ("state", "Status changed"),
            ("delete", "Deleted"),
            ("import", "File imported"),
            ("gl_pull", "Odoo ledger read"),
            ("run", "Controls run"),
            ("override", "Verdict overridden"),
            ("validate", "Verdict validated"),
            ("invite", "User invited"),
            ("ai", "AI reading"),
            ("export", "Export"),
        ],
        required=True,
        readonly=True,
    )
    res_model = fields.Char("Model", readonly=True, index=True)
    res_id = fields.Integer("Record ID", readonly=True, index=True)
    res_name = fields.Char("Record", readonly=True)
    description = fields.Text(readonly=True)

    @api.model
    def _record(self, event, records, description=""):
        """Write one entry per record. Call this from business code only."""
        vals = [
            {
                "event": event,
                "user_id": self.env.uid,
                "company_id": (rec.company_id or self.env.company).id,
                "res_model": rec._name,
                "res_id": rec.id,
                "res_name": rec.display_name,
                "description": description,
            }
            for rec in records
        ]
        return self.sudo().create(vals)

    def write(self, vals):
        raise UserError(self.env._("Audit log entries cannot be modified."))

    def unlink(self):
        raise UserError(self.env._("Audit log entries cannot be deleted."))
