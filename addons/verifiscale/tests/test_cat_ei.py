"""Tests of the catalogue controls of categories E, I."""

from odoo.tests import tagged

from .common import VeriFiscaleCase  # noqa: F401


@tagged("post_install", "-at_install", "verifiscale")
class TestCatEI(VeriFiscaleCase):
    pass
