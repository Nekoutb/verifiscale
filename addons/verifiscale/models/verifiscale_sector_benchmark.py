import re
import unicodedata

from odoo import api, fields, models
from odoo.exceptions import ValidationError


def _words(text):
    """Lower case, no accents, words separated by single spaces."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", text))


class VerifiscaleSectorBenchmark(models.Model):
    """Reference figures of a business sector, entered by the administrator.

    No benchmark is published in the CGI and none ships with the module. The
    figures feed the plausibility controls G3 (gross margin on goods) and G10
    (tax effort) of the taxpayers whose sector contains ``sector``.
    """

    _name = "verifiscale.sector.benchmark"
    _description = "Sector Benchmark"
    _order = "sector"
    _rec_name = "sector"

    sector = fields.Char(
        required=True,
        help="Word or words looked for in the taxpayer's sector (case and accents ignored).",
    )
    margin_min = fields.Float(
        "Gross Margin Min (%)", digits=(6, 2), help="Lowest plausible gross margin on goods."
    )
    margin_max = fields.Float(
        "Gross Margin Max (%)",
        digits=(6, 2),
        help="Highest plausible gross margin on goods. Leave both margins at 0 for no range.",
    )
    tax_effort_min = fields.Float(
        "Tax Effort Min (%)",
        digits=(6, 2),
        help="Lowest plausible ratio of taxes declared to turnover. Leave at 0 for no minimum.",
    )
    source = fields.Char(help="Where the figures come from (study, year, internal note).")
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company
    )

    _sector_company_uniq = models.Constraint(
        "UNIQUE(company_id, sector)", "This sector already has a benchmark in this company."
    )
    _margin_range = models.Constraint(
        "CHECK(margin_min <= margin_max AND margin_max <= 100)",
        "The gross margin range goes from the minimum to the maximum, at most 100 %.",
    )
    _tax_effort_range = models.Constraint(
        "CHECK(tax_effort_min >= 0 AND tax_effort_min <= 100)",
        "The tax effort minimum is between 0 % and 100 %.",
    )

    @api.constrains("sector")
    def _check_sector(self):
        for benchmark in self:
            if not _words(benchmark.sector):
                raise ValidationError(self.env._("The sector needs at least one letter or digit."))

    @api.model
    def _match(self, taxpayer):
        """The benchmark of the taxpayer's company whose sector words are all
        in the taxpayer's sector, in the same order; the longest wins."""
        sector = f" {_words(taxpayer.sector)} "
        best = self.browse()
        for benchmark in self.search([("company_id", "=", taxpayer.company_id.id)]):
            words = _words(benchmark.sector)
            if f" {words} " in sector and len(words) > len(_words(best.sector)):
                best = benchmark
        return best

    @api.model
    def _engine_rates(self, taxpayer):
        """Rate keys read by G3 and G10 (engine/controls/cat_g.py) for this
        taxpayer: ``{"sector_margin_benchmarks": {key: (min, max)},
        "sector_tax_effort_benchmarks": {key: minimum}}`` as fractions. A
        figure left empty gives no key, so the control keeps its behaviour
        without benchmark. ``key`` must be found in the taxpayer's sector by
        the engine, which compares lower-cased texts only."""
        benchmark = self._match(taxpayer)
        if not benchmark:
            return {}
        sector = taxpayer.sector or ""
        key = benchmark.sector if benchmark.sector.lower() in sector.lower() else sector
        rates = {}
        if benchmark.margin_max:
            rates["sector_margin_benchmarks"] = {
                key: (benchmark.margin_min / 100, benchmark.margin_max / 100)
            }
        if benchmark.tax_effort_min:
            rates["sector_tax_effort_benchmarks"] = {key: benchmark.tax_effort_min / 100}
        return rates
