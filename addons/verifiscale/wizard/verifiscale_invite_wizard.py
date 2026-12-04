from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import email_normalize

ROLES = [
    ("auditor", "Auditor"),
    ("supervisor", "Supervisor"),
    ("brigade_chief", "Brigade Chief"),
    ("admin", "Administrator"),
]


class VerifiscaleInviteWizard(models.TransientModel):
    """Invite a colleague by email (story 3).

    The new user gets an Odoo signup link (no password is ever set or sent),
    one VeriFiscale role, and the inviter's current company only.
    """

    _name = "verifiscale.invite.wizard"
    _description = "Invite a VeriFiscale User"

    name = fields.Char(required=True)
    email = fields.Char(required=True)
    role = fields.Selection(ROLES, required=True, default="auditor")
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company, readonly=True
    )
    brigade_id = fields.Many2one(
        "verifiscale.brigade",
        string="Add to Brigade",
        domain="[('company_id', '=', company_id)]",
    )

    @api.model
    def _check_inviter(self):
        if not self.env.user.has_group("verifiscale.group_verifiscale_admin"):
            raise AccessError(self.env._("Only a VeriFiscale administrator can invite users."))

    def action_invite(self):
        self.ensure_one()
        self._check_inviter()
        email = email_normalize(self.email)
        if not email:
            raise UserError(self.env._("%s is not a valid email address.", self.email))
        Users = self.env["res.users"].sudo().with_context(active_test=False)
        if Users.search_count([("login", "=ilike", email)]):
            raise UserError(self.env._("A user with the login %s already exists.", email))
        company = self.env.company
        if self.brigade_id and self.brigade_id.company_id != company:
            raise UserError(self.env._("The brigade belongs to another company."))
        group = self.env.ref(f"verifiscale.group_verifiscale_{self.role}")
        # sudo: a VeriFiscale admin is not an Odoo user admin; what is created is
        # fixed here (one role, one company, no password), never taken from input.
        user = Users.create(
            {
                "name": self.name,
                "login": email,
                "email": email,
                "company_id": company.id,
                "company_ids": [(6, 0, company.ids)],
                "group_ids": [(6, 0, [self.env.ref("base.group_user").id, group.id])],
            }
        )
        if self.brigade_id:
            self.brigade_id.sudo().member_ids = [(4, user.id)]
        self.env["verifiscale.audit.log"]._record(
            "invite", user, f"Invited {email} as {dict(ROLES)[self.role]} in {company.name}"
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._("Invitation sent to %s.", email),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
