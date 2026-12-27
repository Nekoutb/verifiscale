"""CGI 2026 rules added on top of the confirmed CGI 2025 rates."""

from odoo.tests import BaseCase, tagged

from ..engine import core, is_analyses, rates
from ..engine.controls import cat_c, cat_d, cat_e
from .test_engine import gl_line, tb_line


def _data(year, tb=None, gl=None, **kw):
    d = core.CaseData(years=[year], rates=rates.get_rates(year))
    if tb is not None:
        d.tb[year] = tb
    if gl is not None:
        d.gl[year] = gl
    for key, value in kw.items():
        setattr(d, key, value)
    return d


def _sale(year, ref, amount, vat):
    date = f"{year}-03-10"
    return [
        gl_line(date, "411000", debit=amount + vat, ref=ref),
        gl_line(date, "701000", credit=amount, ref=ref),
        gl_line(date, "443100", credit=vat, ref=ref),
    ]


def _donation(year, ref, amount, partner):
    line = gl_line(f"{year}-04-15", "658200", debit=amount, ref=ref)
    line["partner"] = partner
    return [line, gl_line(f"{year}-04-15", "521000", credit=amount, ref=ref)]


@tagged("post_install", "-at_install", "verifiscale")
class TestCgi2026(BaseCase):
    def test_year_overrides_apply_from_their_year(self):
        self.assertEqual(rates.get_rates(2025)["vat_reduced_rates"], ())
        self.assertEqual(rates.get_rates(2026)["vat_reduced_rates"], (0.10, 0.11))
        self.assertEqual(rates.get_rates(2030)["vat_reduced_rates"], (0.10, 0.11))
        self.assertEqual(rates.get_rates()["vat_reduced_rates"], ())

    def test_d1_reduced_rate_from_2026(self):
        """Art. 142 (4): from 2026 a social-housing sale at 10 % (or 11 %
        with the CAC) is listed apart, without impact; in 2025 it is still a
        rate error."""
        gl = _sale(2026, "S1", 1_000_000, 110_000) + _sale(2026, "S2", 1_000_000, 192_500)
        found = cat_d.d1_vat_rate(_data(2026, gl=gl), 2026)
        self.assertEqual(len(found), 1)
        self.assertIn("reduced VAT rate", found[0]["evidence"])
        self.assertEqual((found[0]["impact"], found[0]["base"]), (0, 1_000_000))
        self.assertEqual(found[0]["severity"], "medium")
        gl25 = _sale(2025, "S1", 1_000_000, 110_000)
        found = cat_d.d1_vat_rate(_data(2025, gl=gl25), 2025)
        self.assertIn("other than 19.25%", found[0]["evidence"])
        self.assertEqual(found[0]["impact"], 82_500)

    def test_igs_regime(self):
        """IGS taxpayers charge no VAT (D2) and pay a 2.2 % instalment."""
        tb = [tb_line("701000", cc=20_000_000), tb_line("443100", cc=500_000)]
        found = cat_d.d2_vat_regime(_data(2025, tb=tb, taxpayer={"regime": "igs"}), 2025)
        self.assertEqual(found[0]["base"], 500_000)
        self.assertEqual(rates.get_rates(2025)["minimum_tax_rate"]["igs"], 0.022)

    def test_e5_igs_withholding_rate(self):
        """Art. 92: public bodies withhold 2 % + CAC from IGS suppliers."""
        gl = [
            gl_line("2025-05-10", "521000", debit=2_000_000, ref="B1", journal="BQ"),
            gl_line("2025-05-10", "411000", credit=2_000_000, ref="B1", journal="BQ"),
        ]
        gl[1]["partner"] = "Ministère des Finances"
        found = cat_e.e5_public_withholding(_data(2025, gl=gl), 2025)
        self.assertIn("5.5%", found[0]["evidence"])
        found = cat_e.e5_public_withholding(_data(2025, gl=gl, regime="igs"), 2025)
        self.assertIn("2.2%", found[0]["evidence"])

    def test_sports_donations_have_their_own_limit(self):
        """Art. 7-A-5: 0.5 % of turnover in general, 5 % for elite sports
        clubs and approved sports bodies."""
        sales = 100_000_000
        tb = [
            tb_line("701000", cc=sales),
            tb_line("658200", cd=3_500_000),
            tb_line("521000", cd=sales - 3_500_000),
        ]
        gl = _donation(2025, "D1", 3_000_000, "COTON SPORT DE GAROUA") + _donation(
            2025, "D2", 500_000, "FONDATION SANTE"
        )
        sports = {is_analyses.normalise_name("COTON SPORT DE GAROUA")}
        # Without the registry flag: 3.5 M against 0.5 M.
        found = cat_c.c9_donations(_data(2025, tb=tb, gl=gl), 2025)
        self.assertEqual(found[0]["base"], 3_000_000)
        # Flagged as elite sports: 3 M within 5 M, 0.5 M within 0.5 M.
        self.assertEqual(cat_c.c9_donations(_data(2025, tb=tb, gl=gl, sports_donees=sports), 2025), [])
        # Above the sports limit: 6 M of sports donations, 1 M over.
        tb_big = [
            tb_line("701000", cc=sales),
            tb_line("658200", cd=6_500_000),
            tb_line("521000", cd=sales - 6_500_000),
        ]
        gl_big = _donation(2025, "D1", 6_000_000, "COTON SPORT DE GAROUA") + _donation(
            2025, "D2", 500_000, "FONDATION SANTE"
        )
        found = cat_c.c9_donations(_data(2025, tb=tb_big, gl=gl_big, sports_donees=sports), 2025)
        self.assertEqual(found[0]["base"], 1_000_000)
        self.assertIn("elite sports", found[0]["evidence"])

    def test_donations_analysis_sports_limit(self):
        sales = 100_000_000
        tb = [tb_line("701000", cc=sales), tb_line("521000", cd=sales)]
        gl = _donation(2025, "D1", 3_000_000, "COTON SPORT DE GAROUA") + _donation(
            2025, "D2", 800_000, "FONDATION SANTE"
        )
        donees = {
            is_analyses.normalise_name("COTON SPORT DE GAROUA"): True,
            is_analyses.normalise_name("FONDATION SANTE"): True,
        }
        sports = {is_analyses.normalise_name("COTON SPORT DE GAROUA")}
        data = _data(2025, tb=tb, gl=gl, donees=donees, sports_donees=sports)
        add_backs = sorted(line["add_back"] for line in is_analyses.donations(data, 2025))
        # Sports: 3 M within 5 M; general: 0.8 M over 0.5 M by 0.3 M.
        self.assertEqual(add_backs, [0, 300_000])
