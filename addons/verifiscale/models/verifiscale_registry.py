import logging

from odoo import api, fields, models

from ..services import beac_rates

_logger = logging.getLogger(__name__)


class VerifiscaleInsurer(models.Model):
    """Approved insurers (shared by all companies)."""

    _name = "verifiscale.insurer"
    _description = "Approved Insurer"
    _order = "name"

    name = fields.Char(required=True)
    approval_ref = fields.Char("Approval Reference")
    niu = fields.Char("NIU")
    active = fields.Boolean(default=True)
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app

    _name_uniq = models.Constraint("UNIQUE(name)", "This insurer is already registered.")


class VerifiscaleDonee(models.Model):
    """Donees for the donations analysis (shared by all companies)."""

    _name = "verifiscale.donee"
    _description = "Donee"
    _order = "name"

    name = fields.Char(required=True)
    niu = fields.Char("NIU")
    approved = fields.Boolean(
        default=True, help="Donations to this donee are deductible (within the limit)."
    )
    approval_ref = fields.Char("Approval Reference")
    sports = fields.Boolean(
        "Elite Sports",
        help="Club in the official national elite competitions, or approved body organising "
        "official sports competitions: donations are deductible up to 5 % of turnover "
        "instead of 0.5 % (CGI art. 7-A-5).",
    )
    active = fields.Boolean(default=True)
    legacy_ref = fields.Char(index=True, copy=False, readonly=True)  # id in the legacy app

    _name_uniq = models.Constraint("UNIQUE(name)", "This donee is already registered.")


class VerifiscaleBeacRate(models.Model):
    """BEAC reference rate by date (shared), filled daily by a cron."""

    _name = "verifiscale.beac.rate"
    _description = "BEAC Rate"
    _order = "date desc"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    date = fields.Date(required=True, index=True)
    rate = fields.Float("Rate (%)", required=True, digits=(6, 3))
    source = fields.Selection(
        [("cron", "BEAC website"), ("manual", "Manual")], default="manual", required=True
    )

    _date_uniq = models.Constraint("UNIQUE(date)", "There is already a rate for this date.")

    @api.depends("date", "rate")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = f"{rec.date} · {rec.rate:.3f} %"

    @api.model
    def _rate_at(self, date):
        """Latest rate on or before ``date`` as a fraction (0.035), or None."""
        rec = self.sudo().search([("date", "<=", date)], limit=1)
        return rec.rate / 100 if rec else None

    @api.model
    def _cron_fetch(self):
        """Read today's rate. On failure keep the last known rate and warn the admins."""
        url = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("verifiscale.beac_url", beac_rates.DEFAULT_URL)
        )
        try:
            rate = beac_rates.fetch_rate(url)
        except beac_rates.FetchError as exc:
            _logger.warning("VeriFiscale: BEAC rate not updated: %s", exc)
            self._warn_admins(str(exc))
            return False
        today = fields.Date.context_today(self)
        existing = self.search([("date", "=", today)])
        if existing:
            existing.write({"rate": rate, "source": "cron"})
        else:
            self.create({"date": today, "rate": rate, "source": "cron"})
        return True

    def _warn_admins(self, reason):
        last = self.search([], limit=1)
        if not last:
            return
        admins = self.env.ref("verifiscale.group_verifiscale_admin").sudo().all_user_ids
        admin = admins.filtered(lambda u: not u.share)[:1]
        if admin:
            last.activity_schedule(
                "mail.mail_activity_data_todo",
                summary=self.env._("BEAC rate not updated"),
                note=self.env._(
                    "The daily BEAC rate could not be read (%(reason)s). The last known "
                    "rate is still used; check it or enter today's rate by hand.",
                    reason=reason,
                ),
                user_id=admin.id,
            )
